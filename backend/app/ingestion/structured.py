"""Structured sources -> knowledge graph: ERP vendor master + contracts, GLEIF, company registry, sanctions."""

import csv
from datetime import date
from pathlib import Path

from app.config import get_settings
from app.db import graph_write, sql_read
from app.ingestion.resolution import address_id, normalise_address


def read_csv(name: str) -> list[dict]:
    path: Path = get_settings().data_dir / "csv" / name
    with path.open(newline="", encoding="utf-8") as f:
        return [{k: (v or None) for k, v in row.items()} for row in csv.DictReader(f)]


def _date(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def load_erp() -> int:
    vendors = sql_read("erp", "SELECT * FROM vendors ORDER BY supplier_id")
    for v in vendors:
        v["aliases"] = v["aliases"].split(";") if v["aliases"] else []
    graph_write(
        """
        UNWIND $rows AS row
        MERGE (s:Supplier {supplier_id: row.supplier_id})
        SET s.name = row.name, s.aliases = row.aliases, s.alias_text = reduce(t = '', a IN row.aliases | t + ' ' + a),
            s.gstin = row.gstin, s.cin = row.cin, s.lei = row.lei, s.country = row.country, s.city = row.city,
            s.category = row.category, s.risk_tier = row.risk_tier, s.access_level = row.access_level,
            s.source = 'erp.vendors:' + row.supplier_id
        """,
        rows=vendors,
    )
    contracts = sql_read("erp", "SELECT * FROM contracts ORDER BY contract_id")
    for c in contracts:
        c["value_inr"] = float(c["value_inr"])
    graph_write(
        """
        UNWIND $rows AS row
        MATCH (s:Supplier {supplier_id: row.supplier_id})
        MERGE (k:Contract {contract_id: row.contract_id})
        SET k.type = row.type, k.title = row.title, k.signed_on = row.signed_on, k.expires_on = row.expires_on,
            k.value_inr = row.value_inr, k.doc_id = row.doc_id, k.access_level = row.access_level,
            k.source = 'erp.contracts:' + row.contract_id
        MERGE (s)-[r:PARTY_TO]->(k)
        SET r.fact_id = 'PT-' + row.contract_id, r.valid_from = row.signed_on, r.valid_to = row.expires_on,
            r.source = 'erp.contracts:' + row.contract_id, r.extraction_method = 'SQL', r.confidence = 1.0,
            r.recorded_at = datetime(), r.access_level = row.access_level
        """,
        rows=contracts,
    )
    return len(vendors) + len(contracts)


def load_gleif() -> int:
    entities = read_csv("gleif_entities.csv")
    for e in entities:
        e["address_id"] = address_id(e["registered_address"])
        e["address_normalised"] = normalise_address(e["registered_address"])
    graph_write(
        """
        UNWIND $rows AS row
        MERGE (c:Company {lei: row.lei})
        SET c.name = row.legal_name, c.jurisdiction = row.jurisdiction, c.status = row.status, c.source = 'gleif:level1'
        MERGE (a:Address {address_id: row.address_id})
        SET a.normalised = row.address_normalised, a.country = row.jurisdiction,
            a.raw = coalesce(a.raw, row.registered_address)
        MERGE (c)-[r:REGISTERED_AT]->(a)
        SET r.fact_id = 'ADDR-' + row.lei, r.raw = row.registered_address, r.source = 'gleif:level1:' + row.lei,
            r.extraction_method = 'GLEIF', r.confidence = 1.0, r.recorded_at = datetime(),
            r.valid_from = date('2000-01-01'), r.access_level = 'PUBLIC'
        """,
        rows=entities,
    )
    relationships = read_csv("gleif_relationships.csv")
    for r in relationships:
        r["kind"] = "ULTIMATE" if "ULTIMATELY" in r["relationship_type"] else "DIRECT"
        r["start_date"], r["end_date"] = _date(r["start_date"]), _date(r["end_date"])
    graph_write(
        """
        UNWIND $rows AS row
        MATCH (child:Company {lei: row.child_lei}), (parent:Company {lei: row.parent_lei})
        MERGE (child)-[r:CONSOLIDATED_BY {kind: row.kind}]->(parent)
        SET r.fact_id = 'GLEIF-' + row.child_lei + '-' + row.parent_lei + '-' + row.kind,
            r.valid_from = row.start_date, r.valid_to = row.end_date, r.source = 'gleif:level2',
            r.extraction_method = 'GLEIF', r.confidence = 1.0, r.recorded_at = datetime(), r.access_level = 'PUBLIC'
        """,
        rows=relationships,
    )
    return len(entities) + len(relationships)


def load_officers() -> int:
    officers = read_csv("officers.csv")
    for o in officers:
        o["start_date"], o["end_date"] = _date(o["start_date"]), _date(o["end_date"])
        o["pep_flag"] = o["pep_flag"] == "true"
    graph_write(
        """
        UNWIND $rows AS row
        MATCH (c:Company {lei: row.company_lei})
        MERGE (p:Person {person_id: row.person_id})
        SET p.name = row.name, p.pep_flag = row.pep_flag
        MERGE (p)-[r:DIRECTOR_OF]->(c)
        SET r.fact_id = 'REG-' + row.person_id + '-' + row.company_lei, r.role = row.role,
            r.valid_from = row.start_date, r.valid_to = row.end_date, r.source = 'registry:officers',
            r.extraction_method = 'REGISTRY', r.confidence = 1.0, r.recorded_at = datetime(), r.access_level = 'PUBLIC'
        """,
        rows=officers,
    )
    return len(officers)


def load_sanctions() -> int:
    entries = read_csv("sanctions.csv")
    for e in entries:
        e["aliases"] = e["aliases"].split(";") if e["aliases"] else []
        e["listed_on"], e["delisted_on"] = _date(e["listed_on"]), _date(e["delisted_on"])
    graph_write(
        """
        UNWIND $rows AS row
        MERGE (e:SanctionedEntity {list_id: row.list_id})
        SET e.list_name = row.list_name, e.name = row.name, e.aliases = row.aliases, e.country = row.country,
            e.listed_on = row.listed_on, e.delisted_on = row.delisted_on
        """,
        rows=entries,
    )
    return len(entries)
