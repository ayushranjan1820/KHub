"""Decision traces: list, draft, approve/reject (human in the loop)."""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.db import graph_read
from app.ingestion.context import create_draft_decision, set_decision_status
from app.security import User, current_user, require

router = APIRouter(prefix="/decisions", tags=["decisions"])

LIST_QUERY = """
MATCH (dec:Decision)-[:ABOUT]->(s:Supplier)
WHERE dec.access_level IN $allowed AND ($sid IS NULL OR s.supplier_id = $sid)
OPTIONAL MATCH (dec)-[:DECIDED_BY]->(p:Person)
OPTIONAL MATCH (dec)-[:EXCEPTION_TO|APPLIED_POLICY]->(pc:PolicyClause)
OPTIONAL MATCH (dec)-[:USED_EVIDENCE]->(ev)
OPTIONAL MATCH (dec)-[:SIMILAR_TO]->(other:Decision)
RETURN dec.decision_id AS decision_id, dec.type AS type, dec.status AS status, dec.outcome AS outcome,
       dec.decided_at AS decided_at, dec.rationale AS rationale, dec.risk_category AS risk_category,
       dec.created_by AS created_by, s.supplier_id AS supplier_id, s.name AS supplier, p.name AS decided_by,
       pc.clause_no AS policy_clause, collect(DISTINCT coalesce(ev.chunk_id, ev.fact_id, ev.episode_id)) AS evidence,
       collect(DISTINCT other.decision_id) AS similar_to, toString(dec.recorded_at) AS recorded_at
ORDER BY coalesce(dec.decided_at, date()) DESC
"""


class Decision(BaseModel):
    decision_id: str
    type: str
    status: str
    outcome: str | None
    decided_at: date | None
    rationale: str
    risk_category: str | None
    created_by: str | None
    supplier_id: str
    supplier: str
    decided_by: str | None
    policy_clause: str | None
    evidence: list[str]
    similar_to: list[str]
    recorded_at: str | None


class DraftRequest(BaseModel):
    supplier_id: str
    type: str = Field(pattern="^(ONBOARD|RENEW|EXCEPTION|RE-REVIEW)$")
    rationale: str = Field(min_length=10)
    evidence: list[str] = []
    similar_to: list[str] = []
    policy_clause: str | None = None


@router.get("", response_model=list[Decision])
def list_decisions(supplier_id: str | None = None, user: User = Depends(current_user)) -> list[dict]:
    return graph_read(LIST_QUERY, sid=supplier_id, allowed=user.allowed_levels)


@router.post("", status_code=201)
def draft_decision(body: DraftRequest, user: User = Depends(require("decision:draft"))) -> dict[str, str]:
    decision_id = create_draft_decision(
        supplier_id=body.supplier_id,
        decision_type=body.type,
        rationale=body.rationale,
        evidence=body.evidence,
        similar_to=body.similar_to,
        created_by=user.user_id,
        policy_clause=body.policy_clause,
    )
    return {"decision_id": decision_id, "status": "DRAFT"}


def _resolve(decision_id: str, approve: bool, user: User) -> dict:
    result = set_decision_status(decision_id, approve, user.model_dump())
    if result is None:
        raise HTTPException(404, "No DRAFT decision with that id")
    return result


@router.post("/{decision_id}/approve")
def approve(decision_id: str, user: User = Depends(require("decision:approve"))) -> dict:
    return _resolve(decision_id, True, user)


@router.post("/{decision_id}/reject")
def reject(decision_id: str, user: User = Depends(require("decision:approve"))) -> dict:
    return _resolve(decision_id, False, user)
