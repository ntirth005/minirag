from dataclasses import dataclass, field
from typing import Any

from app.container import Container
from app.domain.types import TenantContext
from app.infra.jina import EmbedResult, RerankHit, RerankResult
from app.infra.llm import LlmResult
from app.infra.qdrant_store import Retrieved, UpsertPoint


@dataclass
class FakeJina:
    score: float

    def embed(self, texts: list[str], task: str) -> EmbedResult:
        return EmbedResult([[0.0] for _ in texts], len(texts))

    def rerank(self, query: str, docs: list[str], top_n: int) -> RerankResult:
        self.last_docs = docs
        return RerankResult([RerankHit(i, self.score - i * 0.01) for i in range(min(top_n, len(docs)))], 100)


@dataclass
class FakeQdrant:
    stored: list[UpsertPoint] = field(default_factory=list)
    purged_at: int = 0
    llm_used: int = 0

    def list_chunks(
        self, tenant: TenantContext, doc_id: str | None = None, with_text: bool = False
    ) -> list[Retrieved]:
        return [Retrieved(p.id, 0, p.payload) for p in self.stored if doc_id in (None, p.payload["doc_id"])]

    def delete_document(self, tenant: TenantContext, doc_id: str) -> None:
        self.stored = [p for p in self.stored if p.payload["doc_id"] != doc_id]

    def delete_tenant(self, tenant: TenantContext) -> None:
        self.stored = []

    def purge_expired(self, now: int) -> None:
        self.purged_at = now

    def llm_calls_used(self, tenant: TenantContext) -> int:
        return self.llm_used

    def record_llm_call(self, tenant: TenantContext, used_before: int) -> int:
        self.llm_used = used_before + 1
        return self.llm_used

    def upsert(self, tenant: TenantContext, points: list[UpsertPoint]) -> None:
        self.stored += points

    def hybrid_search(
        self,
        tenant: TenantContext,
        dense: Any,
        text: str,
        doc_ids: Any,
        limit: int = 20,
        with_cosine: bool = False,
    ) -> list[Retrieved]:
        return [Retrieved(p.id, i + 1, p.payload, 0.8 - i * 0.05) for i, p in enumerate(self.stored)]

    def health(self) -> bool:
        return True


@dataclass
class FakeLlm:
    content: str = "Answer [1][9]."
    calls: int = 0

    def complete(self, system: str, user: str) -> LlmResult:
        self.calls += 1
        return LlmResult(self.content, "openai/gpt-oss-20b", False, 100, 10)

    def stream(self, system: str, user: str):  # type: ignore[no-untyped-def]
        self.calls += 1
        for word in self.content.split(" "):
            yield word + " "
        yield LlmResult(self.content, "openai/gpt-oss-20b", False, 100, 10)


def make_container(score: float, llm_content: str = "Answer [1][9].") -> tuple[Container, FakeLlm]:
    llm = FakeLlm(llm_content)
    return Container(qdrant=FakeQdrant(), jina=FakeJina(score), llm=llm), llm  # type: ignore[arg-type]
