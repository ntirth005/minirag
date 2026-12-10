# API

Same-origin JSON API under `/api`. Every response carries `X-Request-Id` (the same id appears in the logs and in a query response's `request_id`); `/api/*` responses carry `Cache-Control: no-store` (except `/api/sample`). There is no `tenant_id` in any request: identity is the signed `mr_session` cookie, minted on first use.

## Error envelope

```json
{ "error": { "code": "ERR_RATE_LIMITED", "message": "…", "details": {}, "retry_after_sec": 15, "request_id": "…" } }
```

| HTTP | Code | When |
| :-- | :-- | :-- |
| 400 | `ERR_VALIDATION_FAILED` | Bad JSON or fields, query not 3–1,000 chars, text under 20 chars, session already holds 5 documents |
| 401 | `ERR_UNAUTHORIZED` | Missing or wrong `CRON_SECRET` bearer token on the cleanup endpoint |
| 403 | `ERR_FORBIDDEN_ORIGIN` | `Origin` header present and different from `Host` on a mutating request |
| 404 | `ERR_NOT_FOUND` | Unknown or expired `doc_id`, or any path that is not `/` or a documented `/api/*` route |
| 405 | `ERR_METHOD_NOT_ALLOWED` | Wrong HTTP method on an existing route |
| 413 | `ERR_PAYLOAD_TOO_LARGE` | File over 4 MB, text over 150,000 chars, PDF over 75 pages, document over 150 chunks |
| 415 | `ERR_UNSUPPORTED_MEDIA_TYPE` | Extension not `.txt` / `.md` / `.pdf`, wrong PDF magic bytes, non-UTF-8 text, encrypted PDF |
| 422 | `ERR_PDF_NO_TEXT_LAYER` | PDF with fewer than 20 extractable characters |
| 429 | `ERR_LLM_QUOTA` | The session used all `LLM_CALLS_PER_SESSION` AI answers (default 15); `details` has `llm_calls_used` and `llm_calls_limit`. Refused questions are free |
| 429 | `ERR_RATE_LIMITED` | Local limiter, or every LLM in the chain is rate-limited; includes `Retry-After` |
| 502 | `ERR_UPSTREAM_PROVIDER` | Qdrant, Jina or the LLM failed or timed out |
| 500 | `ERR_INTERNAL` | Unexpected error (stack trace is logged, never returned) |

## Endpoints

### `GET /api/health`
`200 {"status":"ok","qdrant":{"reachable":true,"collection":"minirag_chunks_v1"}}`, or `503` with `"status":"degraded"` if Qdrant is unreachable.

### `GET /api/sample`
The bundled Helios spec plus five suggested questions (four answerable, one not): `{title, source, content, char_count, suggested_queries[]}`.

### `POST /api/ingest`  (rate limit: 5/min per session, 10/min per IP)
Either `application/json` `{ "text": "…(20–150,000 chars)", "source": "pasted-text", "title": "optional" }` or `multipart/form-data` with a `file` field (and optional `title`). Returns `201`:

```json
{
  "doc_id": "a7f3c9d1e4b28910a2c4f611", "title": "…", "source": "…", "expires_at": "2026-12-08T11:15:00.000Z",
  "stats": { "char_count": 5521, "chunk_count": 7, "block_breakdown": {"prose": 4, "table": 1, "code": 2},
             "total_tokens": 1233, "deduplicated": false },
  "telemetry": { "extract_ms": 0, "chunk_ms": 1, "embed_ms": 214, "upsert_ms": 88, "total_ms": 306, "estimated_cost_usd": 0.000079 }
}
```

### `POST /api/query`  (rate limit: 6/min per session, 12/min per IP)
`no_answer_reason` is `low_retrieval_confidence` (best rerank score below the gate), `no_documents` (nothing is indexed for the session, so the answer says no document is attached or indexed) or one set by the citation auditor.

Body: `{ "query": "3–1,000 chars", "top_k": 1–5 (default 5), "rerank": true|false (default true), "doc_ids": ["24-hex", …] (optional, ≤ 5) }`.

```json
{
  "request_id": "…", "grounded": true, "no_answer_reason": null,
  "answer": "Helios uses RF = 3 and W = 2 [1].", "cited_indices": [1],
  "sources": [{ "citation_index": 1, "cited": true, "chunk_id": "…", "doc_id": "…", "title": "…", "source": "…",
                "section": "… > Architecture & Cross-AZ Durability", "position": 0, "content_type": "prose",
                "language": null, "token_count": 415, "overlap_percent": 0, "rrf_rank": 1,
                "rerank_score": 0.8, "snippet": "first 280 chars" }],
  "telemetry": {
    "model_used": "…", "fallback_triggered": false, "top_confidence_pct": 80, "reranker_enabled": true, "top_cosine": 0.6, "confidence_band": "high",
    "retrieved_count": 7, "reranked_count": 5, "citations_repaired": 0,
    "timing_ms": { "embed_ms": 0, "retrieve_ms": 0, "rerank_ms": 0, "llm_ms": 0, "audit_ms": 0, "total_ms": 0 },
    "tokens": { "embed_tokens": 0, "rerank_tokens": 0, "llm_prompt_tokens": 0, "llm_completion_tokens": 0 },
    "estimated_cost_usd": { "embedding": 0, "rerank": 0, "llm": 0, "total": 0 }
  }
}
```

With `rerank: false` the Jina call is skipped: the top `top_k` hybrid (RRF) candidates go to the LLM unscored, so the confidence gate does not apply (the citation auditor still does), `rerank_score` and `top_confidence_pct` are `null` (each source's `cosine_score`, the dense cosine against the query, is always returned and is uncalibrated, so it never gates), `confidence_band` is `none` and rerank time and cost are `0`. `confidence_band` is `high`, `low` (best score below 0.50) or `none` (no answer). A no-answer response has `grounded: false`, `no_answer_reason`, `llm_ms: 0` and `llm` cost `0`. The answer is returned in one piece (streaming is on the roadmap).

### `GET /api/documents`
`{ "session_ttl_seconds": 3600, "documents": [{doc_id, title, source, chunk_count, block_breakdown, expires_at}] }`

### `GET /api/documents/{doc_id}/chunks`
`{ doc_id, title, chunks: [{chunk_id, short_id, position, section, content_type, language, token_count, overlap_tokens, overlap_percent, display_text}] }`; `404` if the id is not in your session or has expired. `doc_id` must match `^[a-f0-9]{24}$`.

### `DELETE /api/documents[?doc_id=…]`
Deletes one document, or the whole session when `doc_id` is omitted: `{ "deleted": true, "scope": "single" | "all" }`.

### `GET /api/session`
Header countdown and LLM budget: `{ expires_at, seconds_left, ttl_seconds, llm_calls_used, llm_calls_limit }`. `llm_calls_used` is `null` if Qdrant is unreachable. The session is a signed cookie, so nothing is stored for it; the expiry is the cookie's issue time plus the TTL.

### `GET | POST /api/cron/cleanup`
Requires `Authorization: Bearer $CRON_SECRET` (compared in constant time). Deletes every point with `expires_at < now` across all sessions and returns `{ purged, cutoff_epoch, duration_ms }`. Called daily by Vercel Cron (`GET`) and every 6 hours by GitHub Actions (`POST`). The ingest path also runs the same sweep at most once every 10 minutes per instance.

## Sessions and abuse controls

- **Cookie:** `mr_session = sid.iat.signature`, HMAC-SHA256 over `sid.iat`, `HttpOnly`, `SameSite=Lax`, `Secure` on HTTPS, `Max-Age` 3600. Expiry is `iat + 3600`, so documents and cookie expire together.
- **Origin check:** requests with an `Origin` header whose host differs from `Host` are rejected on `POST`/`DELETE`; clients that send no `Origin` (curl, the eval harness) are allowed.
- **Rate limits:** sliding window per session and per client IP (first `X-Forwarded-For` entry, which Vercel sets). The limiter is in memory, so each serverless instance counts separately.

## Streaming

`POST /api/query` with `Accept: text/event-stream` streams Server-Sent Events; without it the endpoint returns the single JSON object above.

| Event | Payload |
| :-- | :-- |
| `sources` | `{ sources: [...] }` right after rerank, before any LLM call |
| `token` | `{ delta }` for each generated chunk |
| `done` | The complete JSON response, plus `telemetry.timing_ms.ttft_ms`; its audited `answer` replaces the streamed text |
| `error` | The standard error envelope |

A no-answer short-circuit emits `sources` then `done` with no tokens. The model chain only advances before the first token; a later failure emits `error` and the partial text stays visible, marked incomplete. Aborting the request closes the upstream connection.
