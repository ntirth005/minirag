from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Server configuration, validated once at startup. Secrets never reach the browser."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    qdrant_url: str
    qdrant_api_key: str
    qdrant_collection: str = "minirag_chunks_v1"

    jina_api_key: str
    jina_embed_model: str = "jina-embeddings-v5-text-small"
    jina_rerank_model: str = "jina-reranker-v3.5"

    llm_base_url: str = "https://api.groq.com/openai/v1"
    llm_api_key: str
    llm_model_chain: str = "openai/gpt-oss-20b,openai/gpt-oss-120b,qwen/qwen3.8-27b"
    llm_reasoning_effort: str = "low"

    session_secret: str = Field(min_length=32)
    cron_secret: str = Field(min_length=16)
    session_ttl_seconds: int = 3600

    rerank_min_score: float = 0.25
    rerank_keep_score: float = 0.20
    rerank_warn_score: float = 0.50

    @property
    def model_chain(self) -> list[str]:
        return [m.strip() for m in self.llm_model_chain.split(",") if m.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
