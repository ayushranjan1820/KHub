import json
from collections.abc import Iterator
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.agent.graph import AgentState, ask, ask_stream
from app.agent.tools import Evidence, supplier_names
from app.config import get_settings
from app.security import User, current_user

router = APIRouter(tags=["ask"])


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=2000)


class AskResponse(BaseModel):
    question: str
    answer: str
    evidence: list[Evidence]
    withheld: int
    suppliers: list[dict[str, str]]
    intents: list[str]
    draft_decision_id: str | None = None
    errors: list[str] = []
    as_of: date


def _agent_user(user: User) -> dict[str, Any]:
    return {"user_id": user.user_id, "name": user.name, "title": user.title, "allowed_levels": user.allowed_levels}


def _response(question: str, state: AgentState) -> AskResponse:
    names = supplier_names(state.get("supplier_ids", []))
    return AskResponse(
        question=question,
        answer=state.get("answer", ""),
        evidence=state.get("evidence", []),
        withheld=state.get("withheld", 0),
        suppliers=[{"id": sid, "name": name} for sid, name in names.items()],
        intents=list(state["route"].intents) if state.get("route") else [],
        draft_decision_id=state.get("draft_decision_id"),
        errors=state.get("errors", []),
        as_of=get_settings().today(),
    )


@router.post("/ask", response_model=AskResponse)
def ask_question(body: AskRequest, user: User = Depends(current_user)) -> AskResponse:
    return _response(body.question, ask(body.question, _agent_user(user)))


@router.post("/ask/stream")
def ask_question_stream(body: AskRequest, user: User = Depends(current_user)) -> StreamingResponse:
    """Server-sent events: `step` (node finished), `token` (answer text), `result` (final AskResponse)."""

    def events() -> Iterator[str]:
        try:
            for kind, payload in ask_stream(body.question, _agent_user(user)):
                data = _response(body.question, payload).model_dump(mode="json") if kind == "result" else payload
                yield f"event: {kind}\ndata: {json.dumps(data)}\n\n"
        except Exception as exc:
            yield f"event: error\ndata: {json.dumps(str(exc))}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream")
