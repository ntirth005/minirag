import hashlib
import math
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from qdrant_client import QdrantClient, models

from app.domain.types import EMBED_DIM, TenantContext
from app.infra.errors import UpstreamError

_UPSERT_BATCH = 64
_BM25 = "qdrant/bm25"


def point_id(tenant_id: str, doc_id: str, position: int) -> str:
    """Deterministic UUIDv5 so re-ingesting the same chunk overwrites instead of duplicating."""
    return str(uuid.uuid5(uuid.NAMESPACE_DNS, f"{tenant_id}:{doc_id}:{position}"))


def doc_id_for(tenant_id: str, source: str, text: str) -> str:
    return hashlib.sha256(f"{tenant_id}:{source}:{text}".encode()).hexdigest()[:24]


@dataclass(frozen=True)
class UpsertPoint:
    id: str
    dense: list[float]
    bm25_text: str  # indexed server-side by qdrant/bm25
    payload: dict[str, Any]


@dataclass(frozen=True)
class Retrieved:
    id: str
    rrf_rank: int
    payload: dict[str, Any]
    cosine: float | None = None  # dense cosine vs the query; only filled when asked for


def _cosine(query: list[float], vector: Any) -> float | None:
    v = vector.get("dense") if isinstance(vector, dict) else vector
    if not v:
        return None
    dot = sum(a * b for a, b in zip(query, v, strict=False))
    norm = math.sqrt(sum(a * a for a in query)) * math.sqrt(sum(b * b for b in v))
    return dot / norm if norm else None


class QdrantStore:
    """Every read, scroll and delete requires a TenantContext; the tenant + TTL filter is applied
    unconditionally here so no caller can forget it."""

    def __init__(self, url: str, api_key: str, collection: str):
        self._c = QdrantClient(url=url, api_key=api_key, timeout=15, cloud_inference=True)
        self._name = collection
        self._ready = False

    def _call(self, fn: Any, *args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except Exception as e:
            raise UpstreamError("qdrant", str(e) or type(e).__name__) from e

    def ensure_collection(self) -> None:
        """Idempotent collection + payload-index bootstrap (once per process)."""
        if self._ready:
            return
        existing = self._call(self._c.get_collections).collections
        if not any(c.name == self._name for c in existing):
            self._call(
                self._c.create_collection,
                self._name,
                vectors_config={
                    "dense": models.VectorParams(size=EMBED_DIM, distance=models.Distance.COSINE)
                },
                sparse_vectors_config={"bm25": models.SparseVectorParams(modifier=models.Modifier.IDF)},
            )
            self._call(
                self._c.create_payload_index,
                self._name,
                "tenant_id",
                field_schema=models.KeywordIndexParams(type=models.KeywordIndexType.KEYWORD, is_tenant=True),
            )
            self._call(
                self._c.create_payload_index,
                self._name,
                "expires_at",
                field_schema=models.PayloadSchemaType.INTEGER,
            )
            self._call(
                self._c.create_payload_index,
                self._name,
                "doc_id",
                field_schema=models.PayloadSchemaType.KEYWORD,
            )
        self._ready = True

    def health(self) -> bool:
        try:
            self._c.get_collections()
            return True
        except Exception:
            return False

    @staticmethod
    def _scope(tenant: TenantContext, extra: Sequence[models.Condition] | None = None) -> models.Filter:
        return models.Filter(
            must=[
                models.FieldCondition(key="tenant_id", match=models.MatchValue(value=tenant.tenant_id)),
                models.FieldCondition(key="expires_at", range=models.Range(gt=int(time.time()))),
                *(extra or []),
            ]
        )

    def upsert(self, tenant: TenantContext, points: list[UpsertPoint]) -> None:
        self.ensure_collection()
        if any(p.payload["tenant_id"] != tenant.tenant_id for p in points):
            raise ValueError("tenant mismatch on upsert")
        for i in range(0, len(points), _UPSERT_BATCH):
            batch = points[i : i + _UPSERT_BATCH]
            self._call(
                self._c.upsert,
                self._name,
                points=[
                    models.PointStruct(
                        id=p.id,
                        vector={"dense": p.dense, "bm25": models.Document(text=p.bm25_text, model=_BM25)},
                        payload=p.payload,
                    )
                    for p in batch
                ],
                wait=True,
            )

    def hybrid_search(
        self,
        tenant: TenantContext,
        dense: list[float],
        query_text: str,
        doc_ids: list[str] | None,
        limit: int = 20,
        with_cosine: bool = False,
    ) -> list[Retrieved]:
        """One server-side call: dense + BM25 prefetch (30 each) fused with RRF.

        `with_cosine` also returns each hit's dense vector so its cosine similarity to the query can be
        reported (embeddings are normalised, so cosine is the dot product). Order stays RRF."""
        self.ensure_collection()
        extra = [models.FieldCondition(key="doc_id", match=models.MatchAny(any=doc_ids))] if doc_ids else []
        flt = self._scope(tenant, extra)
        res = self._call(
            self._c.query_points,
            self._name,
            prefetch=[
                models.Prefetch(query=dense, using="dense", filter=flt, limit=30),
                models.Prefetch(
                    query=models.Document(text=query_text, model=_BM25), using="bm25", filter=flt, limit=30
                ),
            ],
            query=models.FusionQuery(fusion=models.Fusion.RRF),
            limit=limit,
            with_payload=True,
            with_vectors=["dense"] if with_cosine else False,
        )
        return [
            Retrieved(
                str(p.id), i + 1, dict(p.payload or {}), _cosine(dense, p.vector) if with_cosine else None
            )
            for i, p in enumerate(res.points)
        ]

    def list_chunks(
        self, tenant: TenantContext, doc_id: str | None = None, with_text: bool = False
    ) -> list[Retrieved]:
        """All chunk payloads for the tenant (optionally one doc), ordered by doc then position."""
        self.ensure_collection()
        extra = [models.FieldCondition(key="doc_id", match=models.MatchValue(value=doc_id))] if doc_id else []
        flt = self._scope(tenant, extra)
        payload_sel: Any = (
            True
            if with_text
            else models.PayloadSelectorExclude(
                exclude=["display_text", "contextual_text", "overlap_before", "overlap_after"]
            )
        )
        out: list[Retrieved] = []
        offset: Any = None
        while True:
            points, offset = self._call(
                self._c.scroll,
                self._name,
                scroll_filter=flt,
                limit=256,
                offset=offset,
                with_payload=payload_sel,
                with_vectors=False,
            )
            out += [Retrieved(str(p.id), 0, dict(p.payload or {})) for p in points]
            if offset is None:
                break
        return sorted(out, key=lambda r: (r.payload["doc_id"], r.payload["position"]))

    def delete_document(self, tenant: TenantContext, doc_id: str) -> None:
        self.ensure_collection()
        flt = models.Filter(
            must=[
                models.FieldCondition(key="tenant_id", match=models.MatchValue(value=tenant.tenant_id)),
                models.FieldCondition(key="doc_id", match=models.MatchValue(value=doc_id)),
            ]
        )
        self._call(self._c.delete, self._name, points_selector=models.FilterSelector(filter=flt), wait=True)

    def delete_tenant(self, tenant: TenantContext) -> None:
        self.ensure_collection()
        flt = models.Filter(
            must=[models.FieldCondition(key="tenant_id", match=models.MatchValue(value=tenant.tenant_id))]
        )
        self._call(self._c.delete, self._name, points_selector=models.FilterSelector(filter=flt), wait=True)

    @staticmethod
    def _usage_id(tenant: TenantContext) -> str:
        return str(uuid.uuid5(uuid.NAMESPACE_DNS, f"usage:{tenant.tenant_id}"))

    def llm_calls_used(self, tenant: TenantContext) -> int:
        """LLM answers this session has used. Kept in one payload-only point, outside `delete_tenant`,
        so clearing your documents does not hand back the quota; it expires with the session."""
        self.ensure_collection()
        rows = self._call(self._c.retrieve, self._name, ids=[self._usage_id(tenant)], with_payload=True)
        if not rows:
            return 0
        payload = rows[0].payload or {}
        if int(payload.get("expires_at", 0)) <= int(time.time()):
            return 0
        return int(payload.get("llm_calls", 0))

    def record_llm_call(self, tenant: TenantContext, used_before: int) -> int:
        """Store `used_before + 1`. Not atomic: two parallel answers can count as one, which only ever
        errs in the user's favour."""
        self.ensure_collection()
        used = used_before + 1
        self._call(
            self._c.upsert,
            self._name,
            points=[
                models.PointStruct(
                    id=self._usage_id(tenant),
                    vector={},
                    payload={
                        "usage_tenant": tenant.tenant_id,
                        "llm_calls": used,
                        "expires_at": tenant.expires_at,
                    },
                )
            ],
            wait=True,
        )
        return used

    def purge_expired(self, now_epoch: int) -> None:
        """Maintenance sweep across all tenants; reachable only through the cron endpoint."""
        self.ensure_collection()
        flt = models.Filter(must=[models.FieldCondition(key="expires_at", range=models.Range(lt=now_epoch))])
        self._call(self._c.delete, self._name, points_selector=models.FilterSelector(filter=flt), wait=True)
