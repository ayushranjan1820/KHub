"""Context graph: structured risk facts, episodes (via Graphiti) and decision traces.

- Questionnaire answers are the system of record for control status. They are written as RiskFacts with
  business time (valid_from/valid_to), system time (recorded_at) and provenance; a newer answer for the same
  (supplier, control) closes the older one instead of deleting it.
- Emails and tickets are episodes in Graphiti's bitemporal memory (app.memory), which extracts and invalidates
  free-text facts.
- Decisions are first-class nodes with their full trace (who, when, evidence, policy, precedents).
"""

import json
import uuid
from datetime import UTC, date, datetime

from app import memory
from app.config import get_settings
from app.db import graph_read, graph_write
from app.ingestion.resolution import find_mentions, resolve_extracted_entities, supplier_aliases
from app.ingestion.structured import read_csv
from app.llm import extraction_fingerprint, get_embedder


def upsert_risk_facts(facts: list[dict]) -> None:
    """Write RiskFacts in valid_from order; each one closes the open fact with the same (supplier, key)."""
    for fact in sorted(facts, key=lambda f: f["valid_from"]):
        graph_write(
            """
            MATCH (s:Supplier {supplier_id: $f.supplier_id})
            OPTIONAL MATCH (s)-[:HAS_FACT]->(old:RiskFact {key: $f.key})
            WHERE old.fact_id <> $f.fact_id AND old.valid_to IS NULL AND old.valid_from < $f.valid_from
            SET old.valid_to = $f.valid_from, old.invalidated_by = $f.fact_id
            WITH DISTINCT s
            MERGE (n:RiskFact {fact_id: $f.fact_id})
            SET n += $f, n.recorded_at = coalesce(n.recorded_at, datetime())
            MERGE (s)-[:HAS_FACT]->(n)
            """,
            f=fact,
        )


def load_questionnaires() -> int:
    rows = read_csv("questionnaires.csv")
    facts = [
        {
            "fact_id": r["row_id"],
            "supplier_id": r["supplier_id"],
            "key": r["control_id"],
            "category": "QUESTIONNAIRE",
            "answer": r["answer"],
            "statement": f"{r['control_id']} {r['control_name']}: {r['answer']}"
            + (f" ({r['notes']})" if r["notes"] else ""),
            "valid_from": date.fromisoformat(r["review_date"]),
            "source": f"questionnaire:{r['row_id']}",
            "extraction_method": "CSV",
            "confidence": 1.0,
            "access_level": "INTERNAL",
        }
        for r in rows
    ]
    upsert_risk_facts(facts)
    return len(facts)


# ---------------------------------------------------------------- episodes (emails, tickets, notes) -> Graphiti


def add_episodes(episodes: list[dict]) -> dict[str, int]:
    """Send each new episode to Graphiti, then tag its Episodic node with our domain fields.

    Graphiti owns extraction, deduplication and fact invalidation. On top of it we keep the source record
    (kind, author, status, access level) and deterministic supplier MENTIONS for the high-stakes templates.
    Re-runs are idempotent: an episode already in the graph is not sent again.
    """
    aliases = supplier_aliases()
    fingerprint = extraction_fingerprint()
    existing = {
        r["id"]: r
        for r in graph_read("MATCH (e:Episode) RETURN e.episode_id AS id, e.uuid AS uuid, e.fingerprint AS fp")
    }
    added = 0
    for ep in sorted(episodes, key=lambda e: e["occurred_at"]):  # Graphiti expects chronological order
        ep = {**ep, "occurred_at": date.fromisoformat(str(ep["occurred_at"]))}
        old = existing.get(ep["episode_id"])
        if old and old["fp"] != fingerprint:  # built by other models: let Graphiti remove it and its facts
            memory.remove_episode(old["uuid"])
            old = None
        if not old:
            uuid = memory.add_episode(
                name=ep["episode_id"],
                body=f"From: {ep['author']}\nSubject: {ep['subject']}\n\n{ep['body']}",
                description=f"{ep['kind'].lower()} {ep['episode_id']}",
                occurred_on=ep["occurred_at"],
                access_level=ep["access_level"],
            )
            graph_write(
                "MATCH (e:Episodic {uuid: $uuid}) SET e:Episode, e.episode_id = $id, e.fingerprint = $fp",
                uuid=uuid,
                id=ep["episode_id"],
                fp=fingerprint,
            )
            added += 1
        graph_write(
            """
            MATCH (e:Episode {episode_id: $ep.episode_id})
            SET e += $ep, e.recorded_at = coalesce(e.recorded_at, datetime())
            WITH e
            UNWIND $mentions AS supplier_id
            MATCH (s:Supplier {supplier_id: supplier_id})
            MERGE (e)-[m:MENTIONS]->(s)
            SET m.extraction_method = 'ALIAS_MATCH', m.confidence = 0.9
            """,
            ep=ep,
            mentions=sorted(find_mentions(f"{ep['subject']} {ep['body']}", aliases)),
        )
    return {"episodes": len(episodes), "added": added, "entities_resolved": resolve_extracted_entities("Entity")}


def load_episodes() -> dict[str, int]:
    path = get_settings().data_dir / "events" / "episodes.json"
    return add_episodes(json.loads(path.read_text()))


# ---------------------------------------------------------------- decision traces


def write_decision(d: dict) -> None:
    """Create or update a Decision with its trace: about, decided by, evidence, policy, precedents."""
    d = {**d, "rationale_embedding": get_embedder().embed_query(d["rationale"])}
    graph_write(
        """
        MATCH (s:Supplier {supplier_id: $d.supplier_id})
        MERGE (dec:Decision {decision_id: $d.decision_id})
        SET dec.type = $d.type, dec.outcome = $d.outcome, dec.status = $d.status, dec.rationale = $d.rationale,
            dec.rationale_embedding = $d.rationale_embedding, dec.decided_at = date($d.decided_at),
            dec.risk_category = $d.risk_category, dec.access_level = $d.access_level,
            dec.created_by = $d.created_by, dec.recorded_at = coalesce(dec.recorded_at, datetime())
        MERGE (dec)-[:ABOUT]->(s)
        WITH dec
        CALL (dec) {
            WITH dec WHERE $d.decided_by IS NOT NULL
            MERGE (p:Person {person_id: $d.decided_by.person_id})
            SET p.name = $d.decided_by.name, p.role = $d.decided_by.role
            MERGE (dec)-[:DECIDED_BY]->(p)
        }
        CALL (dec) {
            UNWIND $d.evidence AS ref
            MATCH (ev) WHERE (ev:Chunk AND ev.chunk_id = ref) OR (ev:RiskFact AND ev.fact_id = ref)
               OR (ev:Episode AND ev.episode_id = ref)
            MERGE (dec)-[:USED_EVIDENCE]->(ev)
        }
        CALL (dec) {
            WITH dec WHERE $d.policy_clause IS NOT NULL
            MATCH (pc:PolicyClause {clause_no: $d.policy_clause})
            FOREACH (_ IN CASE WHEN $d.policy_relation = 'EXCEPTION_TO' THEN [1] ELSE [] END |
                MERGE (dec)-[:EXCEPTION_TO]->(pc))
            FOREACH (_ IN CASE WHEN $d.policy_relation = 'APPLIED_POLICY' THEN [1] ELSE [] END |
                MERGE (dec)-[:APPLIED_POLICY]->(pc))
        }
        CALL (dec) {
            UNWIND $d.similar_to AS other_id
            MATCH (other:Decision {decision_id: other_id})
            MERGE (dec)-[:SIMILAR_TO]->(other)
        }
        """,
        d=d,
    )


def load_decisions() -> int:
    path = get_settings().data_dir / "events" / "decisions.json"
    decisions = json.loads(path.read_text())
    for d in decisions:
        write_decision({**d, "status": d["outcome"], "created_by": "import", "similar_to": []})
    return len(decisions)


def create_draft_decision(
    supplier_id: str,
    decision_type: str,
    rationale: str,
    evidence: list[str],
    similar_to: list[str],
    created_by: str,
    policy_clause: str | None = None,
    risk_category: str = "GENERAL",
) -> str:
    decision_id = f"D-{datetime.now(UTC):%Y%m%d}-{uuid.uuid4().hex[:4].upper()}"
    write_decision(
        {
            "decision_id": decision_id,
            "type": decision_type,
            "outcome": None,
            "status": "DRAFT",
            "supplier_id": supplier_id,
            "decided_at": None,
            "decided_by": None,
            "rationale": rationale,
            "risk_category": risk_category,
            "access_level": "INTERNAL",
            "evidence": evidence,
            "similar_to": similar_to,
            "policy_clause": policy_clause,
            "policy_relation": "APPLIED_POLICY" if policy_clause else None,
            "created_by": created_by,
        }
    )
    return decision_id


def set_decision_status(decision_id: str, approve: bool, user: dict) -> dict | None:
    rows = graph_write(
        """
        MATCH (dec:Decision {decision_id: $decision_id, status: 'DRAFT'})
        WITH dec, CASE WHEN $approve THEN 'APPROVED' ELSE 'REJECTED' END AS status
        SET dec.status = status, dec.outcome = status, dec.decided_at = date($today)
        MERGE (p:Person {person_id: $user.user_id})
        SET p.name = $user.name, p.role = $user.title
        MERGE (dec)-[:DECIDED_BY]->(p)
        RETURN dec.decision_id AS decision_id, dec.status AS status
        """,
        decision_id=decision_id,
        approve=approve,
        user=user,
        today=get_settings().today(),
    )
    return rows[0] if rows else None
