#!/usr/bin/env bash
# Start the TPRM Copilot: preflight checks, ingestion, FastAPI backend and Next.js frontend.
# Neo4j and Postgres are not started here: point NEO4J_* / *_DATABASE_URL in .env at the servers you were given.
# Usage: ./start.sh [--skip-ingest]      Ctrl+C stops the backend and frontend.
set -euo pipefail
cd "$(dirname "$0")"
ROOT="$(pwd)"
SKIP_INGEST=false
[[ "${1:-}" == "--skip-ingest" ]] && SKIP_INGEST=true

if [[ ! -f .env ]]; then
  cp .env.example .env
  echo "Created .env from .env.example. Fill in the Azure OpenAI, Neo4j and Postgres values, then run this again."
  exit 1
fi

for tool in node npm; do
  command -v "$tool" >/dev/null || { echo "Missing required tool: $tool (Node.js 22 or newer)"; exit 1; }
done
PYTHON="${PYTHON:-$(command -v python3.15 || command -v python3 || true)}"
[[ -n "$PYTHON" ]] || { echo "Missing required tool: Python 3.15"; exit 1; }

echo "==> Backend dependencies"
cd "$ROOT/backend"
[[ -d .venv ]] || "$PYTHON" -m venv .venv
if command -v uv >/dev/null; then
  uv pip install -q --python .venv/bin/python -e ".[dev]"
else
  .venv/bin/python -m pip --version >/dev/null 2>&1 || .venv/bin/python -m ensurepip -q
  .venv/bin/python -m pip install -q -e ".[dev]"
fi

echo "==> Checking Neo4j, Postgres and Azure OpenAI settings"
.venv/bin/python -m app.preflight || { echo "Fix the items above in .env (or ask your platform team), then retry."; exit 1; }

if [[ "$SKIP_INGEST" == false ]]; then
  echo "==> Ingesting sources (idempotent; unchanged data is skipped)"
  .venv/bin/python -m app.ingestion
fi

echo "==> Frontend dependencies"
cd "$ROOT/web"
[[ -d node_modules ]] || npm install

# Job control gives each server its own process group, so stopping it also stops its children (e.g. next dev).
set -m
PIDS=()
cleanup() {
  trap - EXIT INT TERM
  echo; echo "==> Stopping backend and frontend"
  for pid in "${PIDS[@]}"; do kill -- "-$pid" 2>/dev/null || true; done
  wait 2>/dev/null || true
}
trap cleanup EXIT INT TERM

echo "==> Starting backend on http://localhost:8000 (docs at /docs)"
(cd "$ROOT/backend" && exec .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000) &
PIDS+=($!)

echo "==> Starting frontend on http://localhost:3000"
(cd "$ROOT/web" && exec npm run dev) &
PIDS+=($!)

echo "==> TPRM Copilot is starting: open http://localhost:3000  (Ctrl+C to stop)"
wait -n "${PIDS[@]}"
