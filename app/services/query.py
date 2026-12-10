import logging
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from app.container import Container
from app.domain.chunking.tokenizer import estimate_tokens
from app.domain.citations.auditor import audit_answer
from app.domain.citations.prompt_builder import PromptSource, build_prompt
from app.domain.retrieval.diversity import drop_near_duplicates
from app.domain.telemetry.cost import embed_cost_usd, llm_cost_usd, rerank_cost_usd, round_usd
from app.domain.types import TenantContext
from app.infra.errors import QuotaExceeded, UpstreamError
from app.infra.jina import EmbedResult
from app.infra.llm import LlmResult
from app.infra.obs import log_event, request_id_var, tenant_hash
from app.infra.qdrant_store import Retrieved

log = logging.getLogger("minirag.query")

NO_ANSWER_TEXT = "I could not find sufficient evidence in your uploaded documents to answer this question."
NO_DOCUMENTS_TEXT = "No document is attached or indexed yet. Upload or paste a document, then ask again."


@dataclass(frozen=True)
class Thresholds:
    min_score: float
    keep_score: float
    warn_score: float


def _ms(t0: float) -> int:
    return round((time.perf_counter() - t0) * 1000)


def _source_view(c: Retrieved, index: int, score: float | None, cited: bool) -> dict[str, Any]:
    p = c.payload
    return {
        "citation_index": index,
        "cited": cited,
        "chunk_id": c.id,
        "doc_id": p["doc_id"],
        "title": p["title"],
        "source": p["source"],
        "section": p["section"],
        "position": p["position"],
        "content_type": p["content_type"],
        "language": p.get("language"),
        "token_count": p["token_count"],
        "overlap_percent": p["overlap_percent"],
        "rrf_rank": c.rrf_rank,
        "cosine_score": None if c.cosine is None else round(c.cosine, 3),
        "rerank_score": None if score is None else round(score, 3),
        "snippet": p["display_text"][:280],
    }


@dataclass(frozen=True)
class Retrieval:
    """Everything produced before the confidence gate: embed, hybrid search, diversity guard, rerank."""

    emb: EmbedResult
    fused: list[Retrieved]
    ranked: list[tuple[Retrieved, float | None]]
    embed_ms: int
    retrieve_ms: int
    rerank_ms: int
    rerank_tokens: int
    reranked: bool = True


class QueryService:
    def __init__(self, c: Container, th: Thresholds, llm_call_limit: int | None = None):
        """`llm_call_limit` caps LLM answers per session; None (the eval harness, unit tests) means no cap."""
        self._c, self._th, self._llm_limit = c, th, llm_call_limit

    def retrieve(
        self,
        tenant: TenantContext,
        query: str,
        top_k: int = 5,
        doc_ids: list[str] | None = None,
        rerank: bool = True,
    ) -> Retrieval:
        """Retrieval and rerank only (no gate, no LLM). Also used by the eval's --calibrate mode.

        With `rerank=False` the Jina call is skipped: the top `top_k` fused candidates are kept in RRF
        order and carry their dense cosine similarity instead of a rerank score. Cosine is uncalibrated,
        so the confidence gate does not apply."""
        t = time.perf_counter()
        emb = self._c.jina.embed([query], "retrieval.query")
        embed_ms = _ms(t)

        t = time.perf_counter()
        fused = self._c.qdrant.hybrid_search(tenant, emb.vectors[0], query, doc_ids, 20, with_cosine=True)
        candidates = drop_near_duplicates(
            fused, lambda r: r.payload["doc_id"], lambda r: r.payload["display_text"]
        )
        retrieve_ms = _ms(t)

        if not candidates:  # nothing indexed for this session: skip the reranker
            return Retrieval(emb, fused, [], embed_ms, retrieve_ms, 0, 0, reranked=rerank)

        if not rerank:
            ranked_off: list[tuple[Retrieved, float | None]] = [(c, None) for c in candidates[:top_k]]
            return Retrieval(emb, fused, ranked_off, embed_ms, retrieve_ms, 0, 0, reranked=False)

        t = time.perf_counter()
        rerank_docs = [r.payload["contextual_text"] for r in candidates]
        rr = self._c.jina.rerank(query, rerank_docs, top_k)
        rerank_ms = _ms(t)
        rerank_tokens = rr.tokens or sum(estimate_tokens(t) for t in rerank_docs)
        ranked: list[tuple[Retrieved, float | None]] = [(candidates[h.index], h.score) for h in rr.hits]
        return Retrieval(emb, fused, ranked, embed_ms, retrieve_ms, rerank_ms, rerank_tokens)

    def query(
        self,
        tenant: TenantContext,
        query: str,
        top_k: int = 5,
        doc_ids: list[str] | None = None,
        rerank: bool = True,
    ) -> dict[str, Any]:
        return next(p for n, p in self.events(tenant, query, top_k, doc_ids, rerank=rerank) if n == "done")

    def events(
        self,
        tenant: TenantContext,
        query: str,
        top_k: int = 5,
        doc_ids: list[str] | None = None,
        stream: bool = False,
        rerank: bool = True,
    ) -> Iterator[tuple[str, dict[str, Any]]]:
        """Yield `sources`, optional `token` deltas, then `done` (the full audited response)."""
        t0 = time.perf_counter()
        request_id = request_id_var.get() or str(uuid.uuid4())  # one id in the header, body and logs

        r = self.retrieve(tenant, query, top_k, doc_ids, rerank)
        emb, fused, ranked = r.emb, r.fused, r.ranked
        embed_ms, retrieve_ms, rerank_ms, rerank_tokens = (
            r.embed_ms,
            r.retrieve_ms,
            r.rerank_ms,
            r.rerank_tokens,
        )
        top = (ranked[0][1] or 0.0) if ranked and r.reranked else 0.0

        embed_cost = round_usd(embed_cost_usd(emb.tokens))
        rerank_cost = round_usd(rerank_cost_usd(rerank_tokens))

        def timing(llm_ms: int, audit_ms: int) -> dict[str, int]:
            return {
                "embed_ms": embed_ms,
                "retrieve_ms": retrieve_ms,
                "rerank_ms": rerank_ms,
                "llm_ms": llm_ms,
                "audit_ms": audit_ms,
                "total_ms": _ms(t0),
            }

        def telemetry(
            model: str | None,
            band: str,
            tm: dict[str, int],
            prompt_toks: int,
            completion_toks: int,
            llm_cost: float,
            fallback: bool = False,
            repaired: int = 0,
        ) -> dict[str, Any]:
            return {
                "model_used": model,
                "fallback_triggered": fallback,
                "top_confidence_pct": max(0, round(top * 100)) if r.reranked else None,
                "reranker_enabled": r.reranked,
                "top_cosine": round(ranked[0][0].cosine, 3)
                if ranked and ranked[0][0].cosine is not None
                else None,
                "confidence_band": band,
                "retrieved_count": len(fused),
                "reranked_count": len(ranked),
                "citations_repaired": repaired,
                "timing_ms": tm,
                "tokens": {
                    "embed_tokens": emb.tokens,
                    "rerank_tokens": rerank_tokens,
                    "llm_prompt_tokens": prompt_toks,
                    "llm_completion_tokens": completion_toks,
                },
                "estimated_cost_usd": {
                    "embedding": embed_cost,
                    "rerank": rerank_cost,
                    "llm": llm_cost,
                    "total": round_usd(embed_cost + rerank_cost + llm_cost),
                },
            }

        def log_fields(tel: dict[str, Any], grounded: bool) -> dict[str, Any]:
            return {
                "tenant_hash": tenant_hash(tenant.tenant_id),
                "grounded": grounded,
                "model_used": tel["model_used"],
                "fallback_triggered": tel["fallback_triggered"],
                "reranker_enabled": r.reranked,
                "retrieved_count": tel["retrieved_count"],
                "reranked_count": tel["reranked_count"],
                "top_rerank_score": round(top, 3) if r.reranked else None,
                "top_cosine": tel["top_cosine"],
                "citations_repaired": tel["citations_repaired"],
                "timing_ms": {k.removesuffix("_ms"): v for k, v in tel["timing_ms"].items()},
                "tokens": tel["tokens"],
                "est_cost_usd": tel["estimated_cost_usd"]["total"],
            }

        yield "sources", {"sources": [_source_view(c, i, s, False) for i, (c, s) in enumerate(ranked, 1)]}

        # Layer 1: pre-LLM confidence gate. Never call the model on weak evidence.
        # With the reranker off there is no score to gate on; the citation auditor still enforces grounding.
        if not ranked or (r.reranked and top < self._th.min_score):
            tel = telemetry(None, "none", timing(0, 0), 0, 0, 0.0)
            log_event(
                log,
                logging.INFO,
                "query.short_circuited",
                **{**log_fields(tel, False), "threshold": self._th.min_score},
            )
            no_docs = not fused  # nothing indexed (or all expired), not merely weak evidence
            yield (
                "done",
                {
                    "request_id": request_id,
                    "grounded": False,
                    "no_answer_reason": "no_documents" if no_docs else "low_retrieval_confidence",
                    "answer": NO_DOCUMENTS_TEXT if no_docs else NO_ANSWER_TEXT,
                    "cited_indices": [],
                    "sources": [_source_view(c, i, s, False) for i, (c, s) in enumerate(ranked, 1)],
                    "telemetry": tel,
                },
            )
            return

        # Layer 1b: per-session LLM budget. Checked only now, so refused out-of-document questions stay free.
        used_before = 0
        if self._llm_limit is not None:
            used_before = self._c.qdrant.llm_calls_used(tenant)
            if used_before >= self._llm_limit:
                raise QuotaExceeded(
                    used_before, self._llm_limit, max(0, tenant.expires_at - int(time.time()))
                )

        kept = [(c, s) for c, s in ranked if s is None or s >= self._th.keep_score]
        system, user = build_prompt(
            query,
            [
                PromptSource(
                    c.payload["title"],
                    c.payload["section"],
                    c.payload["content_type"],
                    c.payload["display_text"],
                )
                for c, _ in kept
            ],
        )
        t = time.perf_counter()
        ttft_ms: int | None = None
        if stream:
            final: LlmResult | None = None
            for item in self._c.llm.stream(system, user):
                if isinstance(item, str):
                    if ttft_ms is None:
                        ttft_ms = _ms(t0)
                    yield "token", {"delta": item}
                else:
                    final = item
            if final is None:
                raise UpstreamError("llm", "stream ended without a result", 502)
            llm = final
        else:
            llm = self._c.llm.complete(system, user)
        llm_ms = _ms(t)
        usage: dict[str, int] | None = None
        if self._llm_limit is not None:
            try:
                used = self._c.qdrant.record_llm_call(tenant, used_before)
            except UpstreamError:  # the answer exists; failing to count it must not lose it
                used = used_before + 1
            usage = {"llm_calls_used": used, "llm_calls_limit": self._llm_limit}

        t = time.perf_counter()
        audit = audit_answer(llm.content, len(kept))
        audit_ms = _ms(t)

        llm_cost, _known = llm_cost_usd(llm.model, llm.prompt_tokens, llm.completion_tokens)
        band = (
            ("none" if not r.reranked else "low" if top < self._th.warn_score else "high")
            if audit.grounded
            else "none"
        )
        cited = set(audit.cited_indices)
        tm = timing(llm_ms, audit_ms)
        if ttft_ms is not None:
            tm["ttft_ms"] = ttft_ms
        tel = telemetry(
            llm.model,
            band,
            tm,
            llm.prompt_tokens,
            llm.completion_tokens,
            round_usd(llm_cost),
            llm.fallback_triggered,
            audit.citations_repaired,
        )
        log_event(
            log,
            logging.INFO,
            "query.completed",
            **log_fields(tel, audit.grounded),
            **(usage or {}),
        )
        yield (
            "done",
            {
                "request_id": request_id,
                "grounded": audit.grounded,
                "no_answer_reason": audit.no_answer_reason,
                "answer": audit.answer if audit.grounded else NO_ANSWER_TEXT,
                "cited_indices": audit.cited_indices,
                "sources": [_source_view(c, i, s, i in cited) for i, (c, s) in enumerate(ranked, 1)],
                "telemetry": tel,
                **({"usage": usage} if usage else {}),
            },
        )
