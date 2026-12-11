"""Pure-logic tests: no database, no LLM."""

from datetime import date

import jwt
import pytest

from app.agent.graph import split_sentences, unsupported_sentences
from app.agent.retrievers import GuardedLLM
from app.agent.tools import default_fiscal_year, validate_cypher, validate_sql
from app.ingestion.documents import (
    ClauseTextSplitter,
    chunk_document,
    classify_clause,
    clause_stance,
    parse_front_matter,
)
from app.ingestion.resolution import (
    best_company_match,
    find_mentions,
    name_similarity,
    normalise_address,
    normalise_name,
    sanctions_matches,
)
from app.security import DEMO_USERS, issue_token, verify_token
from eval.run_eval import score_case
from tests.fakes import FakeGraphragLLM, HashingEmbedder

COMPANIES = [
    {"lei": "L-SUN", "name": "SUNRISE CHEM PRIVATE LIMITED", "jurisdiction": "IN"},
    {"lei": "L-GRN", "name": "GREEN LEAF REAGENTS PRIVATE LIMITED", "jurisdiction": "IN"},
    {"lei": "L-VTX", "name": "VERTEX FACILITY MANAGEMENT SERVICES PRIVATE LIMITED", "jurisdiction": "IN"},
    {"lei": "L-MPK", "name": "MEDI-PACK TRADING FZCO", "jurisdiction": "AE"},
]


# ---------------------------------------------------------------- entity resolution


def test_normalise_name_strips_legal_forms_and_expands_abbreviations():
    assert normalise_name("Sunrise Chem Pvt. Ltd.") == "sunrise chem"
    assert normalise_name("Vertex Facility Svcs Pvt Ltd") == "vertex facility services"


def test_addresses_with_different_formatting_normalise_equal():
    a = "Plot 14, MIDC Industrial Area, Andheri East, Mumbai 400093"
    b = "Plot No. 14, M.I.D.C. Industrial Area, Andheri (East), Mumbai - 400093"
    assert normalise_address(a) == normalise_address(b)


@pytest.mark.parametrize(
    ("supplier", "lei", "method"),
    [
        ({"name": "Anything", "lei": "L-SUN", "country": "IN"}, "L-SUN", "LEI"),
        ({"name": "Sunrise Chem Pvt Ltd", "lei": None, "country": "IN"}, "L-SUN", "NAME_COUNTRY"),
        ({"name": "GreenLeaf Reagents Pvt Ltd", "lei": None, "country": "IN"}, "L-GRN", "FUZZY"),
    ],
)
def test_company_match_methods(supplier, lei, method):
    match = best_company_match(supplier, COMPANIES)
    assert (match.target_id, match.method) == (lei, method)


def test_abbreviated_name_scores_below_auto_link_threshold():
    match = best_company_match({"name": "Vertex Facility Svcs Pvt Ltd", "lei": None, "country": "IN"}, COMPANIES)
    assert match.target_id == "L-VTX" and match.score < 0.85


def test_never_matches_across_countries():
    assert best_company_match({"name": "Medipack Trading", "lei": None, "country": "IN"}, COMPANIES) is None
    hits = sanctions_matches(
        [{"lei": "X", "name": "MEDIPACK TRADING PRIVATE LIMITED", "jurisdiction": "IN"}],
        [{"list_id": "S1", "name": "MEDI-PACK TRADING FZCO", "aliases": [], "country": "AE"}],
        0.85,
    )
    assert hits == []


def test_name_similarity_is_symmetric_and_bounded():
    assert name_similarity("Sunrise Holdings FZE", "SUNRISE HOLDINGS FZE") == 1.0
    assert name_similarity("a", "b") == name_similarity("b", "a") <= 1.0


def test_find_mentions_matches_whole_words_only():
    aliases = {"zenith": "S-1", "apex lab": "S-2"}
    assert find_mentions("Zenith Logistics shipment delayed; Apex-Lab calibration", aliases) == {"S-1", "S-2"}
    assert find_mentions("The zenithal angle", aliases) == set()


# ---------------------------------------------------------------- documents


DOC = """---
doc_id: d1
title: Test MSA
kind: CONTRACT
access_level: CONFIDENTIAL
---
<!-- page: 1 -->
# Agreement

## 9 Sub-processing
The Supplier shall not engage sub-processors.

<!-- page: 2 -->
## 12.2 Limitation of Liability
Capped at 2x annual fees.
"""


def test_front_matter_and_clause_chunks_keep_page_and_span():
    meta, body = parse_front_matter(DOC)
    assert meta["doc_id"] == "d1" and meta["access_level"] == "CONFIDENTIAL"
    chunks = chunk_document("d1", body)
    assert [c.chunk_id for c in chunks] == ["d1#9", "d1#12.2"]
    assert [c.page for c in chunks] == [1, 2]
    assert body[chunks[1].char_start :].startswith("## 12.2")
    assert "page:" not in chunks[0].text


def test_paragraph_chunking_without_clauses():
    chunks = chunk_document("m", "<!-- page: 1 -->\n# Title\n\nFirst para.\n\n<!-- page: 2 -->\nSecond para.")
    assert [(c.text, c.page) for c in chunks] == [("First para.", 1), ("Second para.", 2)]


def test_clause_classification_and_stance():
    assert classify_clause("Limitation of Liability") == "LIABILITY_CAP"
    assert classify_clause("Liability Exclusions") == "LIABILITY_EXCLUSION"
    assert classify_clause("Post-signing Designation") == "SANCTIONS"
    assert classify_clause("Scope of Supply") == "GENERAL"
    assert clause_stance("The Supplier may not engage sub-processors") == "PROHIBITED"
    assert clause_stance("The Processor may engage sub-processors with notice") == "PERMITTED"


# ---------------------------------------------------------------- agent guards


def test_citation_checker_flags_uncited_and_unknown_ids():
    answer = (
        "Sunrise was not listed at signing [E1]. Its parent was designated later [E9].\n- This is an unsupported claim."
    )
    assert unsupported_sentences(answer, {"E1", "E2"}) == [
        "Its parent was designated later [E9].",
        "This is an unsupported claim.",
    ]
    assert unsupported_sentences("## Summary\nAll good here [E1, E2].", {"E1", "E2"}) == []


def test_split_sentences_skips_headings():
    assert split_sentences("# Memo\nSummary:\nOne [E1]. Two [E2].") == ["One [E1].", "Two [E2]."]


@pytest.mark.parametrize(
    "query", ["MATCH (n) DETACH DELETE n", "MATCH (c:Chunk) RETURN c.text", "CALL db.labels()", "MATCH (n) RETURN n; X"]
)
def test_cypher_validator_rejects(query):
    with pytest.raises(ValueError):
        validate_cypher(query)


def test_cypher_validator_adds_limit():
    assert validate_cypher("MATCH (s:Supplier) RETURN s.name").endswith("LIMIT 50")


@pytest.mark.parametrize("query", ["DELETE FROM vendors", "SELECT 1; DROP TABLE vendors", "UPDATE x SET a=1"])
def test_sql_validator_rejects(query):
    with pytest.raises(ValueError):
        validate_sql(query)


def test_sql_validator_wraps_with_limit():
    assert validate_sql("SELECT * FROM vendors") == "SELECT * FROM (SELECT * FROM vendors) AS q LIMIT 50"


def test_default_fiscal_year_is_last_completed():
    assert default_fiscal_year(date(2026, 12, 11)) == "FY26"
    assert default_fiscal_year(date(2026, 2, 1)) == "FY25"


# ---------------------------------------------------------------- security


def test_role_clearance():
    analyst, partner = DEMO_USERS["priya.analyst"], DEMO_USERS["arjun.partner"]
    assert "RESTRICTED" not in analyst.allowed_levels and "RESTRICTED" in partner.allowed_levels
    assert not analyst.can("decision:approve") and partner.can("decision:approve")


def test_jwt_round_trip_and_tamper():
    token = issue_token(DEMO_USERS["priya.analyst"])
    assert verify_token(token).user_id == "priya.analyst"
    with pytest.raises(jwt.InvalidTokenError):
        verify_token(token[:-2] + "xx")


# ---------------------------------------------------------------- embeddings and eval scoring


def test_hashing_embedder_is_deterministic_and_similarity_aware():
    emb = HashingEmbedder(384)
    a, b, c = (emb.embed_query(t) for t in ("liability cap", "liability cap uplift", "cold chain shipment"))
    assert a == emb.embed_query("liability cap")
    dot = lambda x, y: sum(i * j for i, j in zip(x, y, strict=True))  # noqa: E731
    assert dot(a, b) > dot(a, c)


def test_eval_scoring_on_recorded_answer():
    case = {
        "evidence_must_contain": ["NOT on OFAC"],
        "answer_must_contain": ["2 June 2024|2024-06-02"],
        "must_not_contain": ["outside counsel"],
    }
    recorded = {
        "answer": "The parent was designated on 2024-06-02 [E1].",
        "evidence": [{"id": "E1", "statement": "SUNRISE HOLDINGS FZE was NOT on OFAC SDN on 2024-03-14"}],
    }
    result = score_case(case, recorded)
    assert result["retrieval"] == 1.0 and result["answer"] == 1.0
    assert result["citation_pass"] == 1.0 and result["leaks"] == []


def test_text2cypher_guard_blocks_document_text_and_writes():
    for unsafe in ("MATCH (c:Chunk) RETURN c.text", "MATCH (s:Supplier) DETACH DELETE s"):
        with pytest.raises(ValueError):
            GuardedLLM(FakeGraphragLLM(cypher=unsafe), validate_cypher).invoke("Generate a Cypher statement")
    safe = GuardedLLM(FakeGraphragLLM(), validate_cypher).invoke("Generate a Cypher statement").content
    assert safe.endswith("LIMIT 50")


def test_clause_splitter_keeps_clause_ids_and_spans_for_graphrag():
    body = (
        "<!-- page: 1 -->\n## 12.1 Termination\nEither party may end.\n<!-- page: 2 -->\n## 12.2 Exception\nSee D-88."
    )
    chunks = list(ClauseTextSplitter("doc").iter_chunks(body))
    assert [c.uid for c in chunks] == ["doc#12.1", "doc#12.2"]
    assert chunks[1].metadata["page"] == 2 and chunks[1].metadata["clause_no"] == "12.2"
    assert body[chunks[0].metadata["char_start"] :].startswith("## 12.1")
