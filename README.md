# TPRM Copilot: Third-Party Risk Copilot

**Supplier risk answers you can defend.** Built for pharma and other regulated industries; the demo company is
Acme Pharma India.

## Product brief

| | |
|---|---|
| **Who it is for** | Procurement analysts, third-party risk teams, internal audit |
| **Problem** | Before onboarding or renewing a supplier, teams must answer: *Is this supplier, or anyone who owns it, sanctioned, now or when we signed? Why did we approve it, and on what evidence? What changed since the last review?* The answers are scattered across ERP and spend databases, company registries, sanctions lists, contracts, policies, emails and tickets. Gathering them by hand takes days and is hard to audit. |
| **Goal** | Answer these questions in minutes, with every sentence cited, every fact dated ("as of"), every answer filtered to the user's clearance, and every decision recorded for audit. |
| **What it answers** | Ownership and sanctions, including as of a past date · contract clauses versus policy · who approved what, on which evidence, and similar past cases · changes since the last review, expiring contracts with open tickets, renewal memos |
| **Outcome** | A cited answer or memo, plus a DRAFT decision that a risk partner approves, kept as an audit trail |

### How it works

```
1. SOURCES   ERP + spend databases · company registries · sanctions lists · contracts · policy · emails · tickets
       │
       ▼
2. INGEST    structured loaders + entity resolution (with a human review queue)
             neo4j-graphrag: documents → clauses, embeddings, extracted entities
             Graphiti: emails and tickets → dated facts that expire when contradicted
       │
       ▼
3. GRAPH     Neo4j  ─  Knowledge graph: who owns whom, contracts, clauses, policies
                      Context graph:   dated facts, episodes, past decisions
       │
       ▼
4. ASK       LangGraph agent on Azure OpenAI:
             route → retrieve (permission-filtered tools) → answer → check citations
       │
       ▼
5. ACT       cited answer or memo → DRAFT decision → risk partner approves → audit trail
```

- **Use it in the web app:** Ask (answer with an evidence rail), Explore (supplier graph with an "as of" slider),
  Decisions (approve or reject), Admin (ingestion status, entity-resolution review queue).
- **Trust it:** permissions are enforced inside the queries, never by the LLM. Uncited sentences are regenerated or
  removed. High-stakes questions (ownership, sanctions, approvals) use fixed, auditable queries.
- **Stack:** Neo4j, PostgreSQL, FastAPI, LangGraph, neo4j-graphrag, Graphiti, Next.js, and Azure OpenAI.

## Under the hood

- A **knowledge graph** in Neo4j holds who is who and who owns whom.
- A **temporal context graph** in the same database records:
  - when each fact was true;
  - where it came from;
  - who may see it;
  - which past decisions set a precedent.

It is built on standard frameworks, with Azure OpenAI serving every model call:

| Concern | Framework |
|---|---|
| Document KG: chunking, embeddings, entity and relation extraction, entity resolution | [neo4j-graphrag](https://github.com/neo4j/neo4j-graphrag-python) `SimpleKGPipeline` |
| Hybrid and vector retrieval; Text2Cypher | neo4j-graphrag `HybridCypherRetriever`, `VectorCypherRetriever` and `Text2CypherRetriever` |
| Temporal memory for emails and tickets: episodes, bitemporal facts, invalidation | [Graphiti](https://github.com/getzep/graphiti) |
| Agent orchestration and streaming | LangGraph and LangChain (`AzureChatOpenAI`) |
| API and UI | FastAPI; Next.js with Neo4j NVL |

## Architecture (detail)

```
 Sources                     Ingestion (python -m app.ingestion)        Neo4j (one database)
 ─────────                   ───────────────────────────────────       ──────────────────────────────
 Postgres erp  (vendors,     structured.py  ─┐                          Knowledge graph
   contracts, reviews)                       ├─ resolution.py ────────▶  Supplier, Company, Person,
 Postgres spend (POs)        (GLEIF, registry│   LEI → name+country →    Address, Contract, Sanctioned…
 CSV: GLEIF L1/L2, officers,  sanctions)     │   fuzzy → review queue   Context graph
   sanctions, questionnaires                 │                           RiskFact (bitemporal, invalidation),
 Markdown: contracts,        documents.py  ──┤  neo4j-graphrag           RiskFact (questionnaires), Decision
   policy, legal memo                        │  SimpleKGPipeline:        Document ◀─ Chunk (+Clause/PolicyClause)
                                             │  clause splitter, embed,  Party/Signatory/Regulation ─RESOLVES_TO─▶
                                             │  LLM extraction, ER       Supplier
 JSON: emails, tickets,      context.py    ──┘  Graphiti add_episode     Episodic:Episode ─▶ Entity ─[RELATES_TO
   decisions                  (+ memory.py)     (per access-level group) valid_at/invalid_at]─▶ Entity

 Agent (LangGraph)                                                     API (FastAPI) → Web (Next.js + NVL)
 route ──▶ retrieve ──▶ answer ──▶ check_citations ──▶ propose_decision
 (LLM)    (Cypher/SQL   (LLM,       (regenerate once,  (memo → DRAFT Decision,
           templates,    cites       then drop          human approves)
           graphrag      [E#] only)  unsupported)
           retrievers,
           Graphiti
           search; all
           permission-
           filtered)
```

Every curated fact (edge or `RiskFact`) carries `fact_id`, `valid_from`, `valid_to`, `recorded_at`, `source`,
`extraction_method`, `confidence` and `access_level`. Graphiti facts carry `valid_at`, `invalid_at`, `expired_at` and
`created_at`, and live in a group per access level.

**What stays deterministic, and why:**
- Ownership, sanctions, as-of checks and decision traces (Q1, Q2, Q4, Q6, Q9) use fixed Cypher templates. These are
  high-stakes answers, so they must be exact and auditable.
- Questionnaire answers are the system of record for control status. They stay as curated `RiskFact`s.
- LLM-extracted entities use their own labels (`Party`, `Entity`, ...). They are linked to curated nodes with
  `RESOLVES_TO`, never merged into them.

## Repository layout

```
├── start.sh  start.bat      one-command start: preflight, ingestion, API, web
├── docker-compose.yml        neo4j, postgres (seeded from data/sql), api, web
├── .env.example              all settings; copy to .env
├── data/                     synthetic sources with planted facts (demo data + eval ground truth)
│   ├── sql/  csv/  documents/  events/
├── backend/
│   ├── app/
│   │   ├── main.py  config.py  db.py  security.py  schema.cypher  preflight.py
│   │   ├── llm.py            Azure OpenAI clients for LangChain, neo4j-graphrag and Graphiti
│   │   ├── memory.py         Graphiti: episodes, temporal fact search, access-level groups
│   │   ├── ingestion/        structured, documents (graphrag KG builder), context, resolution (ER)
│   │   ├── agent/            graph.py (LangGraph), tools.py, retrievers.py (graphrag), prompts.py
│   │   └── routes/           auth, ask, graph, decisions, admin
│   ├── tests/                unit + integration (live DBs); fakes.py = offline model clients
│   └── eval/                 golden_qa.jsonl + run_eval.py (metrics + CI gate)
└── web/                      Next.js app: app/ (pages), components/, lib/ (api client, design tokens)
```

## Quick start

**On your machine:** Python 3.15 and Node.js 22. Docker is **not** needed locally.

**Provided by your platform team** (any hosting, e.g. their Docker host, a VM or a managed service):

| Service | Requirement | Setup |
|---|---|---|
| Neo4j | 5.23 or newer (5.26 LTS recommended), with the **APOC core** plugin | nothing else; the app creates its own schema |
| PostgreSQL | 16 | run `data/sql/01_erp.sql` and `data/sql/02_spend.sql` once as a superuser (they create the `erp` and `spend` databases and the read-only `tprm_ro` user) |

`docker-compose.yml` sets up both services exactly like this (`docker compose up -d neo4j postgres`), so it can be
handed to whoever runs the containers.

Then put their addresses and your Azure OpenAI values into `.env`, and start everything with **one command**:

```bash
./start.sh                 # macOS / Linux   (Ctrl+C stops the API and web app)
start.bat                  # Windows         (API and web app open in their own windows)
# add --skip-ingest to skip the (idempotent) ingestion step
```

The script runs these steps:
1. On the first run, it creates `.env` from `.env.example` and stops so you can fill it in.
2. It installs the backend and frontend dependencies.
3. It runs `python -m app.preflight`. This checks Neo4j (version and APOC), both Postgres databases and the Azure
   OpenAI settings, and prints what to fix for each one that fails.
4. It runs the ingestion.
5. It starts the API on http://localhost:8000 and the web app on http://localhost:3000.

Or step by step:

```bash
cp .env.example .env              # then fill in Azure OpenAI, Neo4j and Postgres values (see below)

cd backend
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
python -m app.preflight            # checks that everything is reachable
python -m app.ingestion            # loads all sources; safe to re-run
uvicorn app.main:app --reload      # http://localhost:8000/docs

cd ../web
npm install && npm run dev         # http://localhost:3000
```

Where Docker is available, the whole stack also runs with `docker compose up --build`. Then run
`docker compose exec api python -m app.ingestion`.

### Azure OpenAI configuration (required)

| Variable | Value |
|---|---|
| `AZURE_OPENAI_ENDPOINT` | `https://<resource>.openai.azure.com/` |
| `AZURE_OPENAI_API_KEY` | the resource key |
| `AZURE_OPENAI_API_VERSION` | `2024-10-21` (GA; supports structured outputs) |
| `AZURE_OPENAI_CHAT_DEPLOYMENT` | a chat deployment that supports structured outputs, e.g. gpt-4o or gpt-4.1 |
| `AZURE_OPENAI_SMALL_DEPLOYMENT` | optional: a cheaper deployment for Graphiti's simple prompts and reranking |
| `AZURE_OPENAI_EMBEDDING_DEPLOYMENT` | an embeddings deployment, e.g. text-embedding-3-small |
| `EMBEDDING_DIM` | must match the embeddings deployment (1536 for -3-small, 3072 for -3-large) |

The API and the ingestion both refuse to start until these are set. All models are created in `app/llm.py`.

Ingestion records which models built the derived graph. If you change a deployment, the next `python -m app.ingestion`
rebuilds the document KG and re-sends the episodes to Graphiti. If you change `EMBEDDING_DIM`, drop the
`chunk_embedding` and `decision_embedding` indexes first, or start from an empty database.

Neo4j needs the APOC core plugin, which neo4j-graphrag's KG writer uses. It ships with Neo4j: in Docker set
`NEO4J_PLUGINS=["apoc"]` (as `docker-compose.yml` does); on a server, copy `labs/apoc-*-core.jar` into `plugins/`.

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
| `GET /graph/lineage?ref=` | Provenance of a chunk, fact, Graphiti fact, episode or decision, with an access check |
| `GET /graph/suppliers` | Supplier list |
| `GET /decisions`, `POST /decisions`, `POST /decisions/{id}/approve` and `/reject` | Decision traces and approval by a person |
| `POST /admin/ingest`, `GET` and `POST /admin/review-queue`, `GET /admin/status` | Operations |

## Guardrails

- **Permissions are enforced in the queries, never by the LLM.**
  - Every tool receives the user's allowed access levels.
  - Rows the user may not see come back with their text redacted and are only counted (`withheld`).
  - Graphiti episodes are written to one group per access level (`tprm_public` ... `tprm_restricted`), and every
    Graphiti search is limited to the groups the user is cleared for.
  - Entities extracted from documents inherit the most restrictive access level of the text they came from.
  - Lineage returns 403 for restricted items.
- **High-stakes questions use fixed Cypher templates:** ownership, sanctions and decision traces.
- **LLM-written Cypher and SQL is limited:**
  - Text2Cypher goes through neo4j-graphrag's `Text2CypherRetriever`. Our validator wraps its LLM, so it limits the
    query to structural labels and adds a row limit. graphrag then refuses non-read-only plans (`EXPLAIN`) and runs
    the query in a read transaction.
  - Text2SQL runs one validated `SELECT` in a read-only transaction, as the read-only database user.
  - Neither can reach document text, episode text or extracted facts.
- **Citations:**
  - Every sentence must cite valid `[E#]` evidence ids.
  - An answer that fails the check is regenerated once, then any unsupported sentences are dropped.
- **Email and ticket text is treated as data.** The answer prompt and Graphiti's extraction instructions say so
  explicitly, and the golden set includes a prompt-injection email (`INJ`).
- **Entity resolution never auto-merges across countries.** Matches scoring below 0.85 go to the review queue.

## Tests and evaluation

```bash
cd backend
pytest tests/test_unit.py         # pure logic, no services
pytest -m integration             # live Neo4j + Postgres; runs the real graphrag and Graphiti pipelines
                                  # with offline model fakes (tests/fakes.py), so no key is needed
python -m eval.run_eval           # golden set on Azure OpenAI; exits 1 if the gate fails
python -m eval.run_eval --ragas   # also Ragas faithfulness (pip install -e ".[eval]")
```

The gate fails on any restricted-content leak, a citation pass rate below 98%, or retrieval accuracy below 95%.
CI (`.github/workflows/ci.yml`) runs lint, both test suites and the web build. It also runs the evaluation once
the `AZURE_OPENAI_*` values are added as repository secrets.

Tracing: set `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY`, and install `.[observability]`. Every agent run is
then traced in Langfuse.

## What this build simplifies

- **Docling is not used.** Sources are Markdown with `<!-- page: N -->` markers, and a custom graphrag
  `TextSplitter` chunks them per clause. To use PDFs or DOCX, convert them to that format first (Docling can export
  Markdown) and drop them into `data/documents/`.
- **Neo4j Community has no role-based access control.** Permissions are therefore enforced in the API and query
  layer, and through Graphiti groups. On Enterprise or Aura, add database-level privileges as a second line of
  defence.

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
