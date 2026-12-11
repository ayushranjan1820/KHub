"""Shared fixtures. A scripted fake chat model replaces the real LLM, so tests need no API key."""

import re
from typing import Any

import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import RunnableLambda

from app import llm
from app.agent.graph import Route
from app.agent.tools import GeneratedQuery

# Keyword routing that mirrors what a real model returns for the golden questions.
ROUTES: list[tuple[str, dict[str, Any]]] = [
    ("renewal risk memo", {"intents": ["renewal_memo"]}),
    ("ultimate parent", {"intents": ["ownership_sanctions"]}),
    ("when we signed", {"intents": ["sanctions_at_signing"], "contract_hint": "2024 MSA"}),
    ("sub-processing", {"intents": ["top_spend_subprocessing"], "top_n": 5, "fiscal_year": "FY26"}),
    ("shares a director", {"intents": ["shared_links"]}),
    ("termination and liability", {"intents": ["clause_policy_compare"]}),
    ("who approved", {"intents": ["decision_trace"], "decision_type": "EXCEPTION"}),
    ("similar cases", {"intents": ["precedent_search"]}),
    ("what changed", {"intents": ["risk_changes"]}),
    ("expire in the next", {"intents": ["expiring_contracts_tickets"], "days": 90}),
    ("how many suppliers", {"intents": ["open_question"]}),
]


class FakeChatModel(BaseChatModel):
    """Answers by citing every evidence line it was given; routes by keyword."""

    uncited_first_answer: bool = False
    calls: int = 0

    @property
    def _llm_type(self) -> str:
        return "fake"

    def _generate(self, messages: list[BaseMessage], stop=None, run_manager=None, **kwargs) -> ChatResult:
        self.calls += 1
        system = str(messages[0].content)
        ids = re.findall(r"^\[(E\d+)\]", system, re.MULTILINE)
        retrying = len(messages) > 2
        if self.uncited_first_answer and not retrying:
            text = "This sentence has no citation at all."
        elif ids:
            text = "\n".join(f"- Evidence item {i} supports this finding [{i}]." for i in ids)
        else:
            text = "The available evidence does not cover this."
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=text))])

    def with_structured_output(self, schema, **kwargs):
        def respond(messages: list[BaseMessage]):
            question = str(messages[-1].content).lower()
            if schema is Route:
                spec = next((s for key, s in ROUTES if key in question), {"intents": ["document_search"]})
                return Route(**spec)
            if schema is GeneratedQuery:
                return GeneratedQuery(database="erp", query="SELECT count(*) AS suppliers FROM vendors")
            return schema(facts=[])

        return RunnableLambda(respond)


@pytest.fixture
def fake_llm():
    model = FakeChatModel()
    llm.set_chat_model(model)
    yield model
    llm.set_chat_model(None)
