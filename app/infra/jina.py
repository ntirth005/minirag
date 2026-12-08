from dataclasses import dataclass
from typing import Any, Literal

import httpx

from app.domain.types import EMBED_DIM
from app.infra.errors import UpstreamError

_BASE = "https://api.jina.ai/v1"
_EMBED_BATCH = 64


@dataclass(frozen=True)
class EmbedResult:
    vectors: list[list[float]]
    tokens: int


@dataclass(frozen=True)
class RerankHit:
    index: int
    score: float


@dataclass(frozen=True)
class RerankResult:
    hits: list[RerankHit]
    tokens: int


class JinaClient:
    """Embeddings (512-d Matryoshka) and listwise reranking, with a hard timeout per call."""

    def __init__(self, api_key: str, embed_model: str, rerank_model: str, http: httpx.Client | None = None):
        self._embed_model, self._rerank_model = embed_model, rerank_model
        self._http = http or httpx.Client(base_url=_BASE, headers={"Authorization": f"Bearer {api_key}"})

    def _post(self, path: str, body: dict[str, Any], timeout: float) -> dict[str, Any]:
        try:
            res = self._http.post(path, json=body, timeout=timeout)
        except httpx.HTTPError as e:
            raise UpstreamError("jina", str(e) or type(e).__name__) from e
        if res.status_code >= 400:
            raise UpstreamError("jina", f"HTTP {res.status_code} {res.text[:200]}", res.status_code)
        data: dict[str, Any] = res.json()
        return data

    def embed(self, texts: list[str], task: Literal["retrieval.passage", "retrieval.query"]) -> EmbedResult:
        vectors: list[list[float]] = []
        tokens = 0
        for i in range(0, len(texts), _EMBED_BATCH):
            data = self._post(
                "/embeddings",
                {
                    "model": self._embed_model,
                    "task": task,
                    "dimensions": EMBED_DIM,
                    "normalized": True,
                    "input": texts[i : i + _EMBED_BATCH],
                },
                timeout=10 if task == "retrieval.query" else 20,
            )
            vectors += [d["embedding"] for d in sorted(data["data"], key=lambda d: d["index"])]
            tokens += int(data.get("usage", {}).get("total_tokens", 0))
        if len(vectors) != len(texts):
            raise UpstreamError("jina", "embedding count mismatch")
        return EmbedResult(vectors, tokens)

    def rerank(self, query: str, documents: list[str], top_n: int) -> RerankResult:
        if not documents:
            return RerankResult([], 0)
        data = self._post(
            "/rerank",
            {
                "model": self._rerank_model,
                "query": query,
                "documents": documents,
                "top_n": top_n,
                "return_documents": False,
            },
            timeout=15,
        )
        hits = sorted(
            (RerankHit(r["index"], r["relevance_score"]) for r in data["results"]), key=lambda h: -h.score
        )
        return RerankResult(hits, int(data.get("usage", {}).get("total_tokens", 0)))
