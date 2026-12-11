"""neo4j-graphrag retrievers used by the agent tools.

- HybridCypherRetriever: vector + full-text search over chunks, then a Cypher traversal that applies the
  caller's access levels and supplier scope (a hidden chunk returns no text, only that it exists).
- VectorCypherRetriever: semantic search scoped to a supplier (related documents) or to decisions (precedents).
- Text2CypherRetriever: open questions over the structural KG. Generated Cypher passes our validator (structural
  labels only, row limit) and graphrag's EXPLAIN check (read-only) before it runs, in a read transaction.
"""

import re
from collections.abc import Callable
from typing import Any

from neo4j_graphrag.llm.base import LLMBase
from neo4j_graphrag.llm.types import LLMResponse
from neo4j_graphrag.retrievers import HybridCypherRetriever, Text2CypherRetriever, VectorCypherRetriever
from neo4j_graphrag.retrievers.text2cypher import extract_cypher

from app.db import get_driver, to_native
from app.llm import get_embedder, get_graphrag_llm

CHUNK_ACCESS = """
MATCH (node)-[:FROM_DOCUMENT]->(d:Document)
WHERE ($sids = [] OR exists { (node)-[:MENTIONS]->(s:Supplier) WHERE s.supplier_id IN $sids })
  AND NOT d.kind IN $exclude_kinds
WITH d, node, score, d.access_level IN $allowed AS visible
RETURN d.doc_id AS doc_id, d.access_level AS access_level, visible, node.chunk_id AS chunk_id, node.page AS page,
       CASE WHEN visible THEN d.title END AS title, CASE WHEN visible THEN node.text END AS text, score
ORDER BY score DESC LIMIT $limit
"""

PRECEDENTS = """
MATCH (node)-[:ABOUT]->(s:Supplier)
WHERE node.type = 'EXCEPTION' AND node.status <> 'DRAFT' AND node.risk_category IN $categories
  AND node.access_level IN $allowed AND s.supplier_id <> $sid
OPTIONAL MATCH (node)-[:DECIDED_BY]->(p:Person)
OPTIONAL MATCH (node)-[:EXCEPTION_TO]->(pc:PolicyClause)
RETURN node.decision_id AS decision_id, node.outcome AS outcome, node.decided_at AS decided_at,
       node.rationale AS rationale, node.access_level AS access_level, s.name AS supplier, p.name AS decided_by,
       pc.clause_no AS policy_no, score
ORDER BY score DESC LIMIT $limit
"""


def _records(raw: Any) -> list[dict[str, Any]]:
    return [{k: to_native(v) for k, v in record.items()} for record in raw.records]


def _lucene_safe(text: str) -> str:
    return " ".join(re.findall(r"\w+", text)) or "*"


def search_chunks(
    question: str, allowed: list[str], sids: list[str], exclude_kinds: list[str] | None = None, limit: int = 6
) -> list[dict[str, Any]]:
    retriever = HybridCypherRetriever(
        get_driver(), "chunk_embedding", "chunk_text", retrieval_query=CHUNK_ACCESS, embedder=get_embedder()
    )
    raw = retriever.get_search_results(
        query_text=_lucene_safe(question),
        top_k=40,
        query_params={"allowed": allowed, "sids": sids, "exclude_kinds": exclude_kinds or [], "limit": limit},
    )
    return _records(raw)


def related_chunks(question: str, allowed: list[str], sid: str, limit: int = 6) -> list[dict[str, Any]]:
    """Semantic search over a supplier's non-contract, non-policy documents (memos, notes)."""
    retriever = VectorCypherRetriever(get_driver(), "chunk_embedding", CHUNK_ACCESS, embedder=get_embedder())
    raw = retriever.get_search_results(
        query_text=question,
        top_k=50,
        query_params={"allowed": allowed, "sids": [sid], "exclude_kinds": ["CONTRACT", "POLICY"], "limit": limit},
    )
    return _records(raw)


def similar_decisions(situation: str, allowed: list[str], sid: str, categories: list[str]) -> list[dict[str, Any]]:
    retriever = VectorCypherRetriever(get_driver(), "decision_embedding", PRECEDENTS, embedder=get_embedder())
    raw = retriever.get_search_results(
        query_text=situation,
        top_k=20,
        query_params={"allowed": allowed, "sid": sid, "categories": categories, "limit": 5},
    )
    return _records(raw)


# ---------------------------------------------------------------- Text2Cypher

TEXT2CYPHER_EXAMPLES = [
    "USER INPUT: 'Which suppliers are registered in the UAE?' QUERY: MATCH (s:Supplier)-[:IS_ENTITY]->(c:Company) "
    "WHERE c.jurisdiction = 'AE' RETURN s.name, c.name",
    "USER INPUT: 'Who are the directors of Sunrise Chem?' QUERY: MATCH (p:Person)-[d:DIRECTOR_OF]->(c:Company) "
    "WHERE c.name CONTAINS 'Sunrise Chem' RETURN p.name, d.role, d.valid_from, d.valid_to",
]


class GuardedLLM(LLMBase):
    """Wraps the Text2Cypher LLM so every generated query is validated before graphrag executes it."""

    def __init__(self, inner: LLMBase, validate: Callable[[str], str]):
        super().__init__(model_name=inner.model_name)
        self.inner, self.validate = inner, validate

    def _guard(self, response: LLMResponse) -> LLMResponse:
        return LLMResponse(content=self.validate(extract_cypher(response.content)))

    def invoke(self, input, message_history=None, system_instruction=None, response_format=None, **kwargs):  # noqa: A002
        if isinstance(input, str):
            return self._guard(self.inner.invoke(input, message_history, system_instruction))
        return self._guard(self.inner.invoke(input, response_format=response_format, **kwargs))

    async def ainvoke(self, input, message_history=None, system_instruction=None, response_format=None, **kwargs):  # noqa: A002
        if isinstance(input, str):
            return self._guard(await self.inner.ainvoke(input, message_history, system_instruction))
        return self._guard(await self.inner.ainvoke(input, response_format=response_format, **kwargs))


def text_to_cypher(question: str, schema: str, validate) -> tuple[str, list[dict[str, Any]]]:
    retriever = Text2CypherRetriever(
        get_driver(),
        llm=GuardedLLM(get_graphrag_llm(), validate),
        neo4j_schema=schema,
        examples=TEXT2CYPHER_EXAMPLES,
    )
    raw = retriever.get_search_results(query_text=question)
    return raw.metadata["cypher"], _records(raw)
