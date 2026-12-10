# 01 — System architecture

## Scope (shipped)

Minirag is a zero-signup, ephemeral workspace: opening the app starts a signed 1-hour session; the user pastes or uploads `.txt`, `.md` or `.pdf`, then asks questions and gets streamed answers with citations that map to the exact source chunk. Everything is deleted when the session expires. Optional hardening that is not built yet is on the [roadmap](07-roadmap.md); accounts and login are out of scope.

Retrieval runs in two stages, then the gate and the model:

| Stage | What happens |
| :-- | :-- |
| **Stage 1: recall** | One Qdrant call fuses dense (512-d cosine) and server-side BM25 with RRF and returns up to 20 candidates; a Jaccard (0.85) guard drops near-duplicates |
| **Stage 2: precision** | `jina-reranker-v3.5` scores the survivors with a cross-encoder; the top 5 above 0.20 go to the prompt |
| **Gate** | Best rerank score below 0.25 means no LLM call and a "not enough evidence" answer |
| **Answer** | DeepSeek (primary) or the OpenRouter free chain streams the answer; the citation auditor strips hallucinated `[n]` markers |

Each session may use 15 AI answers (`LLM_CALLS_PER_SESSION`); questions the gate refuses are free. Every service and storage call takes a generic `TenantContext` (today the signed session id). Accounts and login are out of scope by decision (a session is the only identity).

## Layers

## Layers

```text
app/main.py ──▶ app/services ──▶ app/domain   (pure Python: no network, no env, no files)
 (transport)    (orchestration)  └▶ app/infra    (Qdrant, Jina, LLM, sessions, limiter, PDF/upload checks)
```

| Layer | Responsibility | Must not |
| :-- | :-- | :-- |
| `app/main.py`, `app/api/` | Parse requests, validate with Pydantic, check `Origin`, apply rate limits, map errors to the envelope | Call providers directly or contain business logic |
| `app/services/` | `IngestionService` and `QueryService`: sequence the steps, measure stage timings, aggregate tokens and cost | Know about HTTP |
| `app/domain/` | Chunking, prompt building, citation audit, diversity guard, cost maths | Do I/O, read environment variables or import SDKs, so every algorithm is directly unit-testable |
| `app/infra/` | Provider clients with timeouts, session signing, rate limiter, upload sanitiser, settings | Import services or routes |

`app/container.py` is the composition root. Tests replace it with in-memory fakes (`tests/fakes.py`), which is how the service and API tests run without network access.

## Ingest flow

1. Normalise (`NUL`/BOM removal, line endings, trailing whitespace outside fences).
2. `chunk_document` → section-bounded chunks (see [02-chunking-and-retrieval.md](02-chunking-and-retrieval.md)).
3. Content-hash the document (`sha256(tenant:source:text)[:24]`); if that doc already exists in the session, return `deduplicated: true` without calling Jina.
4. Enforce the session limit (5 documents) and the chunk cap (150 per document).
5. Embed all chunks (`retrieval.passage`, batches of 64) and upsert with `wait=true`, so they are searchable on the next request.

## Query flow

Embed query → Qdrant hybrid query → near-duplicate guard → rerank → confidence gate → prompt → LLM (with fallback chain) → citation audit. `QueryService.events()` is a generator that yields `sources`, optional `token` deltas and a final `done`; the JSON response and the SSE stream (`Accept: text/event-stream`) are the same code path, so they cannot drift apart. The retrieval half is `QueryService.retrieve()`, which `--calibrate` reuses without the LLM.

## UI

Source files live in `app/web` (`index.html`, `css/style.css`, `js/*.js`, one file per concern, each under about 90 lines). `app/page.py` concatenates them in filename order into one document at startup. The page has three zones (intake and documents, chunk inspector, ask and answer) that the user can collapse and resize (remembered in `localStorage`), stacked tabs on mobile, Visual/Raw previews with a DOM-only Markdown renderer, and Mermaid diagrams loaded lazily from a pinned CDN version. No user content is ever inserted with `innerHTML`.

## Failure behaviour

| Failure | Behaviour |
| :-- | :-- |
| Nothing indexed for the session (or all expired) | HTTP 200, `grounded: false`, `no_answer_reason: no_documents`, answer "No document is attached or indexed yet…"; no rerank, no LLM call |
| Weak retrieval (best rerank score < 0.25) | HTTP 200, `grounded: false`, `no_answer_reason: low_retrieval_confidence`; no LLM call, `llm` cost 0 |
| Model replies `INSUFFICIENT_EVIDENCE` | HTTP 200, `grounded: false`, `no_answer_reason: llm_insufficient_evidence` |
| LLM model returns 429, 5xx, a network error or an empty completion | Next model in `LLM_MODEL_CHAIN`; `fallback_triggered: true` |
| Every model in the chain fails with 429 | HTTP 429 `ERR_RATE_LIMITED` with `retry_after_sec` (the UI shows a retry message) |
| Qdrant, Jina or LLM network / 5xx failure | HTTP 502 `ERR_UPSTREAM_PROVIDER`; details are logged, not returned |
| Model rejects the OpenRouter `reasoning` parameter (HTTP 400) | The client retries once without it |
| LLM fails after tokens were streamed | An SSE `error` event; the partial text stays visible, marked incomplete (the model chain only advances before the first token) |
| Mermaid library cannot load, or a diagram is invalid | The diagram is shown as its source in a code block |
| Hallucinated citation `[n]` | Marker stripped and counted in `citations_repaired` |

Timeouts: Jina query embedding 10 s, passage embedding 20 s, rerank 15 s, each LLM call 30 s, Qdrant client 15 s. The Vercel function limit is 60 s.

## Free-tier quota notes

- **Jina:** about `$0.05` per million tokens. A rerank call sends up to 20 candidates (up to 1,200 tokens each with the default cap), so the worst case is about 24k tokens per query; the query limiter (6/min per session) bounds this.
- **Qdrant Cloud free cluster:** can be suspended after inactivity; the cleanup cron and the 6-hourly GitHub Action both touch it.
- **OpenRouter free models:** rate-limited per model and shared across users. Limits change; read them in the provider console and treat the fallback chain as best effort.

## Hosting

Vercel runs the FastAPI app as a Python function (`app/main.py`). The UI is written as separate files under `app/web` (HTML, CSS, one JS file per concern) and assembled by `app/page.py` into a single page served at `/`; there is no static-file route, so only `/` and `/api/*` are reachable and every other path returns a `404` envelope (enforced by `tests/test_exposure.py`). A daily Vercel cron and a 6-hourly GitHub Action call `/api/cron/cleanup`. The same code runs in Docker (`Dockerfile`) for self-hosting.
