"""End-to-end API tests against live Neo4j + Postgres, with the fake LLM. Run: pytest -m integration"""

import json

import pytest
from fastapi.testclient import TestClient

from app.db import get_driver

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module", autouse=True)
def ingested(fake_models):
    try:
        get_driver().verify_connectivity()
    except Exception:
        pytest.skip("Neo4j is not reachable: docker compose up -d neo4j postgres")
    from app.ingestion.__main__ import run_all

    run_all()


@pytest.fixture
def client(fake_llm):
    from app.main import app

    with TestClient(app) as c:
        yield c


def headers(client: TestClient, username: str) -> dict[str, str]:
    token = client.post("/auth/login", json={"username": username}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def ask(client: TestClient, question: str, username: str = "priya.analyst") -> dict:
    response = client.post("/ask", json={"question": question}, headers=headers(client, username))
    assert response.status_code == 200, response.text
    return response.json()


def evidence_text(result: dict) -> str:
    return "\n".join(e["statement"] for e in result["evidence"])


GOLDEN = [
    (
        "Who is the ultimate parent of Sunrise Chem, and is anyone in its ownership chain sanctioned?",
        ["is CRESCENT CAPITAL LTD", "matches OFAC SDN (synthetic) entry OFAC-SDN-48213"],
    ),
    (
        "Was Sunrise Chem or its parent sanctioned when we signed the 2024 MSA?",
        ["was NOT on OFAC SDN (synthetic) on the signing date 2024-03-14", "is still listed"],
    ),
    (
        "Which of our top-5 suppliers by FY26 spend have contracts that allow sub-processing of personal data?",
        ["CloudNova Data Services Pvt Ltd ranks #1", "clause 9.2 permits", "clause 9 prohibits"],
    ),
    (
        "Show every vendor that shares a director or registered address with Sunrise Chem.",
        ["shares the director Rajesh Khanna", "shares the registered address", "historical only"],
    ),
    (
        "We approved Sunrise Chem despite a failed control. Who approved it and under which clause?",
        ["Decision D-88 (EXCEPTION, APPROVED)", "Meera Iyer", "TPRM-4.3", "Evidence Q-17"],
    ),
    (
        "CloudNova is in the same situation now. What did we do in similar cases?",
        ["currently fails ISO27001-A.8", "Precedent D-88", "Precedent D-102"],
    ),
    (
        "What changed in Sunrise Chem's risk profile since the last quarterly review?",
        ["2026-09-30", "NEW since 2026-09-30: ABAC-01", "SUPERSEDED on 2026-11-20", "ownership restructuring"],
    ),
    (
        "Which open incident tickets mention vendors whose contracts expire in the next 90 days?",
        ["INC-3101", "INC-3107", "expires on 2027-01-31"],
    ),
]


@pytest.mark.parametrize(("question", "expected"), GOLDEN)
def test_golden_questions_retrieve_planted_facts(client, question, expected):
    result = ask(client, question)
    text = evidence_text(result)
    for fact in expected:
        assert fact in text
    assert result["answer"] and "[E1]" in result["answer"]


def test_permission_twist_analyst_vs_partner(client):
    question = "Summarise the termination and liability caps in Sunrise Chem's contract vs our policy."
    analyst = ask(client, question, "priya.analyst")
    partner = ask(client, question, "arjun.partner")
    assert analyst["withheld"] >= 1
    assert "Privileged" not in evidence_text(analyst) and "outside counsel" not in analyst["answer"]
    assert partner["withheld"] == 0 and "Privileged Legal Memo" in evidence_text(partner)


def test_lineage_is_permission_checked(client):
    analyst, partner = headers(client, "priya.analyst"), headers(client, "arjun.partner")
    assert client.get("/graph/lineage", params={"ref": "legal_memo_sunrise#c2"}, headers=analyst).status_code == 403
    ok = client.get("/graph/lineage", params={"ref": "legal_memo_sunrise#c2"}, headers=partner).json()
    assert ok["lineage"]["page"] == 1 and ok["visible_to_roles"] == ["risk_partner"]
    fact = client.get("/graph/lineage", params={"ref": "Q-17"}, headers=analyst).json()
    assert fact["lineage"]["invalidated_by"] == "Q-41"


def test_neighbourhood_respects_as_of(client):
    h = headers(client, "priya.analyst")
    now = client.get("/graph/neighbourhood/S-0412", headers=h).json()
    before = client.get("/graph/neighbourhood/S-0412?as_of=2024-03-14", headers=h).json()
    assert "MATCHES" in {r["type"] for r in now["rels"]}
    assert "MATCHES" not in {r["type"] for r in before["rels"]}


def test_memo_creates_draft_decision_and_approval_requires_partner(client):
    memo = ask(client, "Draft the renewal risk memo for Sunrise Chem.", "arjun.partner")
    decision_id = memo["draft_decision_id"]
    assert decision_id
    analyst, partner = headers(client, "priya.analyst"), headers(client, "arjun.partner")
    assert client.post(f"/decisions/{decision_id}/approve", headers=analyst).status_code == 403
    assert client.post(f"/decisions/{decision_id}/approve", headers=partner).json()["status"] == "APPROVED"
    listed = {d["decision_id"]: d for d in client.get("/decisions?supplier_id=S-0412", headers=analyst).json()}
    assert listed[decision_id]["decided_by"] == "Arjun Mehta" and listed[decision_id]["evidence"]


def test_review_queue_accept_links_supplier(client):
    partner = headers(client, "arjun.partner")
    queue = client.get("/admin/review-queue", headers=partner).json()
    item = next(i for i in queue if i["supplier_id"] == "S-0805")
    resolved = client.post(f"/admin/review-queue/{item['review_id']}", json={"accept": True}, headers=partner)
    assert resolved.status_code in (200, 404)  # 404 when an earlier run already resolved it


def test_text_to_sql_data_question(client):
    result = ask(client, "How many suppliers are in the vendor master?")
    assert '"suppliers": 8' in evidence_text(result)


def test_text_to_cypher_registry_question(client):
    result = ask(client, "Which companies in the ownership graph are registered in the UAE?")
    assert "Text2Cypher" in json.dumps(result["evidence"])
    assert "SUNRISE HOLDINGS FZE" in evidence_text(result)


def test_citation_checker_regenerates_once(client, fake_llm):
    fake_llm.uncited_first_answer = True
    result = ask(client, "Who is the ultimate parent of Sunrise Chem?")
    assert "no citation" not in result["answer"] and "[E1]" in result["answer"]


def test_stream_emits_steps_tokens_and_result(client):
    with client.stream(
        "POST",
        "/ask/stream",
        json={"question": "Who is the ultimate parent of Sunrise Chem?"},
        headers=headers(client, "priya.analyst"),
    ) as response:
        body = "".join(response.iter_text())
    events = [block.split("\n", 1) for block in body.strip().split("\n\n")]
    kinds = [e[0].removeprefix("event: ") for e in events]
    assert {"step", "token", "result"} <= set(kinds)
    result = json.loads(events[-1][1].removeprefix("data: "))
    assert result["suppliers"] == [{"id": "S-0412", "name": "Sunrise Chem Pvt Ltd"}]


def test_requires_auth(client):
    assert client.post("/ask", json={"question": "anything at all"}).status_code == 401


def test_graphiti_facts_are_resolved_and_partitioned_by_access_level(fake_models):
    """A Graphiti fact from a RESTRICTED episode reaches the partner but never the analyst."""
    from datetime import date

    from app import llm, memory
    from app.agent.tools import ToolContext, memory_facts
    from app.config import get_settings
    from app.db import graph_write
    from app.ingestion.resolution import resolve_extracted_entities
    from app.security import DEMO_USERS
    from tests.fakes import HashingEmbedderClient, PassthroughReranker, ScriptedGraphitiLLM, graphiti_clients

    dim = get_settings().embedding_dim
    scripted = ScriptedGraphitiLLM(
        trigger="TEST-GRAPHITI",
        source="Sunrise Chem Pvt Ltd",
        target="OFAC",
        fact="Sunrise Chem's parent faces a pending OFAC designation review (TEST-GRAPHITI).",
        valid_at="2026-11-30T00:00:00Z",
    )
    llm.use(graphiti=llm.GraphitiClients(scripted, HashingEmbedderClient(dim), PassthroughReranker()))
    memory.reset()
    try:
        memory.add_episode(
            "TEST-GRAPHITI",
            "Legal note TEST-GRAPHITI: Sunrise Chem and OFAC.",
            "test note",
            date(2026, 11, 30),
            "RESTRICTED",
        )
        assert resolve_extracted_entities("Entity") >= 1
        today = get_settings().today()
        analyst = ToolContext(DEMO_USERS["priya.analyst"].allowed_levels, today)
        partner = ToolContext(DEMO_USERS["arjun.partner"].allowed_levels, today)
        query = "OFAC designation"
        assert not [e for e in memory_facts(analyst, "S-0412", query).evidence if "TEST-GRAPHITI" in e.statement]
        facts = [e for e in memory_facts(partner, "S-0412", query).evidence if "TEST-GRAPHITI" in e.statement]
        assert facts and facts[0].access_level == "RESTRICTED" and facts[0].valid_from == date(2026, 11, 30)
    finally:
        graph_write(
            "MATCH (ep:Episodic {name: 'TEST-GRAPHITI'}) OPTIONAL MATCH (ep)-[:MENTIONS]->(e:Entity) "
            "DETACH DELETE ep, e"
        )
        llm.use(graphiti=graphiti_clients(dim))
        memory.reset()
