# Minirag — Structure-Aware Hybrid RAG with Reranking and Cited Answers

> **Live app:** https://minirag-sand.vercel.app  
> **Author & resume:** `Naumisharanya Tirth` — [Resume](https://drive.google.com/file/d/1gQ4xlB1VieH84-9WZzAi1ftZ7ILweJ5u/view?usp=drive_link)
> **Docs, in reading order:** [01 architecture](docs/01-system-architecture.md) · [02 chunking & retrieval](docs/02-chunking-and-retrieval.md) · [03 API](docs/03-api-contract.md) · [04 security](docs/04-security-and-isolation.md) · [05 observability](docs/05-observability.md) · [06 evaluation & deployment](docs/06-evaluation-and-deployment.md) · [07 roadmap (built vs. not built)](docs/07-roadmap.md)
> **Original design:** the pre-build TypeScript specs are kept in [docs/design](docs/design/README.md)

Minirag lets you paste text or upload a `.txt`, `.md` or `.pdf`, then ask questions and get answers with inline citations such as `[1]`, each mapped to the exact source chunk. If the documents do not contain the answer it says so instead of guessing.

**Stack:** Python 3.12 · FastAPI · [Qdrant Cloud](https://qdrant.tech) (dense + BM25 hybrid) · [Jina AI](https://jina.ai) (embeddings + reranker) · [DeepSeek](https://api-docs.deepseek.com) `deepseek-flash` as the LLM (free OpenRouter models as fallback) · plain HTML/JS UI · hosted on Vercel.

---

## What it does

| Stage | Implementation |
| :-- | :-- |
| **Ingest** | Paste text or upload `.txt` / `.md` / `.pdf` (≤ 4 MB, ≤ 150,000 chars, ≤ 75 PDF pages; text-layer PDFs only, no OCR, see [remarks 11–12](#remarks-and-trade-offs)). Text is normalised, split with a structure-aware chunker, embedded and upserted. |
| **Chunking** | Section-bounded, 900-token target, 600-token minimum and 1,200-token hard cap (all configurable): small neighbouring blocks and small sections are merged, and up to about 6% per side is borrowed from the neighbouring chunks as whole sentences or lines, so usually 4–6% of a chunk and only on a side that has a neighbour (drawn dotted in the inspector, part of the chunk text). Tables and code are kept whole when they fit; otherwise tables split on rows with the header repeated, and code splits on lines with the fence repaired. |
| **Retrieve** | One Qdrant call: dense (512-d cosine) **and** server-side BM25 prefetch, fused with RRF → top 20 → near-duplicate guard (token Jaccard > 0.85). |
| **Rerank** | `jina-reranker-v3.5` re-scores the fused candidates → top *k* (default and max 5). |
| **No-answer gate** | If the best rerank score is below **0.25**, the LLM is **not called**; the app returns a clear "not enough evidence" response at zero LLM cost. |
| **Answer** | Sources are XML-fenced in the prompt (treated as untrusted data). The model must cite `[n]` or reply `INSUFFICIENT_EVIDENCE`. |
| **Citation audit** | Code checks every `[n]`: grouped `[1, 2]` become `[1][2]`, and markers pointing at non-existent sources are stripped and counted. |
| **UI** | A three-zone workspace (intake and documents, chunk inspector, ask and answer) that users can collapse and resize, with stacked tabs on mobile. Paste, upload (file picker or drop anywhere), load the sample, Visual/Raw previews of documents and chunks, answers streamed over SSE with a Stop button, clickable citations, a confidence pill and a two-line timing / cost readout. |

Every response includes per-stage timings (`embed`, `retrieve`, `rerank`, `llm`, `audit`), token counts and an estimated cost.

---

## Architecture

```mermaid
flowchart LR
    B["Browser\nsingle HTML page"] -->|"signed HttpOnly cookie"| API["FastAPI\napp/main.py"]
    API --> SVC["Services\ningestion · query"]
    SVC --> DOM["Pure domain\nchunking · prompt · auditor · cost"]
    SVC --> J["Jina AI\nembeddings + rerank"]
    SVC --> Q[("Qdrant Cloud\ndense + BM25")]
    SVC --> L["LLM\nOpenAI-compatible"]
```

```mermaid
sequenceDiagram
    participant U as User
    participant S as Query service
    participant J as Jina
    participant Q as Qdrant
    participant L as LLM
    U->>S: question
    S->>J: embed query (512-d)
    S->>Q: hybrid query (dense 30 + BM25 30, RRF, top 20, tenant + TTL filter)
    S->>S: drop near-duplicates (Jaccard > 0.85)
    S->>J: rerank candidates (top k)
    alt best score < 0.25
        S-->>U: grounded: false (no LLM call)
    else
        S->>L: fenced sources + question
        L-->>S: answer with [n] or INSUFFICIENT_EVIDENCE
        S->>S: audit citations
        S-->>U: answer, sources, telemetry
    end
```

Dependency rule: `app/main.py` (transport) → `app/services` → `app/domain` (pure Python, no I/O) and `app/infra` (providers). Details in [docs/01-system-architecture.md](docs/01-system-architecture.md).

### Vector index (Qdrant)

| Setting | Value |
| :-- | :-- |
| Collection | `minirag_chunks_v1` (one shared collection, tenant-filtered) |
| Dense vector | `dense`: 512-d, cosine (`jina-embeddings-v5-text-small`, Matryoshka-truncated, normalised) |
| Sparse vector | `bm25`: server-side `qdrant/bm25` inference, IDF modifier |
| Payload indexes | `tenant_id` (keyword, tenant-optimised), `expires_at` (integer), `doc_id` (keyword) |
| Point ID | UUIDv5 of `tenant:doc:position`, so re-ingesting overwrites instead of duplicating |
| Stored per chunk | `source`, `title`, `section` (heading breadcrumb), `position`, content type, language, token and overlap counts, neighbour chunk ids, display + contextual text |
| Isolation | Every read, scroll and delete is filtered by `tenant_id` **and** `expires_at > now` inside `QdrantStore`, not by the caller |

### Providers and settings

| Component | Choice |
| :-- | :-- |
| Embeddings | `jina-embeddings-v5-text-small`, 512 dims, `retrieval.passage` / `retrieval.query` tasks |
| Reranker | `jina-reranker-v3.5` (listwise cross-encoder), `top_n = top_k`; the UI has a "Rerank results" switch (on by default) that skips it for comparison |
| Retriever | Hybrid dense + BM25, RRF fusion, top 20, then a client-side near-duplicate guard (MMR-style diversity) |
| LLM | DeepSeek (`deepseek-flash`, thinking off) first when `DEEPSEEK_API_KEY` is set, then any OpenAI-compatible endpoint via `LLM_BASE_URL` with an ordered model fallback chain (`LLM_MODEL_CHAIN`, currently OpenRouter free models). Each session gets `LLM_CALLS_PER_SESSION` (15) AI answers, counted in Qdrant; questions the confidence gate refuses are free. The header shows the session countdown and the count. |
| Prompt | `temperature 0.1`, `max_completion_tokens 1200`, DeepSeek thinking disabled and OpenRouter reasoning disabled, for speed |
| Chunk bounds | `CHUNK_MIN_TOKENS=600`, `CHUNK_TARGET_TOKENS=900`, `CHUNK_HARD_CAP_TOKENS=1200` (cap includes overlap) |
| Gate thresholds | `RERANK_MIN_SCORE=0.25`, `RERANK_KEEP_SCORE=0.20`, `RERANK_WARN_SCORE=0.50` (see [calibration](docs/06-evaluation-and-deployment.md#threshold-calibration)) |

---

## Results

The 5-question gold set against the **live deployment**, run twice ([full report of run 1](eval/results.md)); every metric below was identical across both runs except the marker count:

> **Stale after the chunking change:** these numbers were measured on the earlier chunking (7 chunks, no merging, overlap only inside split sections). Merging and neighbour overlap came later and the live eval has not been re-run yet, so treat these as the previous baseline until `uv run python -m app.eval.run_eval --url <live>` is repeated.

| Metric | Result |
| :-- | --: |
| Recall@5 (target sections in the top-5 sources) | **100%** |
| Citation precision (inline `[n]` pointing at a target section) | **100%** (8 of 8 markers in run 1, 7 of 7 in run 2) |
| No-answer accuracy (unanswerable question refused) | **100%** |
| Overall pass rate (grounded + every expected fact present) | **100%** (5 of 5) |
| Retrieval precision@5 (top-5 sources from a target section) | 45% |
| End-to-end latency, answerable questions | 2.2 – 7.4 s (free LLM) |
| End-to-end latency, no-answer path | 0.5 s (no LLM call) |

How to read this: the gold set has only 5 cases and ran once on free, non-deterministic models, so it is a smoke-level result, not a benchmark. The number of citation markers varies between runs because the model is non-deterministic. Retrieval precision is low by construction: the bundled sample has 7 chunks, each question needs 1–2 of them, and 5 slots are always returned. Method and caveats: [docs/06-evaluation-and-deployment.md](docs/06-evaluation-and-deployment.md).

**Threshold calibration.** Across 4 answerable questions and 6 unanswerable probes, the weakest answerable top score was 0.562 and the strongest unanswerable was 0.129, so the 0.25 gate sits well inside the gap. The model's own `INSUFFICIENT_EVIDENCE` reply is a second layer for borderline cases.

---

## Quick start

Requires Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/ntirth005/minirag && cd minirag
cp .env.example .env            # then fill in the keys below
uv sync
uv run uvicorn app.main:app --reload
# open http://127.0.0.1:8000  → "Load sample" → ask a question
```

> If tests or `uv run` behave oddly, check for a stray `PYTHONPATH` in your shell (`unset PYTHONPATH`).

### Keys you need

| Variable | Where to get it |
| :-- | :-- |
| `QDRANT_URL`, `QDRANT_API_KEY` | [cloud.qdrant.io](https://cloud.qdrant.io): create a free cluster; endpoint on the cluster page, key under *API Keys* |
| `JINA_API_KEY` | [jina.ai](https://jina.ai) dashboard (one key covers embeddings and rerank) |
| `DEEPSEEK_API_KEY` | [platform.deepseek.com](https://platform.deepseek.com): the primary LLM (`deepseek-flash`). Without it the app uses only the fallback chain below |
| `LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL_CHAIN` | Fallback: any OpenAI-compatible provider; the live app uses [OpenRouter](https://openrouter.ai/keys) free models (`https://openrouter.ai/api/v1`). The code default base URL is Groq |
| `SESSION_SECRET`, `CRON_SECRET` | Generate locally: `openssl rand -hex 32` |

[`.env.example`](.env.example) lists every variable with comments. Server keys never reach the browser.

### Commands

| Task | Command |
| :-- | :-- |
| Run tests | `uv run pytest` |
| Lint / types | `uv run ruff check .` · `uv run ruff format --check .` · `uv run mypy` |
| Evaluate (in-process) | `uv run python -m app.eval.run_eval` |
| Evaluate a deployment | `uv run python -m app.eval.run_eval --url https://your-app.vercel.app` |
| Calibrate the threshold | `uv run python -m app.eval.run_eval --calibrate` |
| Docker | `docker build -t minirag . && docker run --env-file .env -p 8000:8000 minirag` |

`requirements.txt` is exported from `uv.lock` for Vercel (`uv export --no-dev --no-hashes --no-emit-project -o requirements.txt`).

### Deploy

Vercel detects the FastAPI app at `app/main.py`; [`vercel.json`](vercel.json) sets a 60 s function limit and a daily cleanup cron (the most a Hobby plan allows). Add the environment variables in the project settings, then `vercel deploy --prod`. A GitHub Action ([`keep-alive.yml`](.github/workflows/keep-alive.yml)) also calls the cleanup endpoint every 6 hours, which keeps the free Qdrant cluster from going idle; it needs a repository secret `CRON_SECRET` and a variable `APP_URL`.

---

## Security and privacy

- **No accounts.** Each browser gets a random session, stored as an `HttpOnly`, `SameSite=Lax` cookie signed with HMAC-SHA256 and verified in constant time. Data is scoped by that session id and **expires after 1 hour**; a cleanup endpoint purges expired points.
- **Isolation is enforced in the storage layer**, so a route cannot forget the tenant filter.
- Uploads are checked for extension, size, UTF-8 validity and the `%PDF-` magic bytes; PDFs with no text layer are rejected with a clear message.
- Retrieved text is escaped and wrapped in `<source>` tags, and the prompt tells the model to treat it as data, not instructions. The UI renders answers and snippets as text nodes, never as HTML.
- Mutating requests are rejected when the `Origin` header does not match the host.
- **Only the page (`/`) and the documented `/api/*` routes exist.** The UI is authored as separate HTML, CSS and JS files but served as one assembled page, there is no static-file route, and everything else (source files, config, `/openapi.json`, trailing-slash variants, traversal attempts) returns a plain `404` in the standard error format. A test enforces this.
- **Rate limits:** queries 6/min per session and 12/min per IP; ingest 5 and 10. See remarks for the caveat.
- Documents are sent to Jina (embeddings, rerank) and to the configured LLM provider. Do not upload anything you would not send to those services.

---

## Remarks and trade-offs

1. **Small sections are merged, so a chunk can cover several topics.** Chunks below 600 tokens are merged with a neighbour across headings (up to the 900 target) so a document with many tiny sections does not become many tiny chunks; the chunk lists every section it covers. This trades topical purity for size: a question about one small section may retrieve a chunk that also holds its neighbour. The bundled sample (about 1,230 tokens) becomes 2 chunks (it was 7). A long section is split into chunks that respect the hard cap (default 1,200 tokens, including overlap), covered by a unit test over thousands of random documents. I have not measured retrieval quality on a large real corpus, and the merging and overlap changes were not A/B tested: the sample is too small to show a difference.
2. **Token counts are an estimate.** A deterministic blend of word and character counts keeps the pure domain layer dependency-free. It is slightly conservative and is used for sizing, not billing, so cost figures are approximate.
3. **DeepSeek answers first; the free OpenRouter chain is only the fallback.** DeepSeek is a paid API, so each session is limited to 15 AI answers (`LLM_CALLS_PER_SESSION`, counted in Qdrant; a question the confidence gate refuses is free) and then returns `ERR_LLM_QUOTA`. If DeepSeek fails or is not configured, the free models take over; those are rate-limited from shared pools, so in a busy period the app returns a friendly retry message.
4. **Reasoning is turned off.** DeepSeek runs with thinking disabled and OpenRouter models without reasoning. On a sample question, disabling reasoning on an OpenRouter model cut latency from 4.3 s to 2.4 s (191 to 25 completion tokens) with the same cited answer.
5. **Rate limiting is per server instance.** State is in process memory, so on serverless hosting each warm instance counts separately. It stops bursts and cookie-clearing from one client, but it is not a global quota.
6. **The no-answer threshold was calibrated on a small set** (4 answerable, 6 unanswerable probes) from one corpus. The gap is wide, but rerank score distributions can shift with other documents, so `RERANK_MIN_SCORE` is configurable and `--calibrate` re-measures it.
   **Known limitation: terse tabular documents such as invoices.** On a one-page invoice (one chunk), 6 of 10 answerable questions scored 0.29–0.44 and were answered. Four scored below the 0.25 gate (GST 0.21, due date 0.21, billing period 0.05, "which plan" 0.03) and were refused although the invoice contains the answer; with other documents loaded beside it the GST and due-date scores rose to 0.26–0.27, so only the last two still failed. The cause is that the reranker finds little to match in a table row such as "Claude Pro / Nov 16 Dec 16". Lowering the threshold would not fix it safely: "what payment method was used?", which has no answer in the invoice, scored 0.13–0.21, above the billing-period question. I kept 0.25, so these cases fail by refusing, not by guessing. Measured with retrieval only on 15 invoice questions; the invoice itself is not in the repo because it holds personal details.
7. **No AST parsing for code (no Tree-sitter).** Fenced code is split by lines and blank lines, with repaired fences and overlap, so:
   - A very large fenced class (over about 200 lines) can lose its enclosing class or module declaration once it falls outside the overlap window (about 6% of a chunk per side).
   - Multi-line string literals, docstrings and comments are not parsed, so a split can land inside one.
   - Decorators and annotations can be separated from the function they modify.
   Mermaid blocks and code up to the 1,200-token cap stay whole.
8. **Costs are estimates** from list prices recorded in `app/domain/telemetry/cost.py` (verified 2026-12-08; re-check before relying on them). `deepseek-flash` is priced in that table; free fallback models cost $0; Jina is about $0.05 per million tokens.
9. **Observability is intentionally modest:** per-request stage timings, token and cost estimates in every response, and structured JSON logs with a fixed event catalogue ([observability](docs/05-observability.md)). There is no tracing backend, by design.
10. **Embedding time dominates ingest.** Indexing the 7-chunk sample takes about 4 s on the live site, mostly the Jina embedding call.
11. **Scanned and image-only PDFs are not supported (no OCR).** `pypdf` extracts the embedded text layer only. A PDF with no extractable text is rejected with HTTP 422 `ERR_PDF_NO_TEXT_LAYER`, and complex visual or multi-column layouts are not reconstructed, so reading order can be wrong on them.
12. **Only paste, `.txt`, `.md` and `.pdf` are accepted.** There is no `.docx`, image, spreadsheet, or standalone source-code upload (`.ts`, `.py`, `.rs`); paste code or put it in a Markdown fence instead.

### Design vs. implementation

The original design in [docs/design](docs/design/README.md) describes the full target; what is built versus not built is in the [roadmap](docs/07-roadmap.md). This table is the honest status of the parts that are not complete yet; nothing here is claimed as working.

| Designed (doc) | Status |
| :-- | :-- |
| Three-zone workspace, Visual/Raw previews, sample bar, window drag-and-drop, stacked tabs on mobile (06 §1.2) | Built |
| Streamed answers over SSE with the audited `done` answer and Stop (03 §3.4.1, 06 §1.4) | Built (no 15 s keep-alive comment) |
| Rendered Markdown/GFM tables/code preview (06 §1.3) | Built, with a small safe renderer that never uses `innerHTML` |
| Rendered Mermaid diagrams (stretch) | Built: Visual mode renders them client-side in strict mode, loading `mermaid@12.4.1` from jsDelivr only when a diagram is shown; if that fails or the diagram is invalid, the source is shown as a code block |
| Canonical log catalogue (05 §1.2), log summary script and daily smoke test | Built (structured JSON logs; see [observability](docs/05-observability.md)); the 5-minute external uptime ping is owner setup |
| OpenTelemetry tracing (05 §1.1) | Dropped: stage timings already attribute latency at this size |
| Non-LLM capacity and user-scaling stress test (05 §3) | Not built |
| Security headers and benchmark-mode guard (04 §5–6) | Not built |
| Cross-encoder rerank, hybrid recall, gate, citation audit, tenant isolation, TTL | Built |

---

## Roadmap

- A user-scaling stress test with mocked providers, to measure the app's own capacity separately from provider latency
- A shared (Redis-backed) rate limiter

---

## Repository layout

```text
app/
  main.py            FastAPI routes (transport only)
  config.py          validated settings
  api/               error envelope, session + rate-limit dependencies
  services/          ingestion.py, query.py (orchestration + timings)
  domain/            pure Python: chunking/, citations/, retrieval/, telemetry/
  infra/             qdrant_store, jina, llm, session, rate_limiter, sanitizer
  eval/              gold_set.json, metrics.py, run_eval.py
  page.py            assembles the UI from app/web into one page served at /
  web/               index.html, css/style.css and js/*.js (one file per concern)
  data/              sample-corpus.md (the Helios spec used by the gold set)
tests/               141 tests: domain, services, API, SSE, exposure, uploads, limiter, LLM client
eval/results.md      latest gold-set report
Dockerfile · vercel.json · .github/workflows/{ci,keep-alive}.yml
```

Engineering rules for contributors and coding agents: [AGENT.md](AGENT.md).
