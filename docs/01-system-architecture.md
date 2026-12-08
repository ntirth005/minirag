> **Design specification.** This is the original design for the project. The shipped backend is Python 3.12 / FastAPI (managed with uv) on Vercel, so file names such as `*.ts`, `src/...`, Next.js route handlers, Zod and Pino map to their Python equivalents under `app/` (`pydantic`, `logging`, FastAPI routes). Groq is replaced by an OpenAI-compatible provider chain (OpenRouter). Sections that are not built yet are listed in the README under "Design vs. implementation". The as-built reference is [architecture](architecture.md), [chunking & retrieval](chunking-and-retrieval.md), [API](api.md) and [evaluation](evaluation.md).

# 01 — System Architecture & Separation of Concerns

## 1. System Overview & Phase 1 Boundary

**Minirag** is a lightweight, stateless-compute Retrieval-Augmented Generation engine built in **Next.js 16 (TypeScript)** and hosted on **Vercel**, backed by **Qdrant Cloud** (Rust HNSW + server-side BM25), **Jina AI** (512-d Matryoshka dense embeddings + listwise cross-encoder reranking), and **Groq** (LPU LLM inference with automatic model fallback).

### In Scope (Phase 1 — Core Engine)
* **Zero-Friction Ephemeral Workspace:** Opening the app lands directly in an isolated, HMAC-signed **1-hour session workspace** so users can ingest documents and query immediately without creating an account. A static notice clarifies that session data is automatically removed after 1 hour (no countdown timer).
* **Focused Input Support:** Raw text/Markdown paste, window-wide drag-and-drop file uploads strictly limited to `.txt`, `.md`, and `.pdf`, plus a **bundled technical sample document with optional Raw/Visual preview** so first-time users can explore prose, Markdown table, and Markdown code/Mermaid retrieval immediately.
* **Hybrid Retrieval + Rerank Pipeline:** Structure-aware chunking $\rightarrow$ Qdrant Hybrid Search (Dense + `qdrant/bm25` fused via RRF) $\rightarrow$ `jina-reranker-v3.5` listwise reranking $\rightarrow$ confidence-gated Groq generation $\rightarrow$ deterministic citation verification.
* **Observability & Capacity Profiling:** Industry-standard OpenTelemetry tracing (`@vercel/otel` + `@opentelemetry/api`) correlated with structured Pino NDJSON logging, concise per-stage latency/token/cost telemetry, and a local non-LLM load-test benchmark suite reporting hardware-grounded throughput.

* **Streaming Answers (SSE):** `POST /api/query` can stream Groq tokens to the UI, then finalizes with a server-audited answer so citation verification is never skipped (see `docs/03-api-contract.md` §3.4.1).
* **Production Packaging:** `Dockerfile` (self-hostable standalone build), GitHub Actions CI (typecheck, lint, test, build), and scheduled cleanup/keep-alive (see `docs/06-frontend-eval-and-deployment.md` §4).

### Explicitly Out of Scope (Roadmap — not built in this release)
* User registration, sign-in, password hashing, OAuth, and persistent relational user databases.
* **Sign In / Register UI controls are excluded in Phase 1.**
* **Phase 1 $\rightarrow$ Phase 2 Seam (`TenantContext`):** Every service and storage call consumes a generic `TenantContext` interface (`{ tenantId: string; ttlSeconds: number | null }`). In Phase 1, `tenantId` is the signed session ID with `ttlSeconds = 3600`; in Phase 2, `tenantId` becomes `user.id` with zero changes to chunking, indexing, or retrieval logic.

---

## 2. End-to-End Architecture Diagram

```mermaid
flowchart TB
    subgraph Client["Browser (Next.js App Router Client)"]
        UI[Workspace UI + Optional Raw/Visual Preview]
        CHK_UI[On-Demand Chunk Inspector]
        TEL[Citation Mapper & 2-Line Telemetry Bar]
    end

    subgraph Edge["Next.js 16 Entry Layer"]
        PX["src/proxy.ts\nSecurity Headers + Signed Session Cookie"]
        INS["src/instrumentation.ts\nOpenTelemetry (@vercel/otel)"]
    end

    subgraph Transport["Presentation / HTTP Layer (src/app/api/*)"]
        ING_R["POST /api/ingest"]
        QRY_R["POST /api/query\n(JSON or SSE stream)"]
        DOC_R["GET / DELETE /api/documents\nGET /api/documents/[docId]/chunks"]
        SMP_R["GET /api/sample"]
        HLT_R["GET /api/health"]
        CRN_R["POST /api/cron/cleanup"]
    end

    subgraph Services["Application Layer (src/services/*)"]
        ING_S["IngestionService"]
        QRY_S["QueryService"]
        CLN_S["CleanupService"]
    end

    subgraph Domain["Pure Domain Layer (src/domain/* — Zero Network I/O)"]
        CHK["StructureAwareChunker\nProse + Tables + MD Fenced Code"]
        CIT["PromptBuilder & CitationAuditor"]
        CST["Token & CostEstimator"]
    end

    subgraph Infra["Infrastructure Layer (src/infra/*)"]
        PDF["PdfExtractor (unpdf)"]
        QDR["QdrantAdapter\nDense + qdrant/bm25 + RRF"]
        JNA["JinaAdapter\nv5-text-small + reranker-v3.5"]
        GRQ["LlmAdapter\nModel Fallback + 429 Handling"]
        SEC["SessionSigner & RateLimiter"]
        LOG["PinoLogger + OTel Trace Correlation"]
    end

    UI --> PX --> Transport
    CHK_UI --> PX
    Transport --> SEC
    ING_R --> ING_S
    QRY_R --> QRY_S
    CRN_R --> CLN_S
    ING_S --> PDF --> CHK --> JNA
    ING_S --> QDR
    QRY_S --> JNA
    QRY_S --> QDR
    QRY_S --> GRQ
    QRY_S --> CIT
    QRY_S --> CST
    Services -.-> LOG
    INS -.-> LOG
    QRY_R --> TEL
```

---

## 3. Separation of Concerns & Module Boundaries

The codebase enforces a strict unidirectional dependency rule:

$$\text{src/app/api} \longrightarrow \text{src/services} \longrightarrow \text{src/domain} \ \& \ \text{src/infra}$$

| Layer | Directory | Responsibilities | Allowed Imports | Forbidden Imports |
| :--- | :--- | :--- | :--- | :--- |
| **Entry & Telemetry** | `src/proxy.ts`, `src/instrumentation.ts` | Security headers, signed `mr_session` cookie bootstrap, OTel registration | Next.js request/response, `@vercel/otel`, `src/infra/security/session.ts` | Services, Qdrant/Jina/Groq SDKs |
| **HTTP Transport** | `src/app/api/**/route.ts` | Parse multipart/JSON, Zod validation, rate-limit check, HTTP status mapping | `src/services/*`, `src/infra/security/*`, `src/infra/logger.ts`, `zod` | Direct Qdrant/Jina/Groq calls, chunking algorithms |
| **Application Services** | `src/services/*` | Use-case orchestration, OTel spans, stage timing, telemetry aggregation | `src/domain/*`, `src/infra/*`, `@opentelemetry/api` | Next.js `NextRequest` / `NextResponse`, React |
| **Pure Domain** | `src/domain/*` | Block parsing, table/code/prose chunking, prompt fencing, citation audit, cost math | Pure TypeScript only | `fetch`, `fs`, `process.env`, external SDKs, Next.js |
| **Infrastructure** | `src/infra/*` | External API adapters, `AbortController` timeouts, PDF extraction, signing, logging | External SDKs, `src/domain/types.ts`, `src/infra/env.ts` | React components, `src/app/*`, `src/services/*` |

### Directory Blueprint
```text
Dockerfile                             # Multi-stage standalone build for self-hosting
vercel.json                            # Daily Vercel Cron -> /api/cron/cleanup
.github/workflows/
├── ci.yml                             # typecheck + lint + test + build on every push/PR
└── keep-alive.yml                     # 6-hourly cleanup + health ping
src/
├── instrumentation.ts                 # Next.js OpenTelemetry bootstrap (@vercel/otel)
├── proxy.ts                           # Next.js 16 request proxy (headers + signed session cookie)
├── app/
│   ├── layout.tsx                     # Root layout + static 1-hour session workspace notice
│   ├── page.tsx                       # Three-zone workspace: Intake, Chunk Inspector, Query/Citations
│   └── api/                           # Thin HTTP transport adapters
│       ├── health/route.ts
│       ├── bench/metrics/route.ts     # Local-only event-loop metrics (404 unless benchmark mock mode)
│       ├── sample/route.ts
│       ├── ingest/route.ts
│       ├── query/route.ts
│       ├── documents/
│       │   ├── route.ts               # GET list / DELETE single or all
│       │   └── [docId]/chunks/route.ts # On-demand chunk list & preview payload
│       └── cron/cleanup/route.ts
├── services/                          # Use-case orchestration, OTel spans & pipeline timing
│   ├── ingestion.service.ts           # Extract -> Chunk -> Embed -> Idempotent Upsert
│   ├── query.service.ts               # Embed -> Hybrid Search -> Rerank -> Gate -> LLM -> Audit
│   └── cleanup.service.ts             # TTL expiry sweep (expires_at < now)
├── domain/                            # Pure TypeScript algorithms (zero I/O)
│   ├── chunking/
│   │   ├── parser.ts                  # Typed block parser (heading | prose | table | code)
│   │   ├── prose-splitter.ts          # Recursive paragraph/sentence splitter + 12% overlap
│   │   ├── table-splitter.ts          # Row-boundary splitter + header row re-injection
│   │   ├── code-splitter.ts           # Markdown fenced code line-aligned overlap + fence repair
│   │   └── tokenizer.ts               # Deterministic token estimator
│   ├── citations/
│   │   ├── prompt-builder.ts          # Grounded system prompt + XML source fencing
│   │   └── auditor.ts                 # Post-generation [n] validator & orphan stripper
│   ├── telemetry/
│   │   └── cost-estimator.ts          # Per-stage token & micro-USD cost model
│   └── types.ts                       # Shared immutable domain types
├── infra/                             # External SDKs, timeouts, retries, security, logging
│   ├── env.ts                         # Boot-time Zod validation of server env vars
│   ├── security/
│   │   ├── session.ts                 # HMAC-SHA256 stateless cookie signer/verifier
│   │   ├── rate-limiter.ts            # Sliding-window per-IP & per-session limiter
│   │   └── sanitizer.ts               # Input normalization, magic-byte check, file caps
│   ├── container.ts                   # Composition root: real adapters, or mocks when BENCHMARK_MOCK_UPSTREAM (refused on Vercel)
│   ├── mocks/                         # In-process Jina/Qdrant/Groq mocks with injected latency (benchmark only)
│   ├── pdf-extractor.ts               # Serverless PDF text extractor via unpdf
│   ├── qdrant.adapter.ts              # @qdrant/js-client-rest (enforced tenant_id + TTL filters)
│   ├── jina.adapter.ts                # Embeddings & Rerank client with AbortController timeouts
│   ├── llm.adapter.ts                # Chat completions with automatic 429 model fallback
│   └── logger.ts                      # Structured Pino NDJSON logger + OTel trace_id/span_id
├── data/
│   └── sample-corpus.md               # Bundled technical spec (prose + table + code + mermaid)
├── bench/
│   ├── local-benchmark.ts             # Suite A: pure chunker/auditor micro-benchmark
│   └── stress.ts                      # Suite B: stepped virtual-user stress test (mocked upstreams, no LLM)
└── eval/
    ├── gold-set.json                  # 5-case regression suite (4 answerable + 1 unanswerable)
    └── run-eval.ts                    # Precision, recall, citation, and no-answer evaluator
```

---

## 4. Provider Selection Matrix & Architectural Trade-offs

| Layer | Selected Technology | Specs & Pricing (Dec 2026 — re-verify before release) | Rationale & Documented Trade-offs |
| :--- | :--- | :--- | :--- |
| **Runtime & Host** | Next.js 16 (TypeScript) on Vercel Hobby | Node.js serverless, 1–2 GB RAM, 4.5 MB payload cap, zero sleep delay | End-to-end TypeScript types, single repo/deploy, zero CORS overhead. *Trade-off:* Separate Rust/Python backends on free container hosts (e.g., Render) suffer 30–50 s cold spin-down wake times, degrading interactive user latency while $>95\%$ of request time is upstream network I/O. |
| **Vector DB** | Qdrant Cloud (Free Tier) | Rust SIMD HNSW, 1 GB RAM, 0.5 vCPU, built-in server-side `qdrant/bm25` + RRF | Single-call hybrid dense + sparse retrieval with tenant payload indexing (`is_tenant: true`). *Trade-off:* Free clusters suspend after 7 days idle—mitigated via a scheduled 6-hour GitHub Actions keep-alive & cleanup workflow. |
| **Embeddings** | Jina AI `jina-embeddings-v5-text-small` | 677M params, 32K context, 1024-d Matryoshka truncated to **512-d**, task adapters (`retrieval.passage` / `retrieval.query`), $\$0.05/\text{1M}$ tokens, free-tier limits ≈ 100 RPM / 100K TPM at time of writing (confirm in the Jina dashboard) | 512-d Matryoshka truncation halves Qdrant RAM consumption versus the native 1024-d output; retrieval quality at 512-d is validated by the bundled eval suite rather than assumed. Shares one API key (`JINA_API_KEY`) with the reranker. |
| **Reranker** | Jina AI `jina-reranker-v3.5` | 0.6B listwise hybrid-attention, 131K context, $\$0.05/\text{1M}$ input tokens, free-tier limits ≈ 100 RPM / 100K TPM at time of writing (confirm in the Jina dashboard) | Scores all 20 candidates simultaneously in a single forward pass; excels on Markdown tables and code snippets. Free-tier *tokens per minute*, not requests per minute, is the binding limit (see §6). |
| **LLM Inference** | GroqCloud (Ordered Fallback Chain) | `openai/gpt-oss-20b` ($\$0.17 / \$0.36$ per 1M) $\rightarrow$ `openai/gpt-oss-120b` ($\$0.33 / \$0.71$ per 1M) $\rightarrow$ `qwen/qwen3.8-27b` ($\$0.80 / \$4.00$ per 1M) | Sub-second TTFT. The adapter speaks the OpenAI-compatible chat-completions protocol, so `LLM_BASE_URL` can point at another provider if Groq is unavailable to a deployer. *Critical Trade-off:* Groq free-tier limits are enforced independently per model and change over time (read the Limits page in the Groq console and record observed values in README Remarks; confirm each model ID in the console before release). Ordered automatic failover (`LLM_MODEL_CHAIN`) protects active users from sudden `429` dead ends under burst usage. |
| **PDF Parser** | `unpdf` (UnJS) | Pure JS serverless `pdf.js` wrapper (zero native `canvas` dependencies) | Eliminates native binary crashes on Vercel serverless. *Trade-off:* Extracts embedded text layers only; scanned image-only PDFs return a deterministic `422` error (no OCR on free serverless). |
| **Observability** | OpenTelemetry (`@vercel/otel`) + Pino | OTLP-compatible tracing + NDJSON stdout logging | Standard instrumentation with zero vendor lock-in; automatically correlates `trace_id` / `span_id` into structured JSON logs. |

---

## 5. Failure Mode & Graceful Degradation Matrix

| Failure Scenario | Detection Mechanism | System Behavior | HTTP Status |
| :--- | :--- | :--- | :--- |
| Scanned/image-only PDF uploaded | Extracted non-whitespace chars $< 20$ | Reject immediately with clear message | `422` (`ERR_PDF_NO_TEXT_LAYER`) |
| Duplicate document re-uploaded | Deterministic `doc_id` + UUIDv5 point IDs | Idempotent overwrite; `deduplicated: true` reported | `201` |
| No relevant chunks in session | `candidates.length === 0` or $\max(s_i) < 0.25$ | Pre-LLM short-circuit (`llm_ms: 0`, `llm_cost_usd: 0`) | `200` (`grounded: false`) |
| Primary Groq model hits `429` / `503` | HTTP status check in `LlmAdapter` | Log `groq.rate_limited_fallback`, advance chain automatically | `200` (`fallback_triggered: true`) |
| All Groq fallback models exhausted | Chain exhausted | Return structured retry guidance with `retry_after_sec` | `429` (`ERR_RATE_LIMITED`) |
| Jina Reranker timeout ($>10\text{ s}$) | `AbortController` timeout | Fail fast with `ERR_UPSTREAM_PROVIDER` (never silently skip reranking) | `502` |
| Qdrant unreachable or suspended | Health check / connection timeout ($>6\text{ s}$) | Return `ERR_UPSTREAM_PROVIDER`, logged with `request_id` | `502` |
| Groq returns empty `content` (reasoning consumed the token budget) | Empty/whitespace completion check in `LlmAdapter` | Treated as a model failure; advance to next chain model | `200` (`fallback_triggered: true`) or `429` if exhausted |
| Provider failure after streaming has started | Stream error after first `token` event | Emit SSE `error` event; UI keeps the partial text marked incomplete (no mid-stream fallback) | stream `error` event |

---

## 6. Free-Tier Quota Budget (Design Assumptions)

All figures below are planning assumptions and must be re-checked in each provider console before release; observed values go into README Remarks.

| Resource | Budget Driver | Worst Case per Query | Consequence |
| :--- | :--- | :--- | :--- |
| Jina rerank tokens | Up to 20 candidates × ≤ 1,040 tokens | ≈ 20.8k tokens | At a 100K TPM budget ≈ 5 worst-case queries/min; typical queries (smaller chunks) use far less |
| Jina embed tokens | Ingest: whole document + breadcrumbs | ≈ 12.5k tokens for a 50,000-char doc | A few large ingests per minute |
| Groq requests | Per-model request limits shared by **all** users | 1 request per grounded query | A shared daily ceiling; UI degrades gracefully with `429` + `retry_after_sec` when the chain is exhausted |

Consequently the per-session query limiter is set to **6 req/min** (see `docs/04-security-and-isolation.md`).