"""Unstructured documents -> lexical graph + extracted entities, built with neo4j-graphrag's SimpleKGPipeline.

Pipeline per document: ClauseTextSplitter (one chunk per contract/policy clause, keeping page and character
span) -> chunk embeddings -> LLM entity/relation extraction against a guided schema -> KG writer -> entity
resolution. Afterwards, deterministic post-processing adds the TPRM semantics: access levels, :Clause and
:PolicyClause labels with clause types, contract links, GOVERNED_BY to policy, and links from extracted
parties to curated Suppliers.

Sources are Markdown with a small `key: value` front-matter block and `<!-- page: N -->` markers. (For PDF or
DOCX, convert to this Markdown first, e.g. with Docling, and keep the page markers.)
"""

import asyncio
import hashlib
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from neo4j_graphrag.components.text_splitters.base import TextSplitter
from neo4j_graphrag.components.types import LexicalGraphConfig, TextChunk
from neo4j_graphrag.experimental.pipeline.kg_builder import SimpleKGPipeline

from app.config import get_settings
from app.db import get_driver, graph_read, graph_write
from app.ingestion.resolution import find_mentions, resolve_extracted_entities, supplier_aliases
from app.llm import extraction_fingerprint, get_embedder, get_graphrag_llm
from app.security import AccessLevel

_PAGE = re.compile(r"<!--\s*page:\s*(\d+)\s*-->")
_CLAUSE_HEADING = re.compile(r"^##\s+((?:TPRM-)?\d+(?:\.\d+)*)\s+(.+)$", re.MULTILINE)

# Ordered: first matching keyword wins. Policy and contract clauses share these types (GOVERNED_BY).
_CLAUSE_TYPES = [
    ("exclusion", "LIABILITY_EXCLUSION"),
    ("liability", "LIABILITY_CAP"),
    ("sub-process", "SUBPROCESSING"),
    ("terminat", "TERMINATION"),
    ("data protection", "DATA_PROTECTION"),
    ("personal data", "DATA_PROTECTION"),
    ("information security", "DATA_PROTECTION"),
    ("audit", "AUDIT"),
    ("sanction", "SANCTIONS"),
    ("designation", "SANCTIONS"),
    ("exception", "EXCEPTIONS"),
    ("renewal", "RENEWAL"),
]
_PROHIBITIVE = re.compile(r"\b(shall not|may not|must not|prohibited)\b", re.IGNORECASE)

LEXICAL_GRAPH = LexicalGraphConfig(
    document_node_label="Document",
    chunk_node_label="Chunk",
    chunk_to_document_relationship_type="FROM_DOCUMENT",
    next_chunk_relationship_type="NEXT_CHUNK",
    node_to_chunk_relationship_type="FROM_CHUNK",
    chunk_text_property="text",
    chunk_embedding_property="embedding",
)

# Guided extraction schema. Labels are distinct from the curated KG (Supplier, Company, Person...), so
# LLM output never overwrites curated records; it is linked to them by resolution (RESOLVES_TO).
EXTRACTION_LABELS = ["Party", "Signatory", "Regulation"]
EXTRACTION_SCHEMA = {
    "node_types": [
        {
            "label": "Party",
            "description": "An organisation named in the document: a contracting party, sub-processor, affiliate.",
            "properties": [{"name": "name", "type": "STRING"}, {"name": "role", "type": "STRING"}],
        },
        {
            "label": "Signatory",
            "description": "A person who signs or is named as an officer or contact in the document.",
            "properties": [{"name": "name", "type": "STRING"}, {"name": "title", "type": "STRING"}],
        },
        {
            "label": "Regulation",
            "description": "A law, regulation, sanctions list or standard the document refers to.",
            "properties": [{"name": "name", "type": "STRING"}],
        },
    ],
    "relationship_types": [
        {"label": "REPRESENTED_BY", "description": "The party signs or acts through this person."},
        {"label": "SUBCONTRACTS_TO", "description": "The party may delegate or sub-process work to the other."},
        {"label": "AFFILIATED_WITH", "description": "Parent, subsidiary or group relationship between parties."},
        {"label": "BOUND_BY", "description": "The party must comply with the law, list or standard."},
    ],
    "patterns": [
        ("Party", "REPRESENTED_BY", "Signatory"),
        ("Party", "SUBCONTRACTS_TO", "Party"),
        ("Party", "AFFILIATED_WITH", "Party"),
        ("Party", "BOUND_BY", "Regulation"),
    ],
    "additional_node_types": False,
    "additional_relationship_types": False,
    "additional_patterns": False,
}


@dataclass
class Chunk:
    chunk_id: str
    text: str
    page: int
    char_start: int
    char_end: int
    clause_no: str | None = None
    title: str | None = None


def parse_front_matter(raw: str) -> tuple[dict[str, str], str]:
    if not raw.startswith("---\n"):
        return {}, raw
    header, body = raw[4:].split("\n---\n", 1)
    meta = dict(line.split(": ", 1) for line in header.strip().splitlines())
    return meta, body


def classify_clause(title: str) -> str:
    lowered = title.lower()
    return next((ctype for keyword, ctype in _CLAUSE_TYPES if keyword in lowered), "GENERAL")


def clause_stance(text: str) -> str:
    return "PROHIBITED" if _PROHIBITIVE.search(text) else "PERMITTED"


def _page_at(body: str, offset: int) -> int:
    pages = [(m.start(), int(m.group(1))) for m in _PAGE.finditer(body)]
    return next((page for start, page in reversed(pages) if start <= offset), 1)


def _clean(text: str) -> str:
    return _PAGE.sub("", text).strip()


def chunk_document(doc_id: str, body: str) -> list[Chunk]:
    """One chunk per `## <number> <title>` clause; documents without clauses are chunked per paragraph."""
    headings = list(_CLAUSE_HEADING.finditer(body))
    if headings:
        chunks = []
        for i, heading in enumerate(headings):
            end = headings[i + 1].start() if i + 1 < len(headings) else len(body)
            clause_no, title = heading.group(1), heading.group(2).strip()
            text = _clean(body[heading.start() : end]).removeprefix("## ").strip()
            chunks.append(
                Chunk(
                    f"{doc_id}#{clause_no}",
                    text,
                    _page_at(body, heading.start()),
                    heading.start(),
                    end,
                    clause_no,
                    title,
                )
            )
        return chunks
    chunks = []
    for n, match in enumerate(re.finditer(r"[^\n]+(?:\n[^\n]+)*", body)):
        text = _clean(match.group())
        if text and not text.startswith("#"):
            chunks.append(Chunk(f"{doc_id}#c{n}", text, _page_at(body, match.start()), match.start(), match.end()))
    return chunks


class ClauseTextSplitter(TextSplitter):
    """graphrag TextSplitter: legal clauses are the natural retrieval and citation unit, so split on them."""

    def __init__(self, doc_id: str):
        self.doc_id = doc_id

    def iter_chunks(self, text: str) -> Iterator[TextChunk]:
        for index, c in enumerate(chunk_document(self.doc_id, text)):
            metadata = {k: v for k, v in c.__dict__.items() if k != "text" and v is not None}
            yield TextChunk(text=c.text, index=index, uid=c.chunk_id, metadata=metadata)


def _pipeline(doc_id: str) -> SimpleKGPipeline:
    return SimpleKGPipeline(
        llm=get_graphrag_llm(),
        driver=get_driver(),
        embedder=get_embedder(),
        schema=EXTRACTION_SCHEMA,
        from_file=False,
        text_splitter=ClauseTextSplitter(doc_id),
        lexical_graph_config=LEXICAL_GRAPH,
        perform_entity_resolution=True,
        on_error="IGNORE",  # a failed extraction leaves the lexical graph (chunks + embeddings) in place
    )


def load_documents() -> dict[str, int]:
    sources = []
    for path in sorted((get_settings().data_dir / "documents").glob("*.md")):
        raw = path.read_text(encoding="utf-8")
        meta, body = parse_front_matter(raw)
        sources.append((path, raw, meta, body))
    fingerprint = extraction_fingerprint()
    changed = [s for s in sources if _needs_ingest(s[2]["doc_id"], _sha256(s[1]), fingerprint)]
    asyncio.run(_build(changed, fingerprint))

    aliases = supplier_aliases()
    for path, raw, meta, body in sources:
        _annotate(meta, path, raw, body, aliases)
    resolved = resolve_extracted_entities("Party")
    _derive_mentions_from_parties()
    _link_governing_policies()
    counts = graph_read(
        "MATCH (d:Document) OPTIONAL MATCH (c:Chunk)-[:FROM_DOCUMENT]->(d) "
        "RETURN count(DISTINCT d) AS documents, count(c) AS chunks, "
        "COUNT { MATCH (p:Party|Signatory|Regulation) } AS extracted_entities"
    )[0]
    return {**counts, "rebuilt": len(changed), "parties_resolved": resolved}


def _sha256(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def _needs_ingest(doc_id: str, sha256: str, fingerprint: str) -> bool:
    """Unchanged documents built by the same models are skipped; anything else is rebuilt from scratch."""
    rows = graph_read(
        "MATCH (d:Document {doc_id: $doc_id}) RETURN d.sha256 = $sha256 AND d.fingerprint = $fingerprint AS same",
        doc_id=doc_id,
        sha256=sha256,
        fingerprint=fingerprint,
    )
    if rows and rows[0]["same"]:
        return False
    graph_write(
        """
        MATCH (d:Document {doc_id: $doc_id})
        OPTIONAL MATCH (c:Chunk)-[:FROM_DOCUMENT]->(d)
        OPTIONAL MATCH (e)-[:FROM_CHUNK]->(c)
        WITH d, collect(DISTINCT c) AS chunks, collect(DISTINCT e) AS entities
        FOREACH (e IN entities | DETACH DELETE e)
        FOREACH (c IN chunks | DETACH DELETE c)
        DETACH DELETE d
        """,
        doc_id=doc_id,
    )
    return True


async def _build(sources: list[tuple[Path, str, dict, str]], fingerprint: str) -> None:
    for path, raw, meta, body in sources:
        metadata = {**meta, "sha256": _sha256(raw), "uri": f"data/documents/{path.name}", "fingerprint": fingerprint}
        await _pipeline(meta["doc_id"]).run_async(file_path=metadata["uri"], text=body, document_metadata=metadata)


def _annotate(meta: dict, path: Path, raw: str, body: str, aliases: dict[str, str]) -> None:
    """Add the deterministic TPRM layer on top of what the pipeline wrote."""
    label = {"CONTRACT": "Clause", "POLICY": "PolicyClause"}.get(meta["kind"])
    subject = find_mentions(meta["title"], aliases)  # every chunk is about the supplier the document is about
    rows = [
        {
            "chunk_id": c.chunk_id,
            "clause_type": classify_clause(c.title) if c.title else None,
            "stance": clause_stance(c.text),
            "mentions": sorted(find_mentions(c.text, aliases) | subject),
        }
        for c in chunk_document(meta["doc_id"], body)
    ]
    graph_write(
        """
        MATCH (d:Document {doc_id: $meta.doc_id})
        SET d.ingested_at = coalesce(d.ingested_at, datetime())
        WITH d
        OPTIONAL MATCH (k:Contract {contract_id: $meta.contract_id})
        FOREACH (_ IN CASE WHEN k IS NULL THEN [] ELSE [1] END | MERGE (k)-[:DOCUMENTED_IN]->(d))
        WITH d, k
        UNWIND $rows AS row
        MATCH (ch:Chunk {chunk_id: row.chunk_id})-[:FROM_DOCUMENT]->(d)
        SET ch.doc_id = d.doc_id, ch.access_level = d.access_level, ch.clause_type = row.clause_type
        WITH ch, row, k
        CALL (ch, row, k) {
            WITH ch, row, k WHERE $label = 'Clause' AND ch.clause_no IS NOT NULL
            SET ch:Clause, ch.stance = row.stance
            MERGE (k)-[:HAS_CLAUSE]->(ch)
        }
        CALL (ch) {
            WITH ch WHERE $label = 'PolicyClause' AND ch.clause_no IS NOT NULL
            SET ch:PolicyClause, ch.policy_id = $meta.policy_id, ch.effective_from = date($meta.effective_from)
        }
        CALL (ch) {  // extracted entities inherit the most restrictive level of the text they came from
            MATCH (e)-[:FROM_CHUNK]->(ch)
            WITH e, ch WHERE e.access_level IS NULL
                OR apoc.coll.indexOf($order, e.access_level) < apoc.coll.indexOf($order, ch.access_level)
            SET e.access_level = ch.access_level
        }
        WITH ch, row
        UNWIND row.mentions AS supplier_id
        MATCH (s:Supplier {supplier_id: supplier_id})
        MERGE (ch)-[m:MENTIONS]->(s)
        SET m.extraction_method = coalesce(m.extraction_method, 'ALIAS_MATCH'), m.confidence = 0.9
        """,
        meta=meta,
        rows=rows,
        label=label,
        order=[level.value for level in AccessLevel],
    )


def _derive_mentions_from_parties() -> None:
    graph_write(
        """
        MATCH (ch:Chunk)<-[:FROM_CHUNK]-(:Party)-[r:RESOLVES_TO]->(s:Supplier)
        MERGE (ch)-[m:MENTIONS]->(s)
        ON CREATE SET m.extraction_method = 'LLM_EXTRACTION', m.confidence = r.confidence
        """
    )


def _link_governing_policies() -> None:
    graph_write(
        """
        MATCH (c:Clause), (p:PolicyClause)
        WHERE c.clause_type = p.clause_type AND c.clause_type <> 'GENERAL'
        MERGE (c)-[:GOVERNED_BY]->(p)
        """
    )
