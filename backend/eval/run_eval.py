"""Evaluate the agent on the golden set with the configured (real) LLM, then apply the CI gate.

    python -m eval.run_eval            # report + gate (exit code 1 on failure)
    python -m eval.run_eval --ragas    # also compute Ragas faithfulness (pip install -e ".[eval]")

Metrics: retrieval (expected facts present in evidence), answer (expected facts in the answer),
citation pass rate (sentences backed by valid evidence ids), and leakage (forbidden content shown).
"""

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from app.agent.graph import split_sentences, unsupported_sentences

HERE = Path(__file__).parent
GATE = {"retrieval": 0.95, "citation_pass": 0.98, "leaks": 0}


def _contains(text: str, expected: str) -> bool:
    """`expected` may list alternatives separated by '|'."""
    return any(alt.lower() in text.lower() for alt in expected.split("|"))


def score_case(case: dict, result: dict) -> dict:
    evidence_text = "\n".join(e["statement"] for e in result["evidence"])
    answer = result["answer"]
    retrieval = [_contains(evidence_text, x) for x in case["evidence_must_contain"]]
    answer_hits = [_contains(answer, x) for x in case["answer_must_contain"]]
    sentences = [s for s in split_sentences(answer) if len(s.split()) >= 4]
    bad = unsupported_sentences(answer, {e["id"] for e in result["evidence"]})
    return {
        "retrieval": sum(retrieval) / len(retrieval) if retrieval else 1.0,
        "answer": sum(answer_hits) / len(answer_hits) if answer_hits else 1.0,
        "citation_pass": 1 - len(bad) / len(sentences) if sentences else 1.0,
        "leaks": [x for x in case["must_not_contain"] if _contains(answer + evidence_text, x)],
    }


def run(use_ragas: bool) -> dict:
    from app.agent.graph import ask
    from app.security import DEMO_USERS

    cases = [json.loads(line) for line in (HERE / "golden_qa.jsonl").read_text().splitlines() if line.strip()]
    rows = []
    for case in cases:
        user = DEMO_USERS[case["persona"]]
        state = ask(
            case["question"],
            {"user_id": user.user_id, "name": user.name, "title": user.title, "allowed_levels": user.allowed_levels},
        )
        result = {"answer": state["answer"], "evidence": [e.model_dump(mode="json") for e in state["evidence"]]}
        rows.append({"id": case["id"], **score_case(case, result), **result})
        print(
            f"{case['id']:>11}  retrieval={rows[-1]['retrieval']:.2f}  answer={rows[-1]['answer']:.2f}  "
            f"citations={rows[-1]['citation_pass']:.2f}  leaks={rows[-1]['leaks']}"
        )
    summary = {
        "retrieval": sum(r["retrieval"] for r in rows) / len(rows),
        "answer": sum(r["answer"] for r in rows) / len(rows),
        "citation_pass": sum(r["citation_pass"] for r in rows) / len(rows),
        "leaks": sum(len(r["leaks"]) for r in rows),
    }
    if use_ragas:
        summary["ragas_faithfulness"] = _ragas_faithfulness(cases, rows)
    return {"summary": summary, "cases": rows}


def _ragas_faithfulness(cases: list[dict], rows: list[dict]) -> float:
    from langchain_core.language_models import BaseChatModel
    from ragas import EvaluationDataset, evaluate
    from ragas.llms import LangchainLLMWrapper
    from ragas.metrics import Faithfulness

    from app.llm import get_chat_model

    model: BaseChatModel = get_chat_model()
    dataset = EvaluationDataset.from_list(
        [
            {
                "user_input": c["question"],
                "response": r["answer"],
                "retrieved_contexts": [e["statement"] for e in r["evidence"]],
            }
            for c, r in zip(cases, rows, strict=True)
        ]
    )
    result = evaluate(dataset, metrics=[Faithfulness()], llm=LangchainLLMWrapper(model))
    return float(result.to_pandas()["faithfulness"].mean())


def gate(summary: dict) -> list[str]:
    failures = []
    if summary["retrieval"] < GATE["retrieval"]:
        failures.append(f"retrieval {summary['retrieval']:.2f} < {GATE['retrieval']}")
    if summary["citation_pass"] < GATE["citation_pass"]:
        failures.append(f"citation pass rate {summary['citation_pass']:.2f} < {GATE['citation_pass']}")
    if summary["leaks"] > GATE["leaks"]:
        failures.append(f"{summary['leaks']} restricted-content leak(s)")
    return failures


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--ragas", action="store_true")
    report = run(parser.parse_args().ragas)
    out = HERE / "reports" / f"eval-{datetime.now(UTC):%Y%m%dT%H%M%S}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(report, indent=2, default=str))
    print(json.dumps(report["summary"], indent=2), f"\nReport: {out}")
    failures = gate(report["summary"])
    if failures:
        print("GATE FAILED:", "; ".join(failures))
        sys.exit(1)
    print("GATE PASSED")
