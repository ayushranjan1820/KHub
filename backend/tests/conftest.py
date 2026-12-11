"""Shared fixtures. Offline fakes replace every Azure OpenAI client, so tests need no API key."""

import pytest

from app import llm, memory
from app.config import get_settings
from tests.fakes import FakeChatModel, FakeGraphragLLM, HashingEmbedder, graphiti_clients


@pytest.fixture(scope="session")
def fake_models():
    """Framework clients used by ingestion and retrieval: graphrag LLM + embedder, Graphiti clients."""
    dim = get_settings().embedding_dim
    llm.use(graphrag_llm=FakeGraphragLLM(), embedder=HashingEmbedder(dim), graphiti=graphiti_clients(dim))
    memory.reset()
    yield
    memory.reset()
    llm.use(graphrag_llm=None, embedder=None, graphiti=None)


@pytest.fixture
def fake_llm(fake_models):
    """The agent's chat model; tests can script it (e.g. `uncited_first_answer`)."""
    model = FakeChatModel()
    llm.use(chat_model=model)
    yield model
    llm.use(chat_model=None)
