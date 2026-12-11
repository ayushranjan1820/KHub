"""Database access: Neo4j (graph) and the read-only SQL source systems (ERP, spend)."""

from functools import lru_cache
from typing import Any

from neo4j import READ_ACCESS, WRITE_ACCESS, Driver, GraphDatabase
from sqlalchemy import Engine, create_engine, text

from app.config import get_settings


@lru_cache
def get_driver() -> Driver:
    s = get_settings()
    return GraphDatabase.driver(s.neo4j_uri, auth=(s.neo4j_user, s.neo4j_password), notifications_min_severity="OFF")


def to_native(value: Any) -> Any:
    """Convert Neo4j temporal values (recursively) to Python date/datetime."""
    if isinstance(value, dict):
        return {k: to_native(v) for k, v in value.items()}
    if isinstance(value, list):
        return [to_native(v) for v in value]
    if hasattr(value, "to_native"):
        return value.to_native()
    return value


def _rows(tx, query: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    return [to_native(record.data()) for record in tx.run(query, **params)]


def graph_read(query: str, **params: Any) -> list[dict[str, Any]]:
    """Run Cypher in a READ transaction: the server rejects any write inside it."""
    with get_driver().session(default_access_mode=READ_ACCESS) as session:
        return session.execute_read(_rows, query, params)


def graph_write(query: str, **params: Any) -> list[dict[str, Any]]:
    with get_driver().session(default_access_mode=WRITE_ACCESS) as session:
        return session.execute_write(_rows, query, params)


@lru_cache
def get_engine(source: str) -> Engine:
    s = get_settings()
    urls = {"erp": s.erp_database_url, "spend": s.spend_database_url}
    if source not in urls:
        raise ValueError(f"Unknown SQL source: {source}")
    return create_engine(urls[source], pool_pre_ping=True)


def sql_read(source: str, sql: str, **params: Any) -> list[dict[str, Any]]:
    """Run a SELECT as the read-only DB user inside a read-only transaction."""
    with get_engine(source).connect() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))
        return [dict(r) for r in conn.execute(text(sql), params).mappings().all()]


def close() -> None:
    if get_driver.cache_info().currsize:
        get_driver().close()
        get_driver.cache_clear()
