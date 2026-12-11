"""Retrieval tools. Each returns Evidence items: one plain, citable statement plus its provenance.

Access control happens inside the queries: rows the user may not see come back with their text
redacted (`visible = false`) and are only counted as `withheld`. High-stakes questions (ownership,
sanctions, decision traces) use fixed Cypher templates; LLM-written Cypher/SQL is validated and run
read-only, and is never allowed to touch document text.
"""

import json
import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from pydantic import BaseModel, Field

from app.db import graph_read, sql_read
from app.llm import get_embedder


class Evidence(BaseModel):
    id: str = ""  # E1, E2 ... assigned by the agent
    kind: str  # GRAPH | SQL | CLAUSE | POLICY | DOCUMENT | FACT | EPISODE | DECISION
    statement: str
    source: str
    ref: str | None = None  # chunk_id / fact_id / decision_id / episode_id, for lineage
    supplier_id: str | None = None
    access_level: str = "INTERNAL"
    confidence: float = 1.0
    valid_from: date | None = None
    valid_to: date | None = None


@dataclass
class ToolResult:
    evidence: list[Evidence]
    withheld: int = 0


@dataclass
class ToolContext:
    allowed_levels: list[str]
    today: date


def _crore(amount: float) -> str:
    return f"INR {amount / 1e7:,.2f} cr"


def _inline(clause_text: str) -> str:
    """'12.2 Limitation of Liability\nThe Supplier...' -> '12.2 Limitation of Liability: The Supplier...'"""
    return " ".join(clause_text.replace("\n", ": ", 1).split())


def _active(valid_from: date | None, valid_to: date | None, on: date) -> bool:
    return (valid_from is None or valid_from <= on) and (valid_to is None or valid_to > on)


def supplier_names(ids: list[str]) -> dict[str, str]:
    rows = graph_read(
        "MATCH (s:Supplier) WHERE s.supplier_id IN $ids RETURN s.supplier_id AS id, s.name AS name", ids=ids
    )
    return {r["id"]: r["name"] for r in rows}


# ---------------------------------------------------------------- Q1 ownership chain + sanctions


OWNERSHIP_QUERY = """
MATCH (s:Supplier {supplier_id: $sid})-[:IS_ENTITY]->(c:Company)
MATCH path = (c)-[:CONSOLIDATED_BY*0..4]->(x:Company)
WHERE all(r IN relationships(path) WHERE r.kind = 'DIRECT'
          AND r.valid_from <= $on AND (r.valid_to IS NULL OR r.valid_to > $on))
OPTIONAL MATCH (x)-[m:MATCHES]->(se:SanctionedEntity) WHERE m.confidence >= 0.9
WITH s, x, path, m, se, last(relationships(path)) AS hop
RETURN s.name AS supplier, x.name AS entity, x.lei AS lei, length(path) AS depth,
       startNode(hop).name AS child, hop.fact_id AS hop_fact, hop.valid_from AS hop_since,
       se.name AS listed_name, se.list_name AS list_name, se.list_id AS list_id,
       m.valid_from AS listed_on, m.valid_to AS delisted_on, m.fact_id AS match_fact, m.confidence AS match_conf
ORDER BY depth
"""


def ownership_sanctions(ctx: ToolContext, sid: str, on: date | None = None) -> ToolResult:
    on = on or ctx.today
    rows = graph_read(OWNERSHIP_QUERY, sid=sid, on=on)
    evidence, hits = [], []
    for r in rows:
        if r["depth"] > 0:
            evidence.append(
                Evidence(
                    kind="GRAPH",
                    supplier_id=sid,
                    ref=r["hop_fact"],
                    source="GLEIF Level 2",
                    access_level="PUBLIC",
                    valid_from=r["hop_since"],
                    statement=f"{r['child']} is directly consolidated by {r['entity']} (LEI {r['lei']}) "
                    f"since {r['hop_since']}; ownership depth {r['depth']} from {r['supplier']}.",
                )
            )
        if r["list_id"] and _active(r["listed_on"], r["delisted_on"], on):
            hits.append(r)
            evidence.append(
                Evidence(
                    kind="GRAPH",
                    supplier_id=sid,
                    ref=r["match_fact"],
                    source=f"{r['list_name']} {r['list_id']}",
                    access_level="PUBLIC",
                    confidence=r["match_conf"],
                    valid_from=r["listed_on"],
                    valid_to=r["delisted_on"],
                    statement=f"{r['entity']} (ownership depth {r['depth']} from {r['supplier']}) matches "
                    f"{r['list_name']} entry {r['list_id']}, listed on {r['listed_on']}.",
                )
            )
    if rows:
        ultimate = rows[-1]
        evidence.append(
            Evidence(
                kind="GRAPH",
                supplier_id=sid,
                source="GLEIF Level 2",
                access_level="PUBLIC",
                ref=ultimate["hop_fact"],
                statement=f"The ultimate parent of {ultimate['supplier']} as of {on} is {ultimate['entity']}.",
            )
        )
        if not hits:
            evidence.append(
                Evidence(
                    kind="GRAPH",
                    supplier_id=sid,
                    source="Sanctions screening",
                    access_level="PUBLIC",
                    statement=f"No entity in the ownership chain of {ultimate['supplier']} matches a sanctions "
                    f"list as of {on}.",
                )
            )
    return ToolResult(evidence)


# ---------------------------------------------------------------- Q2 sanctioned at signing? (as-of)


SIGNING_QUERY = """
MATCH (s:Supplier {supplier_id: $sid})-[:PARTY_TO]->(k:Contract)
WHERE k.access_level IN $allowed
MATCH (s)-[:IS_ENTITY]->(c:Company)
MATCH path = (c)-[:CONSOLIDATED_BY*0..4]->(x:Company)
WHERE all(r IN relationships(path) WHERE r.kind = 'DIRECT')
OPTIONAL MATCH (x)-[m:MATCHES]->(se:SanctionedEntity) WHERE m.confidence >= 0.9
RETURN s.name AS supplier, k.contract_id AS contract_id, k.type AS type, k.signed_on AS signed_on,
       x.name AS entity, length(path) AS depth, se.list_name AS list_name, se.list_id AS list_id,
       m.valid_from AS listed_on, m.valid_to AS delisted_on, m.fact_id AS match_fact
ORDER BY k.signed_on DESC, depth
"""


def sanctions_at_signing(ctx: ToolContext, sid: str, contract_hint: str | None = None) -> ToolResult:
    rows = graph_read(SIGNING_QUERY, sid=sid, allowed=ctx.allowed_levels)
    if contract_hint:
        year = re.search(r"(20\d\d)", contract_hint)
        ctype = re.search(r"\b(MSA|DPA|SOW)\b", contract_hint.upper())
        rows = [
            r
            for r in rows
            if (not year or r["signed_on"].year == int(year.group(1))) and (not ctype or r["type"] == ctype.group(1))
        ] or rows
    if not rows:
        return ToolResult([])
    contract_id = rows[0]["contract_id"]
    rows = [r for r in rows if r["contract_id"] == contract_id]
    signed = rows[0]["signed_on"]
    evidence = [
        Evidence(
            kind="SQL",
            supplier_id=sid,
            ref=f"PT-{contract_id}",
            source=f"erp.contracts:{contract_id}",
            access_level="CONFIDENTIAL",
            valid_from=signed,
            statement=f"Contract {contract_id} ({rows[0]['type']}) with {rows[0]['supplier']} was signed on {signed}.",
        )
    ]
    listed = [r for r in rows if r["list_id"]]
    for r in listed:
        at_signing = _active(r["listed_on"], r["delisted_on"], signed)
        today = _active(r["listed_on"], r["delisted_on"], ctx.today)
        evidence.append(
            Evidence(
                kind="GRAPH",
                supplier_id=sid,
                ref=r["match_fact"],
                source=f"{r['list_name']} {r['list_id']}",
                access_level="PUBLIC",
                valid_from=r["listed_on"],
                valid_to=r["delisted_on"],
                statement=f"{r['entity']} (ownership depth {r['depth']}) was "
                f"{'ON' if at_signing else 'NOT on'} {r['list_name']} on the signing date {signed}; "
                f"it was listed on {r['listed_on']} and is {'still listed' if today else 'not listed'} "
                f"as of {ctx.today}.",
            )
        )
    if not listed:
        evidence.append(
            Evidence(
                kind="GRAPH",
                supplier_id=sid,
                source="Sanctions screening",
                access_level="PUBLIC",
                statement=f"No entity in {rows[0]['supplier']}'s ownership chain has ever matched a sanctions list.",
            )
        )
    episodes = episodes_for(ctx, sid, since=signed - timedelta(days=90), pattern="(?i)sanction|designat|ofac")
    evidence += episodes.evidence
    return ToolResult(evidence, episodes.withheld)


# ---------------------------------------------------------------- episodes (temporal search)


EPISODE_QUERY = """
MATCH (e:Episode)-[:MENTIONS]->(:Supplier {supplier_id: $sid})
WHERE e.occurred_at >= $since AND e.occurred_at <= $until
  AND ($pattern IS NULL OR e.subject + ' ' + e.body =~ ('.*(' + $pattern + ').*'))
WITH e, e.access_level IN $allowed AS visible
RETURN e.episode_id AS id, e.kind AS kind, e.occurred_at AS occurred_at, e.status AS status,
       e.access_level AS access_level, visible,
       CASE WHEN visible THEN e.author END AS author,
       CASE WHEN visible THEN e.subject + ': ' + e.body END AS text
ORDER BY e.occurred_at
"""


def episodes_for(ctx: ToolContext, sid: str, since: date, pattern: str | None = None) -> ToolResult:
    rows = graph_read(EPISODE_QUERY, sid=sid, since=since, until=ctx.today, pattern=pattern, allowed=ctx.allowed_levels)
    evidence = [
        Evidence(
            kind="EPISODE",
            supplier_id=sid,
            ref=r["id"],
            source=f"{r['kind'].lower()} {r['id']}",
            access_level=r["access_level"],
            valid_from=r["occurred_at"],
            statement=f"On {r['occurred_at']}, {r['author']} wrote ({r['kind'].lower()}"
            f"{', ' + r['status'] if r['status'] else ''}): {r['text']}",
        )
        for r in rows
        if r["visible"]
    ]
    return ToolResult(evidence, sum(not r["visible"] for r in rows))


# ---------------------------------------------------------------- Q3 top spend + sub-processing clauses


def default_fiscal_year(today: date) -> str:
    """Last completed Indian fiscal year (Apr-Mar)."""
    current = today.year + 1 if today.month >= 4 else today.year
    return f"FY{(current - 1) % 100:02d}"


SUBPROCESSING_QUERY = """
MATCH (s:Supplier) WHERE s.supplier_id IN $ids
OPTIONAL MATCH (s)-[:PARTY_TO]->(k:Contract)-[:HAS_CLAUSE]->(cl:Clause {clause_type: 'SUBPROCESSING'})
WITH s, k, cl, cl.access_level IN $allowed AS visible
RETURN s.supplier_id AS supplier_id, s.name AS name, k.contract_id AS contract_id, cl.chunk_id AS chunk_id,
       cl.clause_no AS clause_no, cl.access_level AS access_level, visible,
       CASE WHEN visible THEN cl.stance END AS stance, CASE WHEN visible THEN cl.text END AS text
"""


def top_spend_subprocessing(ctx: ToolContext, top_n: int = 20, fiscal_year: str | None = None) -> ToolResult:
    fiscal_year = fiscal_year or default_fiscal_year(ctx.today)
    spend = sql_read(
        "spend",
        "SELECT supplier_id, SUM(amount_inr) AS total FROM purchase_orders WHERE fiscal_year = :fy "
        "GROUP BY supplier_id ORDER BY total DESC LIMIT :n",
        fy=fiscal_year,
        n=top_n,
    )
    ids = [r["supplier_id"] for r in spend]
    names = supplier_names(ids)
    evidence = [
        Evidence(
            kind="SQL",
            supplier_id=r["supplier_id"],
            source="spend.purchase_orders",
            statement=f"{names.get(r['supplier_id'], r['supplier_id'])} ranks #{rank} by {fiscal_year} "
            f"spend with {_crore(float(r['total']))}.",
        )
        for rank, r in enumerate(spend, 1)
    ]
    rows = graph_read(SUBPROCESSING_QUERY, ids=ids, allowed=ctx.allowed_levels)
    withheld = 0
    for r in rows:
        if r["chunk_id"] is None:
            evidence.append(
                Evidence(
                    kind="GRAPH",
                    supplier_id=r["supplier_id"],
                    source="contract repository",
                    statement=f"No sub-processing clause was found in {r['name']}'s contracts.",
                )
            )
        elif not r["visible"]:
            withheld += 1
        else:
            verb = "permits" if r["stance"] == "PERMITTED" else "prohibits"
            evidence.append(
                Evidence(
                    kind="CLAUSE",
                    supplier_id=r["supplier_id"],
                    ref=r["chunk_id"],
                    access_level=r["access_level"],
                    source=f"{r['contract_id']} clause {r['clause_no']}",
                    statement=f"{r['name']}'s contract {r['contract_id']} clause {r['clause_no']} {verb} "
                    f'sub-processing of personal data: "{_inline(r["text"])}"',
                )
            )
    return ToolResult(evidence, withheld)


# ---------------------------------------------------------------- Q4 shared directors / addresses


SHARED_LINKS_QUERY = """
MATCH (s:Supplier {supplier_id: $sid})-[:IS_ENTITY]->(c:Company)
CALL (c) {
    MATCH (c)<-[d1:DIRECTOR_OF]-(p:Person)-[d2:DIRECTOR_OF]->(o:Company) WHERE o <> c
    RETURN 'director' AS link, p.name AS via, o, d1, d2
  UNION
    MATCH (c)-[:REGISTERED_AT]->(a:Address)<-[r2:REGISTERED_AT]-(o:Company) WHERE o <> c
    RETURN 'registered address' AS link, a.raw AS via, o, null AS d1, r2 AS d2
}
OPTIONAL MATCH (os:Supplier)-[:IS_ENTITY]->(o)
RETURN s.name AS supplier, link, via, o.name AS other, os.supplier_id AS other_id, os.name AS other_supplier,
       d1.valid_from AS from1, d1.valid_to AS to1, d2.valid_from AS from2, d2.valid_to AS to2,
       coalesce(d2.fact_id, d1.fact_id) AS fact_id
"""


def shared_links(ctx: ToolContext, sid: str) -> ToolResult:
    evidence = []
    for r in graph_read(SHARED_LINKS_QUERY, sid=sid):
        other = (
            f"{r['other_supplier']} (supplier {r['other_id']})" if r["other_id"] else f"{r['other']} (not a supplier)"
        )
        status = ""
        if r["link"] == "director":
            current = _active(r["from1"], r["to1"], ctx.today) and _active(r["from2"], r["to2"], ctx.today)
            status = (
                " (current)"
                if current
                else (
                    f" (historical only: {r['supplier']} role {r['from1']} to {r['to1'] or 'present'}, "
                    f"{r['other']} role {r['from2']} to {r['to2'] or 'present'})"
                )
            )
        evidence.append(
            Evidence(
                kind="GRAPH",
                supplier_id=sid,
                ref=r["fact_id"],
                source="company registry / GLEIF",
                access_level="PUBLIC",
                statement=f"{other} shares the {r['link']} {r['via']} with {r['supplier']}{status}.",
            )
        )
    return ToolResult(evidence)


# ---------------------------------------------------------------- Q5 clauses vs policy + related documents


CLAUSE_QUERY = """
MATCH (s:Supplier {supplier_id: $sid})-[:PARTY_TO]->(k:Contract)-[:HAS_CLAUSE]->(cl:Clause)
WHERE cl.clause_type IN $types
OPTIONAL MATCH (cl)-[:GOVERNED_BY]->(pc:PolicyClause)
WITH k, cl, pc, cl.access_level IN $allowed AS visible, pc.access_level IN $allowed AS policy_visible
RETURN k.contract_id AS contract_id, cl.chunk_id AS chunk_id, cl.clause_no AS clause_no, cl.title AS title,
       cl.page AS page, cl.access_level AS access_level, visible, CASE WHEN visible THEN cl.text END AS text,
       pc.chunk_id AS policy_chunk, pc.clause_no AS policy_no, pc.access_level AS policy_access,
       CASE WHEN policy_visible THEN pc.text END AS policy_text
ORDER BY cl.clause_no
"""

DEFAULT_CLAUSE_TYPES = ["TERMINATION", "LIABILITY_CAP"]


def clause_policy_compare(
    ctx: ToolContext, sid: str, clause_types: list[str] | None = None, question: str = ""
) -> ToolResult:
    rows = graph_read(CLAUSE_QUERY, sid=sid, types=clause_types or DEFAULT_CLAUSE_TYPES, allowed=ctx.allowed_levels)
    evidence, seen_policies, withheld = [], set(), 0
    for r in rows:
        if not r["visible"]:
            withheld += 1
            continue
        evidence.append(
            Evidence(
                kind="CLAUSE",
                supplier_id=sid,
                ref=r["chunk_id"],
                access_level=r["access_level"],
                source=f"{r['contract_id']} clause {r['clause_no']}, page {r['page']}",
                statement=f"Contract {r['contract_id']} clause {_inline(r['text'])}",
            )
        )
        if r["policy_chunk"] and r["policy_text"] and r["policy_chunk"] not in seen_policies:
            seen_policies.add(r["policy_chunk"])
            evidence.append(
                Evidence(
                    kind="POLICY",
                    ref=r["policy_chunk"],
                    access_level=r["policy_access"],
                    source=f"TPRM Policy {r['policy_no']}",
                    statement=f"Policy {_inline(r['policy_text'])}",
                )
            )
    related = related_documents(ctx, sid, question or "liability termination sanctions")
    return ToolResult(evidence + related.evidence, withheld + related.withheld)


RELATED_DOCS_QUERY = """
CALL db.index.vector.queryNodes('chunk_embedding', 50, $vector) YIELD node AS ch, score
MATCH (d:Document)-[:HAS_CHUNK]->(ch)-[:MENTIONS]->(:Supplier {supplier_id: $sid})
WHERE NOT d.kind IN ['CONTRACT', 'POLICY']
WITH d, ch, score, d.access_level IN $allowed AS visible
RETURN d.doc_id AS doc_id, d.access_level AS access_level, visible, ch.chunk_id AS chunk_id, ch.page AS page,
       CASE WHEN visible THEN d.title END AS title, CASE WHEN visible THEN ch.text END AS text, score
ORDER BY score DESC LIMIT 6
"""


def related_documents(ctx: ToolContext, sid: str, question: str) -> ToolResult:
    rows = graph_read(
        RELATED_DOCS_QUERY, sid=sid, vector=get_embedder().embed_query(question), allowed=ctx.allowed_levels
    )
    evidence = [
        Evidence(
            kind="DOCUMENT",
            supplier_id=sid,
            ref=r["chunk_id"],
            access_level=r["access_level"],
            confidence=round(r["score"], 3),
            source=f"{r['title']}, page {r['page']}",
            statement=f"{r['title']} (page {r['page']}): {r['text']}",
        )
        for r in rows
        if r["visible"]
    ]
    return ToolResult(evidence, len({r["doc_id"] for r in rows if not r["visible"]}))


# ---------------------------------------------------------------- Q6 decision trace


DECISION_TRACE_QUERY = """
MATCH (dec:Decision)-[:ABOUT]->(s:Supplier {supplier_id: $sid})
WHERE dec.status <> 'DRAFT' AND ($type IS NULL OR dec.type = $type)
WITH dec, s, dec.access_level IN $allowed AS visible
OPTIONAL MATCH (dec)-[:DECIDED_BY]->(p:Person)
OPTIONAL MATCH (dec)-[pr:EXCEPTION_TO|APPLIED_POLICY]->(pc:PolicyClause)
OPTIONAL MATCH (dec)-[:USED_EVIDENCE]->(ev)
WITH dec, s, visible, p, pc, type(pr) AS relation, collect(ev) AS evs
RETURN dec.decision_id AS decision_id, dec.type AS type, dec.outcome AS outcome, dec.decided_at AS decided_at,
       dec.access_level AS access_level, visible, s.name AS supplier,
       CASE WHEN visible THEN dec.rationale END AS rationale, p.name AS decided_by, p.role AS role,
       pc.clause_no AS policy_no, pc.title AS policy_title, relation,
       [e IN evs | {ref: coalesce(e.chunk_id, e.fact_id, e.episode_id), access_level: e.access_level,
                    page: e.page, valid_from: e.valid_from,
                    text: CASE WHEN visible AND e.access_level IN $allowed
                               THEN coalesce(e.statement, e.text, e.subject) END}] AS evidence
ORDER BY dec.decided_at DESC
"""


def decision_trace(ctx: ToolContext, sid: str, decision_type: str | None = None) -> ToolResult:
    evidence, withheld = [], 0
    for r in graph_read(DECISION_TRACE_QUERY, sid=sid, type=decision_type, allowed=ctx.allowed_levels):
        if not r["visible"]:
            withheld += 1
            continue
        relation = {"EXCEPTION_TO": "as an exception to", "APPLIED_POLICY": "applying"}.get(r["relation"], "under")
        evidence.append(
            Evidence(
                kind="DECISION",
                supplier_id=sid,
                ref=r["decision_id"],
                access_level=r["access_level"],
                source=f"decision {r['decision_id']}",
                valid_from=r["decided_at"],
                statement=f"Decision {r['decision_id']} ({r['type']}, {r['outcome']}) for {r['supplier']} was made on "
                f"{r['decided_at']} by {r['decided_by']} ({r['role']}) {relation} policy {r['policy_no']} "
                f'"{r["policy_title"]}". Rationale: {r["rationale"]}',
            )
        )
        for ev in r["evidence"]:
            if ev["text"] is None:
                withheld += 1
                continue
            evidence.append(
                Evidence(
                    kind="FACT" if ev["page"] is None else "CLAUSE",
                    supplier_id=sid,
                    ref=ev["ref"],
                    access_level=ev["access_level"],
                    valid_from=ev["valid_from"],
                    source=f"evidence used by {r['decision_id']}: {ev['ref']}",
                    statement=f"Evidence {ev['ref']} used by {r['decision_id']}: {ev['text']}",
                )
            )
    return ToolResult(evidence, withheld)


# ---------------------------------------------------------------- Q7 precedent search


CATEGORY_BY_CONTROL = {"ISO27001": "INFOSEC", "SOC2": "INFOSEC", "BCP": "OPERATIONAL", "ABAC": "COMPLIANCE"}

OPEN_FAILURES_QUERY = """
MATCH (s:Supplier {supplier_id: $sid})-[:HAS_FACT]->(f:RiskFact {answer: 'FAIL'})
WHERE f.valid_to IS NULL AND f.access_level IN $allowed
RETURN s.name AS supplier, f.fact_id AS fact_id, f.key AS key, f.statement AS statement,
       f.valid_from AS valid_from, f.access_level AS access_level
"""

PRECEDENT_QUERY = """
CALL db.index.vector.queryNodes('decision_embedding', 20, $vector) YIELD node AS dec, score
MATCH (dec)-[:ABOUT]->(s:Supplier)
WHERE dec.type = 'EXCEPTION' AND dec.status <> 'DRAFT' AND dec.risk_category IN $categories
  AND dec.access_level IN $allowed AND s.supplier_id <> $sid
OPTIONAL MATCH (dec)-[:DECIDED_BY]->(p:Person)
OPTIONAL MATCH (dec)-[:EXCEPTION_TO]->(pc:PolicyClause)
RETURN dec.decision_id AS decision_id, dec.outcome AS outcome, dec.decided_at AS decided_at,
       dec.rationale AS rationale, dec.access_level AS access_level, s.name AS supplier, p.name AS decided_by,
       pc.clause_no AS policy_no, score
ORDER BY score DESC LIMIT 5
"""


def precedent_search(ctx: ToolContext, sid: str) -> ToolResult:
    failures = graph_read(OPEN_FAILURES_QUERY, sid=sid, allowed=ctx.allowed_levels)
    evidence = [
        Evidence(
            kind="FACT",
            supplier_id=sid,
            ref=f["fact_id"],
            access_level=f["access_level"],
            source=f"questionnaire {f['fact_id']}",
            valid_from=f["valid_from"],
            statement=f"{f['supplier']} currently fails {f['statement']} (reviewed {f['valid_from']}).",
        )
        for f in failures
    ]
    if not failures:
        return ToolResult(
            evidence
            + [
                Evidence(
                    kind="FACT",
                    supplier_id=sid,
                    source="questionnaires",
                    statement="The supplier has no open failed controls.",
                )
            ]
        )
    categories = sorted({CATEGORY_BY_CONTROL.get(f["key"].split("-")[0], "GENERAL") for f in failures})
    situation = "Exception for failed control: " + " ".join(f["statement"] for f in failures)
    for d in graph_read(
        PRECEDENT_QUERY,
        vector=get_embedder().embed_query(situation),
        categories=categories,
        allowed=ctx.allowed_levels,
        sid=sid,
    ):
        evidence.append(
            Evidence(
                kind="DECISION",
                ref=d["decision_id"],
                access_level=d["access_level"],
                confidence=round(d["score"], 3),
                source=f"decision {d['decision_id']}",
                valid_from=d["decided_at"],
                statement=f"Precedent {d['decision_id']} ({d['outcome']}, {d['decided_at']}, {d['supplier']}, "
                f"decided by "
                f"{d['decided_by']} under {d['policy_no']}): {d['rationale']}",
            )
        )
    return ToolResult(evidence)


# ---------------------------------------------------------------- Q8 changes since last review


CHANGES_QUERY = """
MATCH (s:Supplier {supplier_id: $sid})-[:HAS_FACT]->(f:RiskFact)
WHERE (f.valid_from > $since OR f.valid_to > $since) AND f.access_level IN $allowed
RETURN s.name AS supplier, f.fact_id AS fact_id, f.statement AS statement, f.valid_from AS valid_from,
       f.valid_to AS valid_to, f.invalidated_by AS invalidated_by, f.access_level AS access_level,
       f.extraction_method AS method, f.confidence AS confidence
ORDER BY f.valid_from
"""


def last_review_date(sid: str) -> date | None:
    rows = sql_read(
        "erp",
        "SELECT max(review_date) AS d FROM vendor_reviews WHERE supplier_id = :sid AND review_type = 'QUARTERLY'",
        sid=sid,
    )
    return rows[0]["d"] if rows else None


def risk_changes(ctx: ToolContext, sid: str, since: date | None = None) -> ToolResult:
    since = since or last_review_date(sid) or ctx.today - timedelta(days=90)
    evidence = [
        Evidence(
            kind="SQL",
            supplier_id=sid,
            source="erp.vendor_reviews",
            statement=f"The comparison baseline is the last quarterly review on {since}.",
        )
    ]
    for f in graph_read(CHANGES_QUERY, sid=sid, since=since, allowed=ctx.allowed_levels):
        if f["valid_from"] > since:
            text = f"NEW since {since}: {f['statement']} (from {f['valid_from']})."
        else:
            text = (
                f"SUPERSEDED on {f['valid_to']}: {f['statement']} (true from {f['valid_from']}, "
                f"replaced by {f['invalidated_by']})."
            )
        evidence.append(
            Evidence(
                kind="FACT",
                supplier_id=sid,
                ref=f["fact_id"],
                access_level=f["access_level"],
                source=f"risk fact {f['fact_id']} ({f['method']})",
                confidence=f["confidence"],
                valid_from=f["valid_from"],
                valid_to=f["valid_to"],
                statement=text,
            )
        )
    for r in graph_read(OWNERSHIP_QUERY, sid=sid, on=ctx.today):
        if r["listed_on"] and r["listed_on"] > since:
            evidence.append(
                Evidence(
                    kind="GRAPH",
                    supplier_id=sid,
                    ref=r["match_fact"],
                    access_level="PUBLIC",
                    source=f"{r['list_name']} {r['list_id']}",
                    valid_from=r["listed_on"],
                    statement=f"NEW since {since}: {r['entity']} was sanctioned on {r['listed_on']}.",
                )
            )
    episodes = episodes_for(ctx, sid, since=since + timedelta(days=1))
    return ToolResult(evidence + episodes.evidence, episodes.withheld)


# ---------------------------------------------------------------- Q9 expiring contracts + open tickets


OPEN_TICKETS_QUERY = """
MATCH (e:Episode {kind: 'TICKET', status: 'OPEN'})-[:MENTIONS]->(s:Supplier)
WHERE s.supplier_id IN $ids
WITH e, s, e.access_level IN $allowed AS visible
RETURN e.episode_id AS id, s.supplier_id AS supplier_id, s.name AS supplier, e.occurred_at AS occurred_at,
       e.access_level AS access_level, visible, CASE WHEN visible THEN e.subject END AS subject
ORDER BY e.occurred_at
"""


def expiring_contract_tickets(ctx: ToolContext, days: int = 90) -> ToolResult:
    until = ctx.today + timedelta(days=days)
    contracts = sql_read(
        "erp",
        "SELECT c.contract_id, c.supplier_id, v.name, c.type, c.expires_on FROM contracts c "
        "JOIN vendors v USING (supplier_id) WHERE c.expires_on BETWEEN :today AND :until ORDER BY c.expires_on",
        today=ctx.today,
        until=until,
    )
    evidence = [
        Evidence(
            kind="SQL",
            supplier_id=c["supplier_id"],
            ref=f"PT-{c['contract_id']}",
            source=f"erp.contracts:{c['contract_id']}",
            access_level="CONFIDENTIAL",
            valid_to=c["expires_on"],
            statement=f"{c['name']}'s {c['type']} {c['contract_id']} expires on {c['expires_on']}, "
            f"{(c['expires_on'] - ctx.today).days} days from {ctx.today}.",
        )
        for c in contracts
    ]
    if not contracts:
        evidence.append(
            Evidence(
                kind="SQL", source="erp.contracts", statement=f"No contracts expire between {ctx.today} and {until}."
            )
        )
        return ToolResult(evidence)
    rows = graph_read(OPEN_TICKETS_QUERY, ids=[c["supplier_id"] for c in contracts], allowed=ctx.allowed_levels)
    evidence += [
        Evidence(
            kind="EPISODE",
            supplier_id=r["supplier_id"],
            ref=r["id"],
            access_level=r["access_level"],
            source=f"ticket {r['id']}",
            valid_from=r["occurred_at"],
            statement=f"Open ticket {r['id']} (opened {r['occurred_at']}) mentions {r['supplier']}: {r['subject']}.",
        )
        for r in rows
        if r["visible"]
    ]
    return ToolResult(evidence, sum(not r["visible"] for r in rows))


# ---------------------------------------------------------------- open questions: search, Text2Cypher, Text2SQL


SEARCH_QUERY = """
CALL db.index.vector.queryNodes('chunk_embedding', 40, $vector) YIELD node AS ch, score
MATCH (d:Document)-[:HAS_CHUNK]->(ch)
WHERE $sids = [] OR exists { (ch)-[:MENTIONS]->(s:Supplier) WHERE s.supplier_id IN $sids }
WITH d, ch, score, d.access_level IN $allowed AS visible
RETURN d.doc_id AS doc_id, d.access_level AS access_level, visible, ch.chunk_id AS chunk_id, ch.page AS page,
       CASE WHEN visible THEN d.title END AS title, CASE WHEN visible THEN ch.text END AS text, score
ORDER BY score DESC LIMIT 6
"""


def document_search(ctx: ToolContext, question: str, sids: list[str]) -> ToolResult:
    rows = graph_read(SEARCH_QUERY, vector=get_embedder().embed_query(question), sids=sids, allowed=ctx.allowed_levels)
    evidence = [
        Evidence(
            kind="DOCUMENT",
            ref=r["chunk_id"],
            access_level=r["access_level"],
            confidence=round(r["score"], 3),
            source=f"{r['title']}, page {r['page']}",
            statement=f"{r['title']} (page {r['page']}): {r['text']}",
        )
        for r in rows
        if r["visible"]
    ]
    return ToolResult(evidence, len({r["doc_id"] for r in rows if not r["visible"]}))


GRAPH_SCHEMA_FOR_LLM = """
Nodes: Supplier {supplier_id, name, country, city, category, risk_tier}, Company {lei, name, jurisdiction},
Person {person_id, name, pep_flag}, Address {address_id, raw}, SanctionedEntity {list_id, list_name, name},
Contract {contract_id, type, signed_on: date, expires_on: date, value_inr}
Relationships: (Supplier)-[:IS_ENTITY]->(Company), (Company)-[:CONSOLIDATED_BY {kind: 'DIRECT'|'ULTIMATE',
valid_from, valid_to}]->(Company), (Person)-[:DIRECTOR_OF {role, valid_from, valid_to}]->(Company),
(Company)-[:REGISTERED_AT]->(Address), (Company)-[:MATCHES {valid_from, valid_to}]->(SanctionedEntity),
(Supplier)-[:PARTY_TO]->(Contract)
"""

SQL_SCHEMA_FOR_LLM = """
Database erp: vendors(supplier_id, name, gstin, cin, lei, country, city, category, risk_tier),
contracts(contract_id, supplier_id, type, title, signed_on, expires_on, value_inr),
vendor_reviews(supplier_id, review_date, review_type)
Database spend: purchase_orders(po_id, supplier_id, po_date, fiscal_year e.g. 'FY26', category, amount_inr)
"""

_CYPHER_FORBIDDEN = re.compile(
    r"\b(CREATE|MERGE|DELETE|DETACH|SET|REMOVE|DROP|LOAD|FOREACH|CALL|Chunk|Document|Episode|RiskFact|Decision|"
    r"text|body|rationale)\b",
    re.IGNORECASE,
)
_SQL_FORBIDDEN = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|GRANT|REVOKE|TRUNCATE|COPY|CALL|DO|EXECUTE|SET)\b", re.IGNORECASE
)
ROW_LIMIT = 50


def validate_cypher(query: str) -> str:
    """Allow read-only Cypher over the structural KG only; document text goes through permission-aware tools."""
    q = query.strip().rstrip(";")
    if ";" in q or not re.match(r"(?i)^(MATCH|OPTIONAL MATCH|WITH|UNWIND|RETURN)\b", q) or _CYPHER_FORBIDDEN.search(q):
        raise ValueError("Rejected Cypher: only read-only queries over the structural graph are allowed")
    return q if re.search(r"(?i)\bLIMIT\s+\d+\s*$", q) else f"{q} LIMIT {ROW_LIMIT}"


def validate_sql(query: str) -> str:
    q = query.strip().rstrip(";")
    if ";" in q or not re.match(r"(?i)^(SELECT|WITH)\b", q) or _SQL_FORBIDDEN.search(q):
        raise ValueError("Rejected SQL: only a single SELECT statement is allowed")
    return f"SELECT * FROM ({q}) AS q LIMIT {ROW_LIMIT}"


class GeneratedQuery(BaseModel):
    database: str = Field(description="For SQL: 'erp' or 'spend'. For Cypher: 'graph'.")
    query: str


def _rows_as_evidence(rows: list[dict[str, Any]], source: str, kind: str) -> list[Evidence]:
    return [
        Evidence(kind=kind, source=source, statement=f"Query result row: {json.dumps(r, default=str)}")
        for r in rows[:ROW_LIMIT]
    ]


def run_cypher(query: str) -> list[Evidence]:
    q = validate_cypher(query)
    return _rows_as_evidence(graph_read(q), f"Text2Cypher: {q}", "GRAPH")


def run_sql(database: str, query: str) -> list[Evidence]:
    if database not in ("erp", "spend"):
        raise ValueError(f"Unknown database {database}")
    q = validate_sql(query)
    return _rows_as_evidence(sql_read(database, q), f"Text2SQL ({database}): {q}", "SQL")
