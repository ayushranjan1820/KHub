"""Ingestion, entity-resolution review queue and status."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.config import get_settings
from app.db import graph_read
from app.ingestion.__main__ import run_all
from app.ingestion.resolution import resolve_review_item
from app.security import User, current_user, require

router = APIRouter(prefix="/admin", tags=["admin"])


class ReviewDecision(BaseModel):
    accept: bool


@router.post("/ingest")
def ingest(_: User = Depends(require("ingest:run"))) -> dict:
    return run_all()


@router.get("/review-queue")
def review_queue(_: User = Depends(current_user)) -> list[dict]:
    return graph_read(
        """
        MATCH (r:ReviewItem)
        OPTIONAL MATCH (s:Supplier {supplier_id: r.supplier_id})
        OPTIONAL MATCH (c:Company {lei: r.candidate_lei})
        RETURN r.review_id AS review_id, r.status AS status, r.score AS score, r.reason AS reason,
               r.supplier_id AS supplier_id, s.name AS supplier_name, s.country AS supplier_country,
               r.candidate_lei AS candidate_lei, c.name AS candidate_name, c.jurisdiction AS candidate_country,
               r.resolved_by AS resolved_by
        ORDER BY r.status DESC, r.score DESC
        """
    )


@router.post("/review-queue/{review_id}")
def resolve(review_id: str, body: ReviewDecision, user: User = Depends(require("review:resolve"))) -> dict:
    result = resolve_review_item(review_id, body.accept, user.user_id)
    if result is None:
        raise HTTPException(404, "No open review item with that id")
    return result


@router.get("/status")
def status(_: User = Depends(current_user)) -> dict:
    settings = get_settings()
    return {
        "llm_model": f"Azure OpenAI · {settings.azure_openai_chat_deployment or 'not configured'}",
        "embedding_model": settings.azure_openai_embedding_deployment or "not configured",
        "as_of": settings.today(),
        "graph": graph_read(
            "MATCH (n) WITH [l IN labels(n) WHERE NOT l STARTS WITH '__'][0] AS label, count(*) AS count "
            "RETURN label, count ORDER BY label"
        ),
        "documents": graph_read(
            "MATCH (d:Document) OPTIONAL MATCH (c:Chunk)-[:FROM_DOCUMENT]->(d) "
            "RETURN d.doc_id AS doc_id, d.title AS title, "
            "d.kind AS kind, d.access_level AS access_level, count(c) AS chunks, "
            "toString(d.ingested_at) AS ingested_at "
            "ORDER BY d.doc_id"
        ),
        "open_reviews": graph_read("MATCH (r:ReviewItem {status: 'OPEN'}) RETURN count(r) AS n")[0]["n"],
    }
