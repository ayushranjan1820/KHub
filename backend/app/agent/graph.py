"""LangGraph agent: route -> retrieve -> answer -> check_citations (-> answer once more) -> propose_decision."""

import logging
import re
from collections.abc import Iterator
from datetime import date
from typing import Any, Literal, TypedDict

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from app.agent import prompts, tools
from app.agent.tools import Evidence, ToolContext, ToolResult
from app.config import get_settings
from app.ingestion.context import create_draft_decision
from app.ingestion.resolution import find_mentions, supplier_aliases
from app.llm import callbacks, get_chat_model

log = logging.getLogger(__name__)

Intent = Literal[
    "ownership_sanctions",
    "sanctions_at_signing",
    "top_spend_subprocessing",
    "shared_links",
    "clause_policy_compare",
    "decision_trace",
    "precedent_search",
    "risk_changes",
    "expiring_contracts_tickets",
    "renewal_memo",
    "open_question",
    "document_search",
]
ClauseType = Literal["TERMINATION", "LIABILITY_CAP", "SUBPROCESSING", "DATA_PROTECTION", "AUDIT"]
MAX_SUPPLIERS = 3
MAX_ANSWER_ATTEMPTS = 2


class Route(BaseModel):
    intents: list[Intent] = Field(min_length=1)
    suppliers: list[str] = Field(default_factory=list, description="Supplier names mentioned")
    contract_hint: str | None = Field(None, description="Contract mentioned, e.g. '2024 MSA'")
    clause_types: list[ClauseType] = Field(default_factory=list)
    top_n: int | None = None
    fiscal_year: str | None = Field(None, description="Like 'FY26'")
    days: int | None = Field(None, description="Look-ahead window in days")
    since: date | None = None
    decision_type: Literal["ONBOARD", "RENEW", "EXCEPTION"] | None = None


class AgentState(TypedDict, total=False):
    question: str
    user: dict[str, Any]  # user_id, name, title, allowed_levels
    route: Route
    supplier_ids: list[str]
    evidence: list[Evidence]
    withheld: int
    answer: str
    attempts: int
    unsupported: list[str]
    draft_decision_id: str | None
    errors: list[str]


# ---------------------------------------------------------------- nodes


def route(state: AgentState) -> AgentState:
    model = get_chat_model().with_structured_output(Route)
    decision = model.invoke(
        [
            SystemMessage(prompts.ROUTER.format(today=get_settings().today())),
            HumanMessage(state["question"]),
        ]
    )
    aliases = supplier_aliases()
    ids = find_mentions(state["question"], aliases)
    for name in decision.suppliers:
        ids |= find_mentions(name, aliases)
    return {"route": decision, "supplier_ids": sorted(ids)[:MAX_SUPPLIERS], "errors": []}


def _supplier_tools(r: Route, ctx: ToolContext, sid: str, question: str) -> dict[str, Any]:
    return {
        "ownership_sanctions": lambda: tools.ownership_sanctions(ctx, sid),
        "sanctions_at_signing": lambda: tools.sanctions_at_signing(ctx, sid, r.contract_hint),
        "shared_links": lambda: tools.shared_links(ctx, sid),
        "clause_policy_compare": lambda: tools.clause_policy_compare(ctx, sid, list(r.clause_types), question),
        "decision_trace": lambda: tools.decision_trace(ctx, sid, r.decision_type),
        "precedent_search": lambda: tools.precedent_search(ctx, sid),
        "risk_changes": lambda: tools.risk_changes(ctx, sid, r.since),
    }


MEMO_INTENTS = [
    "ownership_sanctions",
    "sanctions_at_signing",
    "clause_policy_compare",
    "risk_changes",
    "decision_trace",
]


def retrieve(state: AgentState) -> AgentState:
    r, question, sids = state["route"], state["question"], state["supplier_ids"]
    ctx = ToolContext(allowed_levels=state["user"]["allowed_levels"], today=get_settings().today())
    intents = list(
        dict.fromkeys(i for intent in r.intents for i in (MEMO_INTENTS if intent == "renewal_memo" else [intent]))
    )
    results: list[ToolResult] = []
    errors = list(state.get("errors", []))
    for intent in intents:
        try:
            if intent == "top_spend_subprocessing":
                results.append(tools.top_spend_subprocessing(ctx, r.top_n or 20, r.fiscal_year))
            elif intent == "expiring_contracts_tickets":
                results.append(tools.expiring_contract_tickets(ctx, r.days or 90))
            elif intent == "open_question":
                results.append(_text_to_query(question))
            elif intent == "document_search":
                results.append(tools.document_search(ctx, question, sids))
            else:
                if not sids:
                    errors.append(f"No supplier recognised for {intent}")
                for sid in sids:
                    results.append(_supplier_tools(r, ctx, sid, question)[intent]())
        except Exception as exc:  # one failing tool must not sink the whole answer
            log.exception("Tool %s failed", intent)
            errors.append(f"{intent}: {exc}")

    evidence, seen = [], set()
    for result in results:
        for ev in result.evidence:
            if ev.statement not in seen:
                seen.add(ev.statement)
                evidence.append(ev.model_copy(update={"id": f"E{len(evidence) + 1}"}))
    if not evidence:
        fallback = tools.document_search(ctx, question, sids)
        evidence = [ev.model_copy(update={"id": f"E{i}"}) for i, ev in enumerate(fallback.evidence, 1)]
        results.append(ToolResult([], fallback.withheld))
    return {"evidence": evidence, "withheld": sum(res.withheld for res in results), "errors": errors, "attempts": 0}


def _text_to_query(question: str) -> ToolResult:
    model = get_chat_model().with_structured_output(tools.GeneratedQuery)
    generated = model.invoke(
        [
            SystemMessage(
                prompts.TEXT_TO_QUERY.format(
                    graph_schema=tools.GRAPH_SCHEMA_FOR_LLM,
                    sql_schema=tools.SQL_SCHEMA_FOR_LLM,
                    today=get_settings().today(),
                )
            ),
            HumanMessage(question),
        ]
    )
    if generated.database == "graph":
        return ToolResult(tools.run_cypher(generated.query))
    return ToolResult(tools.run_sql(generated.database, generated.query))


def _format_evidence(evidence: list[Evidence]) -> str:
    return "\n".join(f"[{e.id}] ({e.source}) {e.statement}" for e in evidence) or "(no evidence found)"


def answer(state: AgentState) -> AgentState:
    memo = prompts.MEMO_FORMAT if "renewal_memo" in state["route"].intents else ""
    messages = [
        SystemMessage(
            prompts.ANSWER.format(title=state["user"]["title"], memo=memo, evidence=_format_evidence(state["evidence"]))
        ),
        HumanMessage(state["question"]),
    ]
    if state.get("unsupported"):
        messages.append(HumanMessage(prompts.CITATION_RETRY.format(sentences=state["unsupported"])))
    reply = get_chat_model().invoke(messages)
    return {"answer": str(reply.content).strip(), "attempts": state.get("attempts", 0) + 1}


_CITATION = re.compile(r"\[(E\d+(?:\s*,\s*E\d+)*)\]")
NO_EVIDENCE_SENTENCE = "The available evidence does not cover this."


def split_sentences(text: str) -> list[str]:
    sentences = []
    for line in text.splitlines():
        line = line.strip().lstrip("-*• ").strip()
        if not line or line.startswith("#") or (line.endswith(":") and len(line.split()) <= 6):
            continue
        sentences += [s.strip() for s in re.split(r"(?<=[.!?\]])\s+(?=[A-Z])", line) if s.strip()]
    return sentences


def unsupported_sentences(text: str, valid_ids: set[str]) -> list[str]:
    """Sentences with no citation, or citing an id that is not in the evidence."""
    bad = []
    for sentence in split_sentences(text):
        if sentence == NO_EVIDENCE_SENTENCE or len(sentence.split()) < 4:
            continue
        cited = {i.strip() for group in _CITATION.findall(sentence) for i in group.split(",")}
        if not cited or not cited <= valid_ids:
            bad.append(sentence)
    return bad


def check_citations(state: AgentState) -> AgentState:
    valid = {e.id for e in state["evidence"]}
    bad = unsupported_sentences(state["answer"], valid)
    if not bad or state["attempts"] < MAX_ANSWER_ATTEMPTS:
        return {"unsupported": bad}
    # Second failure: drop what cannot be supported rather than show it.
    text = state["answer"]
    for sentence in bad:
        text = text.replace(sentence, "")
    if not split_sentences(text):
        text = "\n".join(f"- {e.statement} [{e.id}]" for e in state["evidence"]) or NO_EVIDENCE_SENTENCE
    return {"answer": re.sub(r"\n{3,}", "\n\n", text).strip(), "unsupported": []}


def propose_decision(state: AgentState) -> AgentState:
    sids = state["supplier_ids"]
    if not sids:
        return {"draft_decision_id": None}
    cited = set(_CITATION.findall(state["answer"]))
    cited_ids = {i.strip() for group in cited for i in group.split(",")}
    used = [e for e in state["evidence"] if e.id in cited_ids and e.ref]
    decision_id = create_draft_decision(
        supplier_id=sids[0],
        decision_type="RENEW",
        rationale=_CITATION.sub("", state["answer"])[:1500].strip(),
        evidence=[e.ref for e in used if e.kind != "DECISION"],
        similar_to=[e.ref for e in used if e.kind == "DECISION"],
        created_by=state["user"]["user_id"],
        policy_clause="TPRM-2.1",
    )
    return {"draft_decision_id": decision_id}


# ---------------------------------------------------------------- wiring


def _after_check(state: AgentState) -> str:
    if state.get("unsupported"):
        return "answer"
    return "propose_decision" if "renewal_memo" in state["route"].intents else END


def build_graph():
    g = StateGraph(AgentState)
    for name, node in [
        ("route", route),
        ("retrieve", retrieve),
        ("answer", answer),
        ("check_citations", check_citations),
        ("propose_decision", propose_decision),
    ]:
        g.add_node(name, node)
    g.add_edge(START, "route")
    g.add_edge("route", "retrieve")
    g.add_edge("retrieve", "answer")
    g.add_edge("answer", "check_citations")
    g.add_conditional_edges("check_citations", _after_check, ["answer", "propose_decision", END])
    g.add_edge("propose_decision", END)
    return g.compile()


AGENT = build_graph()


def _config() -> dict:
    return {"callbacks": callbacks(), "run_name": "tprm-ask"}


def ask(question: str, user: dict[str, Any]) -> AgentState:
    return AGENT.invoke({"question": question, "user": user}, config=_config())


def ask_stream(question: str, user: dict[str, Any]) -> Iterator[tuple[str, Any]]:
    """Yield ("step", node), ("token", text) and finally ("result", state)."""
    state: AgentState = {"question": question, "user": user}
    for mode, payload in AGENT.stream(state, config=_config(), stream_mode=["updates", "messages"]):
        if mode == "messages":
            chunk, meta = payload
            if meta.get("langgraph_node") == "answer" and isinstance(chunk.content, str) and chunk.content:
                yield "token", chunk.content
        else:
            for node, update in payload.items():
                state.update(update or {})
                yield "step", node
    yield "result", state
