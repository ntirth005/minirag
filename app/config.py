from functools import lru_cache

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.domain.types import ChunkLimits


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

    # Optional primary LLM: when the key is set, DeepSeek answers first and the free chain is the fallback.
    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-flash"
    # LLM answers one session may use. A question the confidence gate refuses never reaches the model
    # and is not counted.
    llm_calls_per_session: int = Field(default=15, ge=1, le=200)

    session_secret: str = Field(min_length=32)
    cron_secret: str = Field(min_length=16)
    session_ttl_seconds: int = 3600

    # Chunk size bounds in estimated tokens. The cap includes the overlap borrowed from the neighbours.
    chunk_target_tokens: int = Field(default=900, ge=200, le=3000)
    chunk_hard_cap_tokens: int = Field(default=1200, ge=300, le=4000)
    chunk_min_tokens: int = Field(default=600, ge=0, le=2000)  # smaller chunks merge with a neighbour

    rerank_min_score: float = 0.25
    rerank_keep_score: float = 0.20
    rerank_warn_score: float = 0.50

    @model_validator(mode="after")
    def _cap_above_target(self) -> "Settings":
        if self.chunk_hard_cap_tokens < self.chunk_target_tokens + 100:
            raise ValueError("CHUNK_HARD_CAP_TOKENS must be at least CHUNK_TARGET_TOKENS + 100")
        if self.chunk_min_tokens > self.chunk_target_tokens:
            raise ValueError("CHUNK_MIN_TOKENS must not exceed CHUNK_TARGET_TOKENS")
        return self

    @property
    def chunk_limits(self) -> ChunkLimits:
        return ChunkLimits(self.chunk_target_tokens, self.chunk_hard_cap_tokens, self.chunk_min_tokens)

    @property
    def model_chain(self) -> list[str]:
        return [m.strip() for m in self.llm_model_chain.split(",") if m.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
