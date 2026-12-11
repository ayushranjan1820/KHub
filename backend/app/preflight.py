"""Check that everything the app needs is reachable before starting it: `python -m app.preflight`.

Neo4j and Postgres are provided outside this repository (by Docker via docker-compose.yml, or by servers your
platform team runs); their addresses come from .env. Exits with status 1 and a short fix-it message per problem.
"""

import sys

from sqlalchemy import text

from app.config import get_settings
from app.db import get_driver, get_engine


def check_neo4j() -> str | None:
    s = get_settings()
    try:
        driver = get_driver()
        driver.verify_connectivity()
        version = driver.execute_query("CALL dbms.components() YIELD versions RETURN versions[0] AS v").records[0]["v"]
    except Exception as exc:
        return f"Neo4j at {s.neo4j_uri} is not reachable as {s.neo4j_user} ({exc}). Check NEO4J_URI/USER/PASSWORD."
    major, minor = (int(p) for p in version.split(".")[:2])
    if (major, minor) < (5, 23):
        return f"Neo4j {version} is too old: 5.23 or newer is needed (5.26 LTS recommended)."
    try:
        driver.execute_query("RETURN apoc.version() AS v")
    except Exception:
        return "Neo4j has no APOC core plugin; neo4j-graphrag needs it (Docker: NEO4J_PLUGINS='[\"apoc\"]')."
    return None


def check_postgres(name: str, url: str, table: str) -> str | None:
    try:
        with get_engine(name).connect() as conn:
            conn.execute(text(f"SELECT 1 FROM {table} LIMIT 1"))
    except Exception as exc:
        return (
            f"Postgres database '{name}' ({url.split('@')[-1]}) is not ready ({type(exc).__name__}). Seed it once "
            f"with data/sql/*.sql (docker compose does this automatically; otherwise: psql -U postgres -f <file>)."
        )
    return None


def main() -> int:
    s = get_settings()
    problems = [
        check_neo4j(),
        check_postgres("erp", s.erp_database_url, "vendors"),
        check_postgres("spend", s.spend_database_url, "purchase_orders"),
    ]
    if missing := s.missing_azure_settings():
        problems.append(f"Azure OpenAI is not configured: set {', '.join(missing)} in .env.")
    problems = [p for p in problems if p]
    for p in problems:
        print(f"  [x] {p}")
    if not problems:
        print("  [ok] Neo4j (with APOC), Postgres erp + spend and Azure OpenAI settings")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
