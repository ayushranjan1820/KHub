# TPRM Copilot: Third-Party Risk Copilot

A procurement, risk or audit analyst asks plain-English questions about suppliers. The copilot answers from SQL
source systems, contracts, policies, emails and tickets. Every answer is **cited, time-aware ("as of") and scoped to
the user's role**.

- A **knowledge graph** in Neo4j holds who is who and who owns whom.
- A **temporal context graph** in the same database records:
  - when each fact was true;
  - where it came from;
  - who may see it;
  - which past decisions set a precedent.

## Architecture

```
 Sources                     Ingestion (python -m app.ingestion)        Neo4j (one database)
 ─────────                   ───────────────────────────────────       ──────────────────────────────
 Postgres erp  (vendors,     structured.py  ─┐                          Knowledge graph
   contracts, reviews)                       ├─ resolution.py ────────▶  Supplier, Company, Person,
 Postgres spend (POs)        (GLEIF, registry│   LEI → name+country →    Address, Contract, Sanctioned…
 CSV: GLEIF L1/L2, officers,  sanctions)     │   fuzzy → review queue   Context graph
   sanctions, questionnaires                 │                           RiskFact (bitemporal, invalidation),
 Markdown: contracts,        documents.py  ──┤  clause = chunk,          Episode, Decision, PolicyClause
   policy, legal memo                        │  page + char span         Chunk (+Clause/PolicyClause labels)
 JSON: emails, tickets,      context.py    ──┘  facts, episodes,         vector + full-text indexes
   decisions                                    decision traces

 Agent (LangGraph)                                                     API (FastAPI) → Web (Next.js + NVL)
 route ──▶ retrieve ──▶ answer ──▶ check_citations ──▶ propose_decision
 (LLM)    (Cypher/SQL   (LLM,       (regenerate once,  (memo → DRAFT Decision,
           templates,    cites       then drop          human approves)
           permission-   [E#] only)  unsupported)
           filtered)
```

Every fact (edge or `RiskFact`) carries `fact_id`, `valid_from`, `valid_to`, `recorded_at`, `source`,
`extraction_method`, `confidence` and `access_level`.

## Repository layout

```
├── docker-compose.yml        neo4j, postgres (seeded from data/sql), api, web
├── .env.example              all settings; copy to .env
├── data/                     synthetic sources with planted facts (demo data + eval ground truth)
│   ├── sql/  csv/  documents/  events/
├── backend/
│   ├── app/
│   │   ├── main.py  config.py  db.py  llm.py  security.py  schema.cypher
│   │   ├── ingestion/        structured, documents, context (temporal CG), resolution (ER)
│   │   ├── agent/            graph.py (LangGraph), tools.py (retrievers), prompts.py
│   │   └── routes/           auth, ask, graph, decisions, admin
│   ├── tests/                unit (no services) + integration (live DBs, fake LLM)
│   └── eval/                 golden_qa.jsonl + run_eval.py (metrics + CI gate)
└── web/                      Next.js app: app/ (pages), components/, lib/ (api client, design tokens)
```

## Quick start

Requirements: Docker, Python 3.15, Node 22.

```bash
cp .env.example .env              # then set LLM_MODEL and the provider's API key (see below)
docker compose up -d neo4j postgres

cd backend
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev,anthropic]"  # or ".[dev,openai]", matching LLM_MODEL
python -m app.ingestion            # loads all sources; safe to re-run
uvicorn app.main:app --reload      # http://localhost:8000/docs

cd ../web
npm install && npm run dev         # http://localhost:3000
```

Or run everything with `docker compose up --build`, then run `docker compose exec api python -m app.ingestion`.

### LLM configuration (required)

`LLM_MODEL` takes any LangChain `provider:model` string. Set the provider's API key as an environment variable:

| Provider | `LLM_MODEL` | Key variable | Extra |
|---|---|---|---|
| Anthropic | `anthropic:<model-id>` | `ANTHROPIC_API_KEY` | `.[anthropic]` |
| OpenAI | `openai:<model-id>` | `OPENAI_API_KEY` | `.[openai]` |
| Azure OpenAI | `azure_openai:<deployment>` | `AZURE_OPENAI_API_KEY`, `AZURE_OPENAI_ENDPOINT` | `.[openai]` |

The model must support structured output, which the router and the episode fact extraction rely on.

Embeddings default to `hashing`, a deterministic offline embedder, so ingestion needs no key. Set `EMBEDDING_MODEL`
(for example `openai:text-embedding-3-small`) and the matching `EMBEDDING_DIM`, then re-run ingestion.

The API refuses to start without `LLM_MODEL`. Ingestion runs without it, but then it only links emails and tickets
to suppliers and skips extracting facts from them.

## Demo script

The two personas are switched from the header:

| Persona | Role | Can see | Can do |
|---|---|---|---|
| Priya Sharma | Procurement Analyst | PUBLIC, INTERNAL, CONFIDENTIAL | ask, draft decisions |
| Arjun Mehta | Risk Partner | everything including RESTRICTED | approve decisions, run ingestion, resolve ER queue |

| # | Question | What it shows |
|---|---|---|
| 1 | Who is the ultimate parent of Sunrise Chem, and is anyone in its ownership chain on a sanctions list? | Multi-hop ownership (GLEIF) and a sanctions match on the parent |
| 2 | Was Sunrise Chem or its parent sanctioned when we signed the 2024 MSA? | As-of reasoning: not listed on 2024-03-14, listed on 2024-06-02, plus the Legal email |
| 3 | Which of our top-5 suppliers by FY26 spend have contracts that allow sub-processing of personal data? | SQL aggregation joined to clause semantics: CloudNova and Orion |
| 4 | Show every vendor that shares a director or registered address with Sunrise Chem. | Hidden links: Medipack (director), Zenith (address), Apex (historical only) |
| 5 | Summarise the termination and liability caps in Sunrise Chem's contract vs our policy. | **Permission twist:** the analyst sees "1 restricted source withheld"; the partner gets the NDA legal memo cited |
| 6 | Who approved Sunrise Chem despite the failed ISO-27001 control, on what evidence, under which clause? | Decision trace: D-88, the CPO, TPRM-4.3, Q-17 and clause 12.2 |
| 7 | CloudNova is in the same situation now. What did we do in similar cases? | Precedent search over decision embeddings: D-88 and D-102 |
| 8 | What changed in Sunrise Chem's risk profile since the last quarterly review? | New and superseded (invalidated) facts since 2026-09-30 |
| 9 | Which open incident tickets mention vendors whose contracts expire in the next 90 days? | SQL dates joined to entity-linked tickets |
| 10 | Draft the renewal risk memo for Sunrise Chem. | Runs several tools, writes a cited memo and creates a DRAFT decision for approval |

`DEMO_TODAY=2026-12-11` keeps these answers stable.

## API

| Method and path | Purpose |
|---|---|
| `POST /auth/login`, `GET /auth/me`, `GET /auth/users` | Demo JWT login (swap in OIDC in `security.py`) |
| `POST /ask`, `POST /ask/stream` | Answer with evidence. The stream sends server-sent events: `step`, `token`, `result` |
| `GET /graph/neighbourhood/{supplier_id}?as_of=` | NVL subgraph, with edges filtered to their validity window |
| `GET /graph/lineage?ref=` | Provenance of a chunk, fact, episode or decision, with an access check |
| `GET /graph/suppliers` | Supplier list |
| `GET /decisions`, `POST /decisions`, `POST /decisions/{id}/approve` and `/reject` | Decision traces and approval by a person |
| `POST /admin/ingest`, `GET` and `POST /admin/review-queue`, `GET /admin/status` | Operations |

## Guardrails

- **Permissions are enforced in the queries, never by the LLM.**
  - Every tool receives the user's allowed access levels.
  - Rows the user may not see come back with their text redacted and are only counted (`withheld`).
  - Lineage returns 403 for restricted items.
- **High-stakes questions use fixed Cypher templates:** ownership, sanctions and decision traces.
- **LLM-written Cypher and SQL is limited:**
  - read-only sessions and transactions, a keyword validator and a row limit;
  - it can only reach structural graph labels, so it never sees document text.
- **Citations:**
  - Every sentence must cite valid `[E#]` evidence ids.
  - An answer that fails the check is regenerated once, then any unsupported sentences are dropped.
- **Email and ticket text is treated as data.** Prompts say so explicitly, and the golden set includes a
  prompt-injection email (`INJ`).
- **Entity resolution never auto-merges across countries.** Matches scoring below 0.85 go to the review queue.

## Tests and evaluation

```bash
cd backend
pytest tests/test_unit.py         # pure logic, no services
pytest -m integration             # live Neo4j + Postgres, scripted fake LLM (no key needed)
python -m eval.run_eval           # golden set with your real LLM; exits 1 if the gate fails
python -m eval.run_eval --ragas   # also Ragas faithfulness (pip install -e ".[eval]")
```

The gate fails on any restricted-content leak, a citation pass rate below 98%, or retrieval accuracy below 95%.
CI (`.github/workflows/ci.yml`) runs lint, both test suites and the web build. It also runs the evaluation once
`LLM_MODEL` and a provider key are added as repository secrets.

Tracing: set `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY`, and install `.[observability]`. Every agent run is
then traced in Langfuse.

## What this build simplifies

The original plan's architecture is kept, and three heavy dependencies are replaced with small, transparent code:

- **Graphiti is replaced by Cypher in `ingestion/context.py`.** The temporal context graph keeps the same model:
  episodes, bitemporal facts and invalidation.
- **neo4j-graphrag is replaced by retrievers in `agent/tools.py`.** They are plain Cypher.
- **Docling is not used.** Sources are Markdown with `<!-- page: N -->` markers. To use PDFs or DOCX, convert them
  to that format first (Docling can export Markdown) and drop them into `data/documents/`.

One more simplification: Neo4j Community has no role-based access control. Permissions are therefore enforced in
the API and query layer. On Enterprise or Aura, add database-level privileges as a second line of defence.

## Data and brand notes

- **All data is synthetic**, including the LEIs, sanctions entries, people and documents. The formats mirror
  GLEIF (CC0), ICIJ-style officer and address data, and OFAC lists.
- **To use real data:**
  - GLEIF and Wikidata (CC0) are safe for client demos.
  - ICIJ data (ODbL) requires attribution and share-alike.
  - OpenSanctions (CC BY-NC) needs a commercial licence.
- **The UI follows a professional-services design language** (orange accent, near-black text, serif headlines,
  sharp corners). It uses a neutral "TPRM Copilot" wordmark and open fonts (Source Serif 4, Inter). It contains no
  PwC logo, marks, fonts or imagery. Use those only on an approved internal project.
