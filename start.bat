@echo off
rem Start the TPRM Copilot: preflight checks, ingestion, FastAPI backend and Next.js frontend.
rem Neo4j and Postgres are not started here: point NEO4J_* / *_DATABASE_URL in .env at the servers you were given.
rem Usage: start.bat [--skip-ingest]
rem The backend and frontend open in their own windows; close them to stop.
setlocal
cd /d "%~dp0"
set "ROOT=%cd%"
set "SKIP_INGEST=0"
if /i "%~1"=="--skip-ingest" set "SKIP_INGEST=1"

if not exist ".env" (
  copy ".env.example" ".env" >nul
  echo Created .env from .env.example. Fill in the Azure OpenAI, Neo4j and Postgres values, then run this again.
  exit /b 1
)

for %%T in (node npm) do (
  where %%T >nul 2>nul || (echo Missing required tool: %%T ^(Node.js 22 or newer^) & exit /b 1)
)
set "PYTHON=py -3.15"
%PYTHON% --version >nul 2>nul || set "PYTHON=python"
%PYTHON% --version >nul 2>nul || (echo Missing required tool: Python 3.15 & exit /b 1)

echo ==^> Backend dependencies
cd /d "%ROOT%\backend"
if not exist ".venv" %PYTHON% -m venv .venv || exit /b 1
where uv >nul 2>nul && (
  uv pip install -q --python ".venv\Scripts\python.exe" -e ".[dev]" || exit /b 1
) || (
  ".venv\Scripts\python.exe" -m ensurepip -q >nul 2>nul
  ".venv\Scripts\python.exe" -m pip install -q -e ".[dev]" || exit /b 1
)

echo ==^> Checking Neo4j, Postgres and Azure OpenAI settings
".venv\Scripts\python.exe" -m app.preflight || (
  echo Fix the items above in .env ^(or ask your platform team^), then retry.
  exit /b 1
)

if "%SKIP_INGEST%"=="0" (
  echo ==^> Ingesting sources ^(idempotent; unchanged data is skipped^)
  ".venv\Scripts\python.exe" -m app.ingestion || exit /b 1
)

echo ==^> Frontend dependencies
cd /d "%ROOT%\web"
if not exist "node_modules" call npm install || exit /b 1

echo ==^> Starting backend on http://localhost:8000 (docs at /docs)
start "TPRM Copilot - backend" /d "%ROOT%\backend" cmd /k ".venv\Scripts\uvicorn.exe app.main:app --host 0.0.0.0 --port 8000"

echo ==^> Starting frontend on http://localhost:3000
start "TPRM Copilot - frontend" /d "%ROOT%\web" cmd /k "npm run dev"

echo ==^> TPRM Copilot is starting: open http://localhost:3000
exit /b 0
