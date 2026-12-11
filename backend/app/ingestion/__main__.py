"""Run the full ingestion: `python -m app.ingestion`. Every step MERGEs, so re-running is safe."""

import logging
from importlib.resources import files

from app.config import get_settings
from app.db import close, graph_read, graph_write
from app.ingestion import context, documents, resolution, structured


def apply_schema() -> None:
    ddl = files("app").joinpath("schema.cypher").read_text()
    ddl = ddl.replace("$embedding_dim", str(get_settings().embedding_dim))
    statements = [s.strip() for s in ddl.split(";")]
    for statement in statements:
        body = "\n".join(line for line in statement.splitlines() if not line.strip().startswith("//"))
        if body.strip():
            graph_write(body)


def run_all() -> dict[str, object]:
    apply_schema()
    report: dict[str, object] = {
        "erp": structured.load_erp(),
        "gleif": structured.load_gleif(),
        "officers": structured.load_officers(),
        "sanctions": structured.load_sanctions(),
        "entity_resolution": resolution.link_suppliers(),
        "sanctions_matches": resolution.match_sanctions(),
        "documents": documents.load_documents(),
        "questionnaire_facts": context.load_questionnaires(),
        "episodes": context.load_episodes(),
        "decisions": context.load_decisions(),
    }
    report["graph"] = graph_read("MATCH (n) WITH labels(n)[0] AS label, count(*) AS n RETURN label, n ORDER BY label")
    return report


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    try:
        for step, result in run_all().items():
            print(f"{step:>20}: {result}")
    finally:
        close()
