"""FastAPI application entry point: `uvicorn app.main:app`."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from app import llm, memory
from app.config import get_settings
from app.db import close, get_driver, get_engine
from app.routes import admin, ask, auth, decisions, graph


@asynccontextmanager
async def lifespan(_: FastAPI):
    llm.check_configured()  # fail fast with a clear message when Azure OpenAI is not configured
    yield
    memory.reset()
    close()


app = FastAPI(title="Third-Party Risk Copilot", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)
for module in (auth, ask, graph, decisions, admin):
    app.include_router(module.router)


@app.get("/health", tags=["ops"])
def health() -> dict[str, str]:
    get_driver().verify_connectivity()
    for source in ("erp", "spend"):
        with get_engine(source).connect() as conn:
            conn.execute(text("SELECT 1"))
    return {"status": "ok"}
