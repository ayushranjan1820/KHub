"""Application settings, read once from environment variables / .env."""

from datetime import date
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(ROOT_DIR / ".env", ".env"), extra="ignore")

    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_user: str = "neo4j"
    neo4j_password: str = "tprm-dev-password"

    erp_database_url: str = "postgresql+psycopg://tprm_ro:tprm_ro@localhost:5432/erp"
    spend_database_url: str = "postgresql+psycopg://tprm_ro:tprm_ro@localhost:5432/spend"

    data_dir: Path = ROOT_DIR / "data"

    # Azure OpenAI serves every model: the LangGraph agent, neo4j-graphrag (KG extraction, retrieval,
    # Text2Cypher) and Graphiti (temporal memory). Deployment names are the names chosen in Azure AI Foundry.
    azure_openai_endpoint: str = ""
    azure_openai_api_key: str = ""
    azure_openai_api_version: str = "2024-10-21"
    azure_openai_chat_deployment: str = ""
    azure_openai_small_deployment: str = ""  # optional cheaper model for Graphiti's simple prompts
    azure_openai_embedding_deployment: str = ""
    embedding_dim: int = 1536

    jwt_secret: str = "change-me-in-any-shared-environment"
    jwt_ttl_minutes: int = 480

    demo_today: date | None = None
    cors_origins: list[str] = ["http://localhost:3000"]

    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""

    # Entity resolution: matches below this score go to the human review queue.
    er_auto_link_threshold: float = 0.85

    def missing_azure_settings(self) -> list[str]:
        required = {
            "AZURE_OPENAI_ENDPOINT": self.azure_openai_endpoint,
            "AZURE_OPENAI_API_KEY": self.azure_openai_api_key,
            "AZURE_OPENAI_CHAT_DEPLOYMENT": self.azure_openai_chat_deployment,
            "AZURE_OPENAI_EMBEDDING_DEPLOYMENT": self.azure_openai_embedding_deployment,
        }
        return [name for name, value in required.items() if not value]

    def today(self) -> date:
        return self.demo_today or date.today()


@lru_cache
def get_settings() -> Settings:
    return Settings()
