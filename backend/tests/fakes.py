"""Offline stand-ins for the Azure OpenAI clients, one per framework interface (see app.llm)."""

import hashlib
import math
import re
import types
import typing
from typing import Any

from graphiti_core.cross_encoder.client import CrossEncoderClient
from graphiti_core.embedder.client import EmbedderClient
from graphiti_core.llm_client.client import LLMClient
from graphiti_core.llm_client.config import LLMConfig
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import RunnableLambda
from neo4j_graphrag.embeddings.base import Embedder
from neo4j_graphrag.llm.base import LLMBase
from neo4j_graphrag.llm.types import LLMResponse
from pydantic import BaseModel

from app.agent.graph import Route
from app.agent.tools import GeneratedQuery
from app.llm import GraphitiClients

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
    ("how many suppliers", {"intents": ["data_question"]}),
    ("registered in", {"intents": ["registry_question"]}),
]

REGISTRY_CYPHER = "MATCH (c:Company) WHERE c.jurisdiction = 'AE' RETURN c.name AS company ORDER BY company"


class FakeChatModel(BaseChatModel):
    """LangChain chat model: routes by keyword and answers by citing every evidence line it was given."""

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
            raise NotImplementedError(schema)

        return RunnableLambda(respond)


class FakeGraphragLLM(LLMBase):
    """neo4j-graphrag LLM: extracts nothing from documents and writes a fixed query for Text2Cypher."""

    def __init__(self, cypher: str = REGISTRY_CYPHER):
        super().__init__(model_name="fake")
        self.cypher = cypher

    def invoke(self, input, message_history=None, system_instruction=None, response_format=None, **kwargs):  # noqa: A002
        text = input if isinstance(input, str) else " ".join(str(m["content"]) for m in input)
        if "Generate a Cypher statement" in text:
            return LLMResponse(content=self.cypher)
        return LLMResponse(content='{"nodes": [], "relationships": []}')

    async def ainvoke(self, input, message_history=None, system_instruction=None, response_format=None, **kwargs):  # noqa: A002
        return self.invoke(input, message_history, system_instruction, response_format, **kwargs)


_TOKEN = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset(
    "a an and are as at be by for from has have in is it its of on or that the this to was were with".split()
)


def hashing_embedding(text: str, dim: int) -> list[float]:
    """Deterministic feature-hashing embedding: similar wording gives similar vectors."""
    tokens = [t for t in _TOKEN.findall(text.lower()) if t not in _STOPWORDS]
    features = tokens + [f"{a}_{b}" for a, b in zip(tokens, tokens[1:], strict=False)]
    vec = [0.0] * dim
    for feature in features:
        digest = hashlib.md5(feature.encode()).digest()
        vec[int.from_bytes(digest[:4], "little") % dim] += 1.0 if digest[4] % 2 else -1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


class HashingEmbedder(Embedder):
    """neo4j-graphrag Embedder."""

    def __init__(self, dim: int):
        super().__init__()
        self.dim = dim

    def embed_query(self, text: str) -> list[float]:
        return hashing_embedding(text, self.dim)


# ---------------------------------------------------------------- Graphiti


def _default(annotation: Any) -> Any:
    origin = typing.get_origin(annotation)
    if origin in (list, set, tuple):
        return []
    if origin is dict:
        return {}
    if origin in (typing.Union, types.UnionType):
        args = typing.get_args(annotation)
        return None if type(None) in args else _default(args[0])
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return _empty(annotation)
    return {str: "", int: 0, float: 0.0, bool: False}.get(annotation)


def _empty(model: type[BaseModel]) -> dict[str, Any]:
    return {name: _default(f.annotation) for name, f in model.model_fields.items() if f.is_required()}


class FakeGraphitiLLM(LLMClient):
    """Returns the empty form of whatever Graphiti asks for: no entities, no facts."""

    def __init__(self):
        super().__init__(LLMConfig(model="fake"))

    async def _generate_response(self, messages, response_model=None, max_tokens=0, model_size=None):
        return _empty(response_model) if response_model else {}


class HashingEmbedderClient(EmbedderClient):
    def __init__(self, dim: int):
        self.dim = dim

    async def create(self, input_data) -> list[float]:
        return hashing_embedding(str(input_data), self.dim)

    async def create_batch(self, input_data_list: list[str]) -> list[list[float]]:
        return [hashing_embedding(t, self.dim) for t in input_data_list]


class PassthroughReranker(CrossEncoderClient):
    async def rank(self, query: str, passages: list[str]) -> list[tuple[str, float]]:
        return [(p, 1.0 - i / max(len(passages), 1)) for i, p in enumerate(passages)]


def graphiti_clients(dim: int) -> GraphitiClients:
    return GraphitiClients(llm=FakeGraphitiLLM(), embedder=HashingEmbedderClient(dim), reranker=PassthroughReranker())


class ScriptedGraphitiLLM(FakeGraphitiLLM):
    """Extracts one scripted fact from any episode that mentions `trigger`; everything else stays empty."""

    def __init__(self, trigger: str, source: str, target: str, fact: str, valid_at: str):
        super().__init__()
        self.trigger, self.source, self.target, self.fact, self.valid_at = trigger, source, target, fact, valid_at

    async def _generate_response(self, messages, response_model=None, max_tokens=0, model_size=None):
        text = " ".join(str(m.content) for m in messages)
        name = response_model.__name__ if response_model else ""
        if self.trigger in text and name == "ExtractedEntities":
            return {
                "extracted_entities": [
                    {"name": self.source, "entity_type_id": 1},  # Vendor
                    {"name": self.target, "entity_type_id": 2},  # Authority
                ]
            }
        if self.trigger in text and name == "ExtractedEdges":
            edge = {
                "source_entity_name": self.source,
                "target_entity_name": self.target,
                "relation_type": "FACES_DESIGNATION_BY",
                "fact": self.fact,
                "valid_at": self.valid_at,
            }
            return {"edges": [edge]}
        return await super()._generate_response(messages, response_model, max_tokens, model_size)
