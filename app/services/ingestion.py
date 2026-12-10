import logging
import re
import time
from dataclasses import dataclass
from typing import Any

from app.container import Container
from app.domain.chunking.chunker import chunk_document
from app.domain.chunking.normalize import normalize_text
from app.domain.telemetry.cost import embed_cost_usd, round_usd
from app.domain.types import DEFAULT_LIMITS, ChunkLimits, TenantContext
from app.infra.obs import log_event, tenant_hash
from app.infra.qdrant_store import UpsertPoint, doc_id_for, point_id

log = logging.getLogger("minirag.ingest")

MAX_ACTIVE_DOCS = 5
MAX_CHUNKS_PER_DOC = 150


class IngestError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class IngestInput:
    source: str
    text: str
    title: str | None = None


def title_from(text: str, fallback: str) -> str:
    m = re.search(r"^#\s+(.+?)\s*#*\s*$", text, re.MULTILINE)
    return (m.group(1) if m else fallback)[:160]


def _ms(t0: float) -> int:
    return round((time.perf_counter() - t0) * 1000)


class IngestionService:
    def __init__(self, c: Container, limits: ChunkLimits = DEFAULT_LIMITS):
        self._c, self._limits = c, limits

    def ingest(self, tenant: TenantContext, inp: IngestInput) -> dict[str, Any]:
        t0 = time.perf_counter()
        text = normalize_text(inp.text)
        title = (inp.title or "").strip() or title_from(text, inp.source)
        doc_id = doc_id_for(tenant.tenant_id, inp.source, text)
        extract_ms = _ms(t0)

        t = time.perf_counter()
        drafts = chunk_document(text, title, self._limits)
        chunk_ms = _ms(t)
        if not drafts:
            raise IngestError("ERR_VALIDATION_FAILED", "The document contains no indexable text.")
        if len(drafts) > MAX_CHUNKS_PER_DOC:
            raise IngestError(
                "ERR_PAYLOAD_TOO_LARGE",
                f"Document produces {len(drafts)} chunks; the limit is {MAX_CHUNKS_PER_DOC}.",
            )

        breakdown = {"prose": 0, "table": 0, "code": 0}
        for d in drafts:
            for block_type in d.block_types:  # blocks, so a merged chunk counts each part it holds
                breakdown[block_type] += 1
        stats = {
            "char_count": len(text),
            "chunk_count": len(drafts),
            "block_breakdown": breakdown,
            "total_tokens": sum(d.token_count for d in drafts),
        }
        base = {
            "doc_id": doc_id,
            "title": title,
            "source": inp.source,
            "expires_at": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(tenant.expires_at)),
        }

        existing_docs = {r.payload["doc_id"] for r in self._c.qdrant.list_chunks(tenant)}
        if doc_id in existing_docs:
            log_event(
                log,
                logging.INFO,
                "ingest.completed",
                tenant_hash=tenant_hash(tenant.tenant_id),
                doc_id=doc_id,
                source=inp.source,
                char_count=len(text),
                chunk_count=len(drafts),
                deduplicated=True,
                timing_ms={"total": _ms(t0)},
                est_cost_usd=0.0,
            )
            return {
                **base,
                "stats": {**stats, "deduplicated": True},
                "telemetry": {
                    "extract_ms": extract_ms,
                    "chunk_ms": chunk_ms,
                    "embed_ms": 0,
                    "upsert_ms": 0,
                    "total_ms": _ms(t0),
                    "estimated_cost_usd": 0.0,
                },
            }
        if len(existing_docs) >= MAX_ACTIVE_DOCS:
            raise IngestError(
                "ERR_VALIDATION_FAILED",
                f"Session limit reached: at most {MAX_ACTIVE_DOCS} documents. Delete one first.",
            )

        t = time.perf_counter()
        emb = self._c.jina.embed([d.contextual_text for d in drafts], "retrieval.passage")
        embed_ms = _ms(t)

        ids = [point_id(tenant.tenant_id, doc_id, d.position) for d in drafts]
        points = [
            UpsertPoint(
                id=ids[i],
                dense=emb.vectors[i],
                bm25_text=d.contextual_text,
                payload={
                    "tenant_id": tenant.tenant_id,
                    "expires_at": tenant.expires_at,
                    "doc_id": doc_id,
                    "source": inp.source,
                    "title": title,
                    "section": d.section,
                    "position": d.position,
                    "content_type": d.content_type,
                    "block_types": list(d.block_types),
                    "overlap_before": d.overlap_before,
                    "overlap_after": d.overlap_after,
                    "language": d.language,
                    "chunk_count": len(drafts),
                    "prev_chunk_id": ids[i - 1] if i > 0 else None,
                    "next_chunk_id": ids[i + 1] if i < len(drafts) - 1 else None,
                    "char_start": d.char_start,
                    "char_end": d.char_end,
                    "token_count": d.token_count,
                    "overlap_tokens": d.overlap_tokens,
                    "overlap_percent": d.overlap_percent,
                    "display_text": d.display_text,
                    "contextual_text": d.contextual_text,
                },
            )
            for i, d in enumerate(drafts)
        ]
        t = time.perf_counter()
        self._c.qdrant.upsert(tenant, points)
        upsert_ms = _ms(t)

        telemetry = {
            "extract_ms": extract_ms,
            "chunk_ms": chunk_ms,
            "embed_ms": embed_ms,
            "upsert_ms": upsert_ms,
            "total_ms": _ms(t0),
            "estimated_cost_usd": round_usd(embed_cost_usd(emb.tokens)),
        }
        log_event(
            log,
            logging.INFO,
            "ingest.completed",
            tenant_hash=tenant_hash(tenant.tenant_id),
            doc_id=doc_id,
            source=inp.source,
            char_count=len(text),
            chunk_count=len(drafts),
            block_breakdown=breakdown,
            deduplicated=False,
            timing_ms={k.removesuffix("_ms"): v for k, v in telemetry.items() if k.endswith("_ms")},
            est_cost_usd=telemetry["estimated_cost_usd"],
        )
        return {**base, "stats": {**stats, "deduplicated": False}, "telemetry": telemetry}
