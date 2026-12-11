"""LLM access: a provider-agnostic chat model plus text embeddings."""

import hashlib
import math
import re
from functools import lru_cache
from typing import Protocol

from langchain_core.language_models import BaseChatModel

from app.config import get_settings

_override: BaseChatModel | None = None


def set_chat_model(model: BaseChatModel | None) -> None:
    """Replace the configured model (used by tests with a fake model)."""
    global _override
    _override = model
    _configured_model.cache_clear()


@lru_cache
def _configured_model() -> BaseChatModel:
    settings = get_settings()
    if not settings.llm_model:
        raise RuntimeError(
            "LLM_MODEL is not set. Use a LangChain 'provider:model' string (for example "
            "'anthropic:<model-id>') and set the provider's API key in the environment."
        )
    from langchain.chat_models import init_chat_model

    return init_chat_model(settings.llm_model, temperature=0)


def get_chat_model() -> BaseChatModel:
    return _override or _configured_model()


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


# ---------------------------------------------------------------- embeddings

_TOKEN = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset(
    "a an and are as at be by for from has have in is it its of on or that the this to was were with".split()
)


class Embedder(Protocol):
    def embed_query(self, text: str) -> list[float]: ...
    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...


class HashingEmbedder:
    """Deterministic feature-hashing embedder: no API key, reproducible, fine for demo-scale search."""

    def __init__(self, dim: int):
        self.dim = dim

    def embed_query(self, text: str) -> list[float]:
        tokens = [t for t in _TOKEN.findall(text.lower()) if t not in _STOPWORDS]
        features = tokens + [f"{a}_{b}" for a, b in zip(tokens, tokens[1:], strict=False)]
        vec = [0.0] * self.dim
        for feature in features:
            digest = hashlib.md5(feature.encode()).digest()
            vec[int.from_bytes(digest[:4], "little") % self.dim] += 1.0 if digest[4] % 2 else -1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self.embed_query(t) for t in texts]


@lru_cache
def get_embedder() -> Embedder:
    settings = get_settings()
    if settings.embedding_model == "hashing":
        return HashingEmbedder(settings.embedding_dim)
    from langchain.embeddings import init_embeddings

    return init_embeddings(settings.embedding_model)
