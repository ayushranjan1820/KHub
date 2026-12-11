"""Graph exploration and lineage. Everything is filtered by the caller's access levels."""

from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from app.db import graph_read
from app.security import ROLE_CLEARANCE, User, current_user

router = APIRouter(prefix="/graph", tags=["graph"])

HIDDEN_PROPS = {
    "embedding",
    "rationale_embedding",
    "text",
    "body",
    "content",
    "alias_text",
    "entity_edges",
    "fingerprint",
}
LAYER = {"Decision": "decision", "Episode": "context", "RiskFact": "context", "SanctionedEntity": "sanctioned"}

NEIGHBOURHOOD_QUERY = """
MATCH (s:Supplier {supplier_id: $sid})
CALL (s) {
    MATCH (s)-[r:IS_ENTITY|PARTY_TO]->(b) RETURN s AS a, r, b
  UNION
    MATCH (s)-[:IS_ENTITY]->(:Company)-[:CONSOLIDATED_BY*0..3]->(a:Company)-[r:CONSOLIDATED_BY {kind: 'DIRECT'}]->(b)
    RETURN a, r, b
  UNION
    MATCH (s)-[:IS_ENTITY]->(:Company)-[:CONSOLIDATED_BY*0..4]->(a:Company)-[r:MATCHES]->(b) RETURN a, r, b
  UNION
    MATCH (s)-[:IS_ENTITY]->(:Company)<-[:DIRECTOR_OF]-(a:Person)-[r:DIRECTOR_OF]->(b) RETURN a, r, b
  UNION
    MATCH (s)-[:IS_ENTITY]->(:Company)-[:REGISTERED_AT]->(b:Address)<-[r:REGISTERED_AT]-(a) RETURN a, r, b
  UNION
    MATCH (s)-[:IS_ENTITY]->(:Company)-[:REGISTERED_AT|DIRECTOR_OF]-()-[:REGISTERED_AT|DIRECTOR_OF]-(b:Company)
          <-[r:IS_ENTITY]-(a:Supplier) RETURN a, r, b
  UNION
    MATCH (a:Decision|Episode)-[r:ABOUT|MENTIONS]->(s) WHERE a.access_level IN $allowed RETURN a, r, s AS b
  UNION
    MATCH (s)-[r:HAS_FACT]->(b:RiskFact) WHERE b.access_level IN $allowed RETURN s AS a, r, b
}
RETURN DISTINCT elementId(a) AS a_id, labels(a) AS a_labels, properties(a) AS a_props,
       elementId(r) AS r_id, type(r) AS r_type, properties(r) AS r_props,
       elementId(b) AS b_id, labels(b) AS b_labels, properties(b) AS b_props
"""


def _visible_at(props: dict[str, Any], as_of: date | None) -> bool:
    if as_of is None:
        return True
    start = next((props[k] for k in ("valid_from", "occurred_at", "decided_at", "signed_on") if props.get(k)), None)
    end = props.get("valid_to")
    return (start is None or start <= as_of) and (end is None or end > as_of)


def _caption(label: str, p: dict[str, Any]) -> str:
    return str(
        p.get("name")
        or p.get("contract_id")
        or p.get("decision_id")
        or p.get("subject")
        or p.get("statement")
        or p.get("raw")
        or label
    )


def _node(node_id: str, labels: list[str], props: dict[str, Any]) -> dict[str, Any]:
    label = labels[0]
    return {
        "id": node_id,
        "label": label,
        "caption": _caption(label, props),
        "layer": LAYER.get(label, "entity"),
        "props": {k: v for k, v in props.items() if k not in HIDDEN_PROPS},
    }


@router.get("/neighbourhood/{supplier_id}")
def neighbourhood(supplier_id: str, as_of: date | None = None, user: User = Depends(current_user)) -> dict:
    rows = graph_read(NEIGHBOURHOOD_QUERY, sid=supplier_id, allowed=user.allowed_levels)
    if not rows:
        raise HTTPException(404, "Supplier not found or has no connections")
    nodes, rels = {}, {}
    for r in rows:
        if not (
            _visible_at(r["r_props"], as_of) and _visible_at(r["a_props"], as_of) and _visible_at(r["b_props"], as_of)
        ):
            continue
        nodes[r["a_id"]] = _node(r["a_id"], r["a_labels"], r["a_props"])
        nodes[r["b_id"]] = _node(r["b_id"], r["b_labels"], r["b_props"])
        rels[r["r_id"]] = {
            "id": r["r_id"],
            "from": r["a_id"],
            "to": r["b_id"],
            "type": r["r_type"],
            "props": r["r_props"],
        }
    return {"supplier_id": supplier_id, "as_of": as_of, "nodes": list(nodes.values()), "rels": list(rels.values())}


@router.get("/suppliers")
def suppliers(user: User = Depends(current_user)) -> list[dict[str, Any]]:
    return graph_read(
        "MATCH (s:Supplier) WHERE s.access_level IN $allowed "
        "RETURN s.supplier_id AS id, s.name AS name, s.risk_tier AS risk_tier, s.category AS category "
        "ORDER BY s.name",
        allowed=user.allowed_levels,
    )


LINEAGE_QUERIES = [
    (
        "chunk",
        """
        MATCH (n:Chunk {chunk_id: $ref})-[:FROM_DOCUMENT]->(d:Document)
        OPTIONAL MATCH (e)-[:FROM_CHUNK]->(n)
        WITH n, d, collect(DISTINCT [l IN labels(e) WHERE NOT l STARTS WITH '__'][0] + ': ' + e.name) AS entities
        RETURN n.access_level AS access_level, n.text AS content,
               {document: d.title, doc_id: d.doc_id, uri: d.uri, kind: d.kind, page: n.page,
                char_span: [n.char_start, n.char_end], sha256: d.sha256, ingested_at: toString(d.ingested_at),
                extraction_method: 'neo4j-graphrag SimpleKGPipeline (clause splitter + LLM extraction)',
                extracted_entities: entities} AS lineage""",
    ),
    (
        "risk_fact",
        """
        MATCH (s:Supplier)-[:HAS_FACT]->(n:RiskFact {fact_id: $ref})
        RETURN n.access_level AS access_level, n.statement AS content,
               {supplier: s.name, source: n.source, extraction_method: n.extraction_method,
                confidence: n.confidence, valid_from: n.valid_from, valid_to: n.valid_to,
                invalidated_by: n.invalidated_by, recorded_at: toString(n.recorded_at)} AS lineage""",
    ),
    (
        "episode",
        """
        MATCH (n:Episode {episode_id: $ref})
        RETURN n.access_level AS access_level, n.subject + ': ' + n.body AS content,
               {kind: n.kind, author: n.author, occurred_at: n.occurred_at, status: n.status,
                recorded_at: toString(n.recorded_at), graphiti_uuid: n.uuid, graphiti_group: n.group_id,
                facts_extracted: size(coalesce(n.entity_edges, [])),
                extraction_method: 'Graphiti add_episode'} AS lineage""",
    ),
    (
        "graphiti_fact",
        """
        MATCH (a:Entity)-[r:RELATES_TO {uuid: $ref}]->(b:Entity)
        OPTIONAL MATCH (ep:Episode) WHERE ep.uuid IN r.episodes
        WITH a, r, b, collect(ep.episode_id) AS episodes
        RETURN toUpper(substring(r.group_id, 5)) AS access_level, r.fact AS content,
               {relationship: r.name, source: a.name + ' -> ' + b.name, episodes: episodes,
                valid_at: toString(r.valid_at), invalid_at: toString(r.invalid_at),
                expired_at: toString(r.expired_at), recorded_at: toString(r.created_at),
                extraction_method: 'Graphiti (LLM extraction, temporal invalidation)'} AS lineage""",
    ),
    (
        "decision",
        """
        MATCH (n:Decision {decision_id: $ref})
        OPTIONAL MATCH (n)-[:USED_EVIDENCE]->(ev)
        WITH n, collect(coalesce(ev.chunk_id, ev.fact_id, ev.episode_id)) AS evidence
        RETURN n.access_level AS access_level, n.rationale AS content,
               {type: n.type, status: n.status, decided_at: n.decided_at, created_by: n.created_by,
                evidence: evidence,
                recorded_at: toString(n.recorded_at)} AS lineage""",
    ),
    (
        "graph_fact",
        """
        MATCH (a)-[r {fact_id: $ref}]->(b)
        RETURN r.access_level AS access_level,
               coalesce(a.name, a.supplier_id) + ' ' + type(r) + ' '
                 + coalesce(b.name, b.contract_id, b.raw) AS content,
               {relationship: type(r), source: r.source, extraction_method: r.extraction_method,
                confidence: r.confidence, valid_from: r.valid_from, valid_to: r.valid_to,
                recorded_at: toString(r.recorded_at)} AS lineage""",
    ),
]


@router.get("/lineage")
def lineage(ref: str, user: User = Depends(current_user)) -> dict[str, Any]:
    """Where a fact or text came from: source system/document, page/span, method, confidence, who can see it."""
    for kind, query in LINEAGE_QUERIES:
        rows = graph_read(query, ref=ref)
        if not rows:
            continue
        row = rows[0]
        level = row["access_level"] or "INTERNAL"
        visible_to = sorted(role for role, levels in ROLE_CLEARANCE.items() if level in levels)
        if level not in user.allowed_levels:
            raise HTTPException(403, f"{ref} is {level}; visible to roles: {', '.join(visible_to)}")
        return {
            "ref": ref,
            "kind": kind,
            "access_level": level,
            "visible_to_roles": visible_to,
            "content": row["content"],
            "lineage": row["lineage"],
        }
    raise HTTPException(404, f"No lineage for {ref}")
