"""Entity resolution: deterministic keys first, then fuzzy name matching, then a human review queue.

Rules (plan §6.1): LEI beats everything, never match across countries, and anything scoring below the
auto-link threshold waits for a person instead of being linked.
"""

import hashlib
import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from app.config import get_settings
from app.db import graph_read, graph_write

_LEGAL_FORMS = re.compile(
    r"\b(private|pvt|limited|ltd|llp|llc|inc|incorporated|plc|fze|fzco|fz|gmbh|co|corp|corporation)\b"
)
_ABBREVIATIONS = {"svcs": "services", "svc": "services", "mgmt": "management", "intl": "international"}
_ADDRESS_NOISE = {"plot", "no", "number", "office", "unit"}


def normalise_name(name: str) -> str:
    text = re.sub(r"[^a-z0-9 ]", " ", name.lower().replace("&", " and "))
    words = [_ABBREVIATIONS.get(w, w) for w in _LEGAL_FORMS.sub(" ", text).split()]
    return " ".join(words)


def normalise_address(address: str) -> str:
    text = re.sub(r"[^a-z0-9 ]", " ", address.lower().replace(".", ""))
    return " ".join(w for w in text.split() if w not in _ADDRESS_NOISE)


def address_id(address: str) -> str:
    return "A-" + hashlib.sha1(normalise_address(address).encode()).hexdigest()[:10]


def name_similarity(a: str, b: str) -> float:
    return round(SequenceMatcher(None, normalise_name(a), normalise_name(b)).ratio(), 3)


@dataclass(frozen=True)
class Match:
    target_id: str
    score: float
    method: str  # LEI | NAME_COUNTRY | FUZZY


def best_company_match(supplier: dict, companies: list[dict]) -> Match | None:
    """Match an ERP supplier to a GLEIF company. Companies carry lei, name, jurisdiction."""
    if supplier.get("lei"):
        if any(c["lei"] == supplier["lei"] for c in companies):
            return Match(supplier["lei"], 1.0, "LEI")
    same_country = [c for c in companies if c["jurisdiction"] == supplier["country"]]
    target = normalise_name(supplier["name"])
    for company in same_country:
        if normalise_name(company["name"]) == target:
            return Match(company["lei"], 0.98, "NAME_COUNTRY")
    scored = [Match(c["lei"], name_similarity(supplier["name"], c["name"]), "FUZZY") for c in same_country]
    best = max(scored, key=lambda m: m.score, default=None)
    return best if best and best.score >= 0.6 else None


def sanctions_matches(companies: list[dict], sanctioned: list[dict], threshold: float) -> list[tuple]:
    """Return (lei, list_id, score) for company/list-entry pairs in the same country."""
    results = []
    for company in companies:
        for entry in sanctioned:
            if entry["country"] != company["jurisdiction"]:
                continue
            names = [entry["name"], *entry.get("aliases", [])]
            score = max(name_similarity(company["name"], n) for n in names)
            if score >= threshold:
                results.append((company["lei"], entry["list_id"], score))
    return results


# ---------------------------------------------------------------- graph writes


def link_suppliers() -> dict[str, int]:
    """Create IS_ENTITY links (score >= threshold) or ReviewItems (below it)."""
    threshold = get_settings().er_auto_link_threshold
    suppliers = graph_read(
        "MATCH (s:Supplier) RETURN s.supplier_id AS supplier_id, s.name AS name, s.lei AS lei, s.country AS country"
    )
    companies = graph_read("MATCH (c:Company) RETURN c.lei AS lei, c.name AS name, c.jurisdiction AS jurisdiction")
    linked, queued = [], []
    for supplier in suppliers:
        match = best_company_match(supplier, companies)
        if match is None:
            continue
        row = {
            "supplier_id": supplier["supplier_id"],
            "lei": match.target_id,
            "score": match.score,
            "method": match.method,
        }
        (linked if match.score >= threshold else queued).append(row)

    _write_entity_links(linked, extraction_method=None)
    graph_write(
        """
        UNWIND $rows AS row
        MERGE (r:ReviewItem {review_id: 'RV-' + row.supplier_id + '-' + row.lei})
        ON CREATE SET r.status = 'OPEN', r.created_at = datetime()
        SET r.supplier_id = row.supplier_id, r.candidate_lei = row.lei, r.score = row.score,
            r.reason = 'Fuzzy name match below auto-link threshold'
        """,
        rows=queued,
    )
    return {"linked": len(linked), "queued": len(queued)}


def _write_entity_links(rows: list[dict], extraction_method: str | None) -> None:
    graph_write(
        """
        UNWIND $rows AS row
        MATCH (s:Supplier {supplier_id: row.supplier_id}), (c:Company {lei: row.lei})
        MERGE (s)-[r:IS_ENTITY]->(c)
        SET r.fact_id = 'ER-' + row.supplier_id, r.confidence = row.score,
            r.extraction_method = coalesce($method, row.method), r.source = 'entity_resolution',
            r.recorded_at = datetime(), r.valid_from = date('2000-01-01'), r.access_level = 'INTERNAL'
        """,
        rows=rows,
        method=extraction_method,
    )


def resolve_review_item(review_id: str, accept: bool, user_id: str) -> dict | None:
    rows = graph_write(
        """
        MATCH (r:ReviewItem {review_id: $review_id, status: 'OPEN'})
        SET r.status = CASE WHEN $accept THEN 'ACCEPTED' ELSE 'REJECTED' END,
            r.resolved_by = $user_id, r.resolved_at = datetime()
        RETURN r.supplier_id AS supplier_id, r.candidate_lei AS lei, r.score AS score, r.status AS status
        """,
        review_id=review_id,
        accept=accept,
        user_id=user_id,
    )
    if not rows:
        return None
    if accept:
        _write_entity_links([rows[0]], extraction_method="HUMAN")
    return rows[0]


def match_sanctions() -> int:
    companies = graph_read("MATCH (c:Company) RETURN c.lei AS lei, c.name AS name, c.jurisdiction AS jurisdiction")
    sanctioned = graph_read(
        "MATCH (e:SanctionedEntity) RETURN e.list_id AS list_id, e.name AS name, e.aliases AS aliases, "
        "e.country AS country"
    )
    threshold = get_settings().er_auto_link_threshold
    rows = [
        {"lei": lei, "list_id": lid, "score": score}
        for lei, lid, score in sanctions_matches(companies, sanctioned, threshold)
    ]
    graph_write(
        """
        UNWIND $rows AS row
        MATCH (c:Company {lei: row.lei}), (e:SanctionedEntity {list_id: row.list_id})
        MERGE (c)-[m:MATCHES]->(e)
        SET m.fact_id = 'M-' + row.lei + '-' + row.list_id, m.confidence = row.score,
            m.valid_from = e.listed_on, m.valid_to = e.delisted_on, m.recorded_at = datetime(),
            m.source = 'sanctions:' + row.list_id, m.extraction_method = 'NAME_MATCH', m.access_level = 'PUBLIC'
        """,
        rows=rows,
    )
    return len(rows)


# ---------------------------------------------------------------- entity linking in free text


def supplier_aliases() -> dict[str, str]:
    """Map lower-cased surface forms (names, aliases, linked company names) to supplier_id."""
    rows = graph_read(
        """
        MATCH (s:Supplier)
        OPTIONAL MATCH (s)-[:IS_ENTITY]->(c:Company)
        WITH s, collect(c.name) AS company_names
        RETURN s.supplier_id AS supplier_id, [s.name] + coalesce(s.aliases, []) + company_names AS names
        """
    )
    aliases: dict[str, str] = {}
    for row in rows:
        for name in row["names"]:
            aliases[name.lower()] = row["supplier_id"]
            aliases[normalise_name(name)] = row["supplier_id"]
    return aliases


def _plain(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", text.lower()).split())


def find_mentions(text: str, aliases: dict[str, str]) -> set[str]:
    """Supplier ids whose name or alias appears in the text as whole words."""
    haystack = f" {_plain(text)} "
    return {sid for alias, sid in aliases.items() if len(alias) > 3 and f" {_plain(alias)} " in haystack}


def resolve_extracted_entities(label: str) -> int:
    """Link LLM-extracted entities (graphrag `Party`, Graphiti `Entity`) to the curated KG.

    An extracted node resolves to a Supplier when its name contains a known name or alias, or when its normalised
    name is close enough to one. Unresolved nodes stay as they are; they are never merged into curated nodes.
    """
    aliases = supplier_aliases()
    names = graph_read("MATCH (s:Supplier) RETURN s.supplier_id AS supplier_id, s.name AS name")
    rows = []
    for node in graph_read(
        f"MATCH (n:{label}) WHERE n.name IS NOT NULL AND NOT (n)-[:RESOLVES_TO]->() "
        "RETURN elementId(n) AS node_id, n.name AS name"
    ):
        found = find_mentions(node["name"], aliases)
        if len(found) == 1:
            rows.append({"node_id": node["node_id"], "supplier_id": found.pop(), "score": 0.95, "method": "ALIAS"})
            continue
        best = max(names, key=lambda s: name_similarity(node["name"], s["name"]), default=None)
        if best and (score := name_similarity(node["name"], best["name"])) >= get_settings().er_auto_link_threshold:
            rows.append(
                {"node_id": node["node_id"], "supplier_id": best["supplier_id"], "score": score, "method": "FUZZY"}
            )
    graph_write(
        """
        UNWIND $rows AS row
        MATCH (n) WHERE elementId(n) = row.node_id
        MATCH (s:Supplier {supplier_id: row.supplier_id})
        MERGE (n)-[r:RESOLVES_TO]->(s)
        SET r.confidence = row.score, r.method = row.method, r.recorded_at = datetime()
        """,
        rows=rows,
    )
    return len(rows)
