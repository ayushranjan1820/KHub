@echo off
rem Start the whole TPRM Copilot: Neo4j + Postgres (Docker), ingestion, FastAPI backend and Next.js frontend.
rem Usage: start.bat [--skip-ingest]
rem The backend and frontend open in their own windows; close them to stop. `docker compose stop` stops the databases.
setlocal EnableDelayedExpansion
cd /d "%~dp0"
set "ROOT=%cd%"
set "SKIP_INGEST=0"
if /i "%~1"=="--skip-ingest" set "SKIP_INGEST=1"

if not exist ".env" (
  copy ".env.example" ".env" >nul
  echo Created .env from .env.example. Fill in the AZURE_OPENAI_* values, then run this script again.
  exit /b 1
)

for %%T in (docker node npm) do (
  where %%T >nul 2>nul || (echo Missing required tool: %%T & exit /b 1)
)
set "PYTHON=py -3.15"
%PYTHON% --version >nul 2>nul || set "PYTHON=python"

echo ==^> Starting Neo4j and Postgres
docker compose up -d neo4j postgres || exit /b 1
for %%S in (neo4j postgres) do call :wait_healthy %%S

echo ==^> Backend dependencies
cd /d "%ROOT%\backend"
if not exist ".venv" %PYTHON% -m venv .venv || exit /b 1
where uv >nul 2>nul && (
  uv pip install -q --python ".venv\Scripts\python.exe" -e ".[dev]" || exit /b 1
) || (
  ".venv\Scripts\python.exe" -m ensurepip -q >nul 2>nul
  ".venv\Scripts\python.exe" -m pip install -q -e ".[dev]" || exit /b 1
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

:wait_healthy
set "CID="
for /f "delims=" %%I in ('docker compose ps -q %1') do set "CID=%%I"
<nul set /p "=    waiting for %1"
:wait_loop
set "STATUS="
for /f "delims=" %%H in ('docker inspect -f "{{.State.Health.Status}}" !CID!') do set "STATUS=%%H"
if /i "!STATUS!"=="healthy" (echo  ready & exit /b 0)
<nul set /p "=."
timeout /t 2 /nobreak >nul
goto wait_loop
