from dataclasses import dataclass
from functools import lru_cache

from app.config import get_settings
from app.infra.jina import JinaClient
from app.infra.llm import FallbackLlm, LlmClient
from app.infra.qdrant_store import QdrantStore


@dataclass(frozen=True)
class Container:
    qdrant: QdrantStore
    jina: JinaClient
    llm: LlmClient | FallbackLlm


@lru_cache
def get_container() -> Container:
    """Composition root: real provider clients, built once per process."""
    s = get_settings()
    free = LlmClient(s.llm_base_url, s.llm_api_key, s.model_chain, s.llm_reasoning_effort)
    llm: LlmClient | FallbackLlm = free
    if s.deepseek_api_key:  # DeepSeek answers first; the free chain only runs if DeepSeek fails
        llm = FallbackLlm(LlmClient(s.deepseek_base_url, s.deepseek_api_key, [s.deepseek_model]), free)
    return Container(
        qdrant=QdrantStore(s.qdrant_url, s.qdrant_api_key, s.qdrant_collection),
        jina=JinaClient(s.jina_api_key, s.jina_embed_model, s.jina_rerank_model),
        llm=llm,
    )
