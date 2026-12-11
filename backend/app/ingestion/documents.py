"""Unstructured documents -> Document/Chunk nodes. A contract clause or policy clause is one chunk.

Sources are Markdown with a small `key: value` front-matter block and `<!-- page: N -->` markers, so
citations can point to doc + page + character span. (For PDF/DOCX, convert to this Markdown first,
e.g. with Docling, and keep the page markers.)
"""

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from app.config import get_settings
from app.db import graph_write
from app.ingestion.resolution import find_mentions, supplier_aliases
from app.llm import get_embedder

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


def load_documents() -> dict[str, int]:
    embedder = get_embedder()
    aliases = supplier_aliases()
    totals = {"documents": 0, "chunks": 0}
    for path in sorted((get_settings().data_dir / "documents").glob("*.md")):
        raw = path.read_text(encoding="utf-8")
        meta, body = parse_front_matter(raw)
        chunks = chunk_document(meta["doc_id"], body)
        vectors = embedder.embed_documents([c.text for c in chunks])
        # Every chunk is about the supplier the document is about, even if the chunk never names it.
        subject = find_mentions(meta["title"], aliases)
        rows = [
            {
                **c.__dict__,
                "embedding": vec,
                "clause_type": classify_clause(c.title) if c.title else None,
                "stance": clause_stance(c.text),
                "mentions": sorted(find_mentions(c.text, aliases) | subject),
            }
            for c, vec in zip(chunks, vectors, strict=True)
        ]
        _write_document(meta, path, raw, rows)
        totals["documents"] += 1
        totals["chunks"] += len(rows)
    _link_governing_policies()
    return totals


def _write_document(meta: dict, path: Path, raw: str, rows: list[dict]) -> None:
    label = {"CONTRACT": "Clause", "POLICY": "PolicyClause"}.get(meta["kind"])
    graph_write(
        """
        MERGE (d:Document {doc_id: $meta.doc_id})
        SET d.title = $meta.title, d.kind = $meta.kind, d.access_level = $meta.access_level,
            d.uri = $uri, d.sha256 = $sha256, d.ingested_at = datetime()
        WITH d
        OPTIONAL MATCH (k:Contract {contract_id: $meta.contract_id})
        FOREACH (_ IN CASE WHEN k IS NULL THEN [] ELSE [1] END | MERGE (k)-[:DOCUMENTED_IN]->(d))
        WITH d, k
        UNWIND $rows AS row
        MERGE (ch:Chunk {chunk_id: row.chunk_id})
        SET ch.doc_id = $meta.doc_id, ch.text = row.text, ch.page = row.page, ch.char_start = row.char_start,
            ch.char_end = row.char_end, ch.embedding = row.embedding, ch.access_level = $meta.access_level,
            ch.clause_no = row.clause_no, ch.title = row.title, ch.clause_type = row.clause_type
        MERGE (d)-[:HAS_CHUNK]->(ch)
        WITH ch, row, k
        CALL (ch, row, k) {
            WITH ch, row, k WHERE $label = 'Clause' AND row.clause_no IS NOT NULL
            SET ch:Clause, ch.stance = row.stance
            MERGE (k)-[:HAS_CLAUSE]->(ch)
        }
        CALL (ch, row) {
            WITH ch, row WHERE $label = 'PolicyClause' AND row.clause_no IS NOT NULL
            SET ch:PolicyClause, ch.policy_id = $meta.policy_id, ch.effective_from = date($meta.effective_from)
        }
        WITH ch, row
        UNWIND row.mentions AS supplier_id
        MATCH (s:Supplier {supplier_id: supplier_id})
        MERGE (ch)-[m:MENTIONS]->(s)
        SET m.extraction_method = 'ALIAS_MATCH', m.confidence = 0.9
        """,
        meta=meta,
        uri=f"data/documents/{path.name}",
        sha256=hashlib.sha256(raw.encode()).hexdigest(),
        rows=rows,
        label=label,
    )


def _link_governing_policies() -> None:
    graph_write(
        """
        MATCH (c:Clause), (p:PolicyClause)
        WHERE c.clause_type = p.clause_type AND c.clause_type <> 'GENERAL'
        MERGE (c)-[:GOVERNED_BY]->(p)
        """
    )
