"""Model clients, all on Azure OpenAI, created in one place.

Three frameworks call the models, each through its own client interface:
- the LangGraph agent uses a LangChain chat model;
- neo4j-graphrag (KG extraction, embeddings, retrievers, Text2Cypher) uses its LLMBase and Embedder;
- Graphiti (temporal context memory) uses its LLMClient, EmbedderClient and CrossEncoderClient.

Tests swap any of them through `use(...)`, so no key is needed to run the test suite.
"""

from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from graphiti_core.cross_encoder.client import CrossEncoderClient
from graphiti_core.embedder.client import EmbedderClient
from graphiti_core.llm_client.client import LLMClient
from langchain_core.language_models import BaseChatModel
from neo4j_graphrag.embeddings.base import Embedder
from neo4j_graphrag.llm.base import LLMBase

from app.config import Settings, get_settings


@dataclass
class GraphitiClients:
    llm: LLMClient
    embedder: EmbedderClient
    reranker: CrossEncoderClient


_overrides: dict[str, Any] = {}


def use(**clients: Any) -> None:
    """Override clients by name: chat_model, graphrag_llm, embedder, graphiti. `None` restores the default."""
    for name, client in clients.items():
        if client is None:
            _overrides.pop(name, None)
        else:
            _overrides[name] = client


def _azure_settings() -> Settings:
    settings = get_settings()
    if missing := settings.missing_azure_settings():
        raise RuntimeError(f"Azure OpenAI is not configured: set {', '.join(missing)} (see .env.example).")
    return settings


ALL_CLIENTS = ("chat_model", "graphrag_llm", "embedder", "graphiti")


def check_configured(*clients: str) -> None:
    """Fail fast unless every named client (default: all) is either configured or overridden."""
    if not set(clients or ALL_CLIENTS) <= _overrides.keys():
        _azure_settings()


# ---------------------------------------------------------------- LangChain (agent)


@lru_cache
def _azure_chat_model() -> BaseChatModel:
    from langchain_openai import AzureChatOpenAI

    s = _azure_settings()
    return AzureChatOpenAI(
        azure_endpoint=s.azure_openai_endpoint,
        api_key=s.azure_openai_api_key,
        api_version=s.azure_openai_api_version,
        azure_deployment=s.azure_openai_chat_deployment,
        temperature=0,
    )


def get_chat_model() -> BaseChatModel:
    return _overrides.get("chat_model") or _azure_chat_model()


# ---------------------------------------------------------------- neo4j-graphrag


@lru_cache
def _azure_graphrag_llm() -> LLMBase:
    from neo4j_graphrag.llm import AzureOpenAILLM

    s = _azure_settings()
    model = AzureOpenAILLM(
        model_name=s.azure_openai_chat_deployment,
        model_params={"temperature": 0},
        azure_endpoint=s.azure_openai_endpoint,
        api_key=s.azure_openai_api_key,
        api_version=s.azure_openai_api_version,
    )
    # Azure deployments with structured outputs (API 2024-08-01+) get schema-enforced KG extraction.
    model.supports_structured_output = True
    return model


def get_graphrag_llm() -> LLMBase:
    """Used by the KG builder pipeline (entity/relation extraction) and the Text2Cypher retriever."""
    return _overrides.get("graphrag_llm") or _azure_graphrag_llm()


@lru_cache
def _azure_embedder() -> Embedder:
    from neo4j_graphrag.embeddings import AzureOpenAIEmbeddings

    s = _azure_settings()
    return AzureOpenAIEmbeddings(
        model=s.azure_openai_embedding_deployment,
        azure_endpoint=s.azure_openai_endpoint,
        api_key=s.azure_openai_api_key,
        api_version=s.azure_openai_api_version,
    )


def get_embedder() -> Embedder:
    """Embeds chunks, decisions and queries; the vector indexes are built with EMBEDDING_DIM dimensions."""
    return _overrides.get("embedder") or _azure_embedder()


# ---------------------------------------------------------------- Graphiti


@lru_cache
def _azure_graphiti_clients() -> GraphitiClients:
    from graphiti_core.cross_encoder.openai_reranker_client import OpenAIRerankerClient
    from graphiti_core.embedder.azure_openai import AzureOpenAIEmbedderClient
    from graphiti_core.llm_client.azure_openai_client import AzureOpenAILLMClient
    from graphiti_core.llm_client.config import LLMConfig
    from openai import AsyncAzureOpenAI

    s = _azure_settings()
    client = AsyncAzureOpenAI(
        azure_endpoint=s.azure_openai_endpoint, api_key=s.azure_openai_api_key, api_version=s.azure_openai_api_version
    )
    config = LLMConfig(
        model=s.azure_openai_chat_deployment,
        small_model=s.azure_openai_small_deployment or s.azure_openai_chat_deployment,
        temperature=0,
    )
    return GraphitiClients(
        llm=AzureOpenAILLMClient(azure_client=client, config=config),
        embedder=AzureOpenAIEmbedderClient(azure_client=client, model=s.azure_openai_embedding_deployment),
        reranker=OpenAIRerankerClient(config=LLMConfig(model=config.small_model), client=client),
    )


def get_graphiti_clients() -> GraphitiClients:
    return _overrides.get("graphiti") or _azure_graphiti_clients()


def _name(client: Any) -> str:
    model = getattr(client, "model_name", None) or getattr(client, "model", None) or getattr(client, "config", None)
    model = getattr(model, "model", model)
    return f"{type(client).__name__}:{model or ''}"


def extraction_fingerprint() -> str:
    """Identifies the models that built the derived graph; ingestion rebuilds documents/episodes when it changes."""
    graphiti = get_graphiti_clients()
    return "|".join(_name(c) for c in (get_graphrag_llm(), get_embedder(), graphiti.llm, graphiti.embedder))


# ---------------------------------------------------------------- tracing


def callbacks() -> list:
    """Langfuse tracing callbacks, when configured and installed."""
    settings = get_settings()
    if not (settings.langfuse_public_key and settings.langfuse_secret_key):
        return []
    try:
        from langfuse.langchain import CallbackHandler
    except ImportError:
        return []
    return [CallbackHandler()]
