> **Design specification.** This is the original design for the project. The shipped backend is Python 3.12 / FastAPI (managed with uv) on Vercel, so file names such as `*.ts`, `src/...`, Next.js route handlers, Zod and Pino map to their Python equivalents under `app/` (`pydantic`, `logging`, FastAPI routes). Groq is replaced by an OpenAI-compatible provider chain (OpenRouter). Sections that are not built yet are listed in the README under "Design vs. implementation". The as-built reference is [architecture](architecture.md), [chunking & retrieval](chunking-and-retrieval.md), [API](api.md) and [evaluation](evaluation.md).

# 03 — API Structure & Contract

## 1. Global HTTP Conventions

* **Base Path:** `/api` (Same-origin Next.js 16 Route Handlers; all provider keys remain strictly server-side).
* **Session Identity:** Managed transparently via an `HttpOnly`, `SameSite=Lax`, HMAC-SHA256 signed cookie (`mr_session`). Clients never transmit `tenant_id` in request bodies. The cookie is minted in `src/proxy.ts` and forwarded on the same request, so first-hit route handlers see the same `sid`.
* **Standard Response Headers:**
  * `X-Request-Id: <uuidv4>` — correlates every HTTP response with OpenTelemetry traces and Pino NDJSON logs.
  * `Cache-Control: no-store` — prevents proxy/browser caching of session-scoped documents or query answers.
  * `Retry-After: <seconds>` — included on all `429` responses.
* **Validation:** All inputs are validated via **Zod** before invoking any service.

### Unified Error Envelope
Every non-2xx response conforms strictly to:
```json
{
  "error": {
    "code": "ERR_RATE_LIMITED",
    "message": "Rate limit exceeded. Please wait before retrying.",
    "details": {},
    "retry_after_sec": 15,
    "request_id": "6f2e8a10-4c91-4d2b-8a01-9f88a1c3d210"
  }
}
```

### Canonical Error Code Matrix

| HTTP | Code | Retryable? | Trigger Condition |
| :--- | :--- | :--- | :--- |
| `400` | `ERR_VALIDATION_FAILED` | No | Invalid JSON, query $<3$ or $>1{,}000$ chars, empty text, or session doc limit ($5$) reached |
| `401` | `ERR_UNAUTHORIZED` | No | Missing or invalid `CRON_SECRET` bearer token on `/api/cron/cleanup` |
| `403` | `ERR_FORBIDDEN_ORIGIN` | No | Cross-origin `POST`/`DELETE` request failing `Origin`/`Host` verification |
| `404` | `ERR_NOT_FOUND` | No | Requested `doc_id` does not exist or has expired within caller's session |
| `413` | `ERR_PAYLOAD_TOO_LARGE` | No | File $> 4\text{ MB}$, extracted text $> 150{,}000$ chars, or PDF $> 75$ pages |
| `415` | `ERR_UNSUPPORTED_MEDIA_TYPE` | No | Extension or magic bytes outside `.txt`, `.md`, `.pdf` |
| `422` | `ERR_PDF_NO_TEXT_LAYER` | No | Uploaded PDF contains $<20$ extractable non-whitespace characters |
| `429` | `ERR_RATE_LIMITED` | Yes (after `retry_after_sec`) | Local sliding-window limiter or all upstream provider quotas exhausted |
| `502` | `ERR_UPSTREAM_PROVIDER` | Yes (backoff) | Qdrant, Jina, or Groq network failure or `AbortController` timeout |
| `500` | `ERR_INTERNAL` | No | Unhandled server exception (stack logged server-side only) |

---

## 2. Shared Zod Request Schemas

```typescript
export const IngestJsonSchema = z.object({
  title: z.string().trim().min(1).max(160).optional(),
  source: z.string().trim().min(1).max(160).default("pasted-text"),
  text: z.string().min(20, "Input must contain at least 20 characters").max(150_000),
});

export const QueryRequestSchema = z.object({
  query: z.string().trim().min(3).max(1_000),
  top_k: z.number().int().min(1).max(5).default(5),   // reranker top_n = top_k
  doc_ids: z.array(z.string().regex(/^[a-f0-9]{24}$/)).max(5).optional(),
});

export const DeleteDocumentsQuerySchema = z.object({
  doc_id: z.string().regex(/^[a-f0-9]{24}$/).optional(),
});
```

---

## 3. Endpoint Specifications

### 3.1 `GET /api/health`
Verifies application liveness and Qdrant collection reachability (also pinged by the scheduled keep-alive workflow).

* **Response `200 OK`:**
```json
{
  "status": "ok",
  "qdrant": {
    "reachable": true,
    "collection": "minirag_chunks_v1"
  },
  "timestamp": "2026-12-08T10:15:00.000Z"
}
```
* **Response `503 Service Unavailable`:** Returned if Qdrant is unreachable (`qdrant.reachable: false`).

---

### 3.2 `GET /api/sample`
Serves the bundled technical sample document (`helios-cache-spec.md`) for instant onboarding previews alongside curated starter queries.

* **Response `200 OK`:**
```json
{
  "title": "Helios Distributed Cache — Engineering Spec v2.4",
  "source": "helios-cache-spec.md",
  "content": "# Helios Distributed Cache — Engineering Spec v2.4\n...",
  "char_count": 7840,
  "suggested_queries": [
    "What replication factor and write quorum does Helios use for cross-AZ durability?",
    "What is the p99 write latency and eviction policy for Tier-1 vs. Tier-2 nodes?",
    "How many virtual nodes per physical server are assigned in ConsistentHashRing, and which hash function is used?",
    "How do the failure-detector heartbeat interval and ring rebalancing interact during a node outage?",
    "What is the monthly enterprise pricing per terabyte for Helios Managed Cloud?"
  ]
}
```

---

### 3.3 `POST /api/ingest`
Extracts, chunks, embeds, and idempotently upserts a document into the caller's isolated 1-hour session workspace.

* **Content-Type A — `application/json`:** Validated against `IngestJsonSchema`.
* **Content-Type B — `multipart/form-data`:**
  * `file`: Required binary upload (`.txt`, `.md`, or `.pdf`, $\le 2\text{ MB}$).
  * `title`: Optional string ($\le 160$ chars; defaults to first H1 heading or sanitized filename).
* **Response `201 Created`:**
```json
{
  "doc_id": "a7f3c9d1e4b28910a2c4f611",
  "title": "Helios Distributed Cache — Engineering Spec v2.4",
  "source": "helios-cache-spec.md",
  "expires_at": "2026-12-08T11:15:00.000Z",
  "stats": {
    "char_count": 7840,
    "chunk_count": 7,
    "block_breakdown": {
      "prose": 4,
      "table": 1,
      "code": 2
    },
    "total_tokens": 1233,
    "deduplicated": false
  },
  "telemetry": {
    "extract_ms": 1,
    "chunk_ms": 3,
    "embed_ms": 214,
    "upsert_ms": 88,
    "total_ms": 306,
    "estimated_cost_usd": 0.000117
  }
}
```

---

### 3.4 `POST /api/query`
Executes Hybrid Recall (Dense + BM25 RRF) $\rightarrow$ `jina-reranker-v3.5` $\rightarrow$ Confidence Gate $\rightarrow$ Groq Fallback Chain $\rightarrow$ Citation Audit.

* **Request (`application/json`):** Validated against `QueryRequestSchema`.
* **Response `200 OK` (Grounded Answer):**
```json
{
  "request_id": "6f2e8a10-4c91-4d2b-8a01-9f88a1c3d210",
  "grounded": true,
  "no_answer_reason": null,
  "answer": "Tier-1 nodes sustain a p99 write latency of 1.8 ms under 10k ops/s [1] and enforce an LRU-K (K=2) eviction policy when memory crosses 85% utilization [1][2].",
  "cited_indices": [1, 2],
  "sources": [
    {
      "citation_index": 1,
      "cited": true,
      "chunk_id": "8e11a9c0-5c12-5d4a-9b11-4409a8f12c01",
      "doc_id": "a7f3c9d1e4b28910a2c4f611",
      "title": "Helios Distributed Cache — Engineering Spec v2.4",
      "source": "helios-cache-spec.md",
      "section": "Performance Benchmarks > Tier Specifications",
      "position": 2,
      "content_type": "table",
      "language": null,
      "token_count": 380,
      "overlap_percent": 0,
      "rrf_rank": 1,
      "rerank_score": 0.892,
      "snippet": "| Tier | p99 Write | Eviction Policy |..."
    }
  ],
  "telemetry": {
    "model_used": "openai/gpt-oss-20b",
    "fallback_triggered": false,
    "top_confidence_pct": 89,
    "confidence_band": "high",
    "retrieved_count": 5,
    "reranked_count": 5,
    "citations_repaired": 0,
    "timing_ms": {
      "embed_ms": 112,
      "retrieve_ms": 48,
      "rerank_ms": 195,
      "llm_ms": 340,
      "audit_ms": 1,
      "total_ms": 696
    },
    "tokens": {
      "embed_tokens": 18,
      "rerank_tokens": 2310,
      "llm_prompt_tokens": 1050,
      "llm_completion_tokens": 94
    },
    "estimated_cost_usd": {
      "embedding": 0.000001,
      "rerank": 0.000116,
      "llm": 0.000212,
      "total": 0.000329
    }
  }
}
```

* **Response `200 OK` (Graceful No-Answer — Pre-LLM Short-Circuit):**
```json
{
  "request_id": "9a1c3f77-2d81-4a02-98c1-7b120e4a1102",
  "grounded": false,
  "no_answer_reason": "low_retrieval_confidence",
  "answer": "I could not find sufficient evidence in your uploaded documents to answer this question.",
  "cited_indices": [],
  "sources": [
    {
      "citation_index": 1,
      "cited": false,
      "chunk_id": "7b22c1f0-...",
      "doc_id": "a7f3c9d1e4b28910a2c4f611",
      "title": "Helios Distributed Cache — Engineering Spec v2.4",
      "source": "helios-cache-spec.md",
      "section": "Architecture & Cross-AZ Durability",
      "position": 0,
      "content_type": "prose",
      "language": null,
      "token_count": 520,
      "overlap_percent": 0,
      "rrf_rank": 4,
      "rerank_score": 0.142,
      "snippet": "..."
    }
  ],
  "telemetry": {
    "model_used": null,
    "fallback_triggered": false,
    "top_confidence_pct": 14,
    "confidence_band": "none",
    "retrieved_count": 5,
    "reranked_count": 5,
    "citations_repaired": 0,
    "timing_ms": {
      "embed_ms": 108,
      "retrieve_ms": 44,
      "rerank_ms": 182,
      "llm_ms": 0,
      "audit_ms": 0,
      "total_ms": 334
    },
    "tokens": {
      "embed_tokens": 15,
      "rerank_tokens": 2310,
      "llm_prompt_tokens": 0,
      "llm_completion_tokens": 0
    },
    "estimated_cost_usd": {
      "embedding": 0.000001,
      "rerank": 0.000116,
      "llm": 0,
      "total": 0.000117
    }
  }
}
```

---

### 3.4.1 Streaming Mode (SSE)
Same endpoint and request body; send `Accept: text/event-stream` to stream. Without that header the endpoint returns the single JSON object above (used by the eval harness and benchmarks).

| Event | Payload | When |
| :--- | :--- | :--- |
| `sources` | `{ sources: [...] }` (same shape as the JSON response, `cited` not yet known) | Right after rerank, before any LLM call |
| `token` | `{ delta: "..." }` | For each generated token chunk |
| `done` | The **complete JSON response** from §3.4, plus `telemetry.timing_ms.ttft_ms` | After citation audit |
| `error` | The standard error envelope | On any failure |

Rules:
* **The audited `done.answer` is authoritative.** The UI streams `token` deltas for responsiveness, then replaces the text with `done.answer` so hallucinated `[n]` markers are stripped and grouped citations normalized.
* **No-answer short-circuit:** emits `sources` then `done` immediately (no `token` events, `llm_ms: 0`).
* **Fallback only before the first token.** A `429`/`503` before any token advances the Groq chain; a failure after streaming began emits `error` (partial text stays visible, marked incomplete).
* Response headers: `Content-Type: text/event-stream`, `Cache-Control: no-store, no-transform`, `X-Accel-Buffering: no`; a `: keep-alive` comment every 15 s. Aborting the fetch cancels the upstream Groq request.

---

### 3.5 `GET /api/documents`
Lists active, non-expired documents scoped to the caller's session.

* **Response `200 OK`:**
```json
{
  "session_ttl_seconds": 3600,
  "documents": [
    {
      "doc_id": "a7f3c9d1e4b28910a2c4f611",
      "title": "Helios Distributed Cache — Engineering Spec v2.4",
      "source": "helios-cache-spec.md",
      "chunk_count": 7,
      "block_breakdown": { "prose": 4, "table": 1, "code": 2 },
      "expires_at": "2026-12-08T11:15:00.000Z"
    }
  ]
}
```

---

### 3.6 `GET /api/documents/[docId]/chunks`
On-demand chunk inspection endpoint powering the compact Chunk Inspector list and per-chunk Raw/Visual preview drawer. Enforces strict `tenant_id` and `expires_at > now` filtering inside `QdrantAdapter`.

* **Response `200 OK`:**
```json
{
  "doc_id": "a7f3c9d1e4b28910a2c4f611",
  "title": "Helios Distributed Cache — Engineering Spec v2.4",
  "chunks": [
    {
      "chunk_id": "8e11a9c0-5c12-5d4a-9b11-4409a8f12c01",
      "short_id": "8e11a9c0",
      "position": 0,
      "section": "Architecture & Cross-AZ Durability",
      "content_type": "prose",
      "language": null,
      "token_count": 520,
      "overlap_tokens": 0,
      "overlap_percent": 0,
      "display_text": "# Helios Distributed Cache..."
    },
    {
      "chunk_id": "3c72b4d9-1a04-5f22-8e91-1102c9a4e712",
      "short_id": "3c72b4d9",
      "position": 2,
      "section": "Performance Benchmarks > Tier Specifications",
      "content_type": "table",
      "language": null,
      "token_count": 380,
      "overlap_tokens": 0,
      "overlap_percent": 0,
      "display_text": "| Tier | p99 Write | Eviction Policy |\n| --- | --- | --- |\n..."
    }
  ]
}
```
* **Response `404 Not Found`:** Returned if `docId` does not belong to the caller's session or has expired.

---

### 3.7 `DELETE /api/documents`
Deletes either a single document (`?doc_id=<id>`) or the entire active session workspace (when `doc_id` is omitted). Always enforces `tenant_id == verifiedSessionId`.

* **Response `200 OK`:**
```json
{
  "deleted": true,
  "scope": "single",
  "doc_id": "a7f3c9d1e4b28910a2c4f611"
}
```

---

### 3.8 `POST | GET /api/cron/cleanup`
Protected maintenance endpoint triggered every 6 hours by GitHub Actions (`POST`) and daily by Vercel Cron (`GET`; Vercel automatically sends `Authorization: Bearer $CRON_SECRET`) to physically delete expired points (`expires_at < now`) and prevent Qdrant Cloud free-tier inactivity suspension.

* **Header Required:** `Authorization: Bearer <CRON_SECRET>` (compared via `crypto.timingSafeEqual`).
* **Response `200 OK`:**
```json
{
  "purged": true,
  "cutoff_epoch": 1765188900,
  "duration_ms": 62
}
```