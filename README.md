# Minirag — Structure-Aware Hybrid Retrieval & Reranking Engine

> **Live App:** `[INSERT_VERCEL_LIVE_URL]`  
> **Author & Resume:** `[INSERT_NAME]` — `[INSERT_RESUME_LINK]`  
> **Design Specifications:** [`docs/`](./docs/) (6 modular architecture & API docs)  
> **Engineering Playbook:** [`AGENT.md`](./AGENT.md)

**Minirag** is a lightweight, structure-aware Retrieval-Augmented Generation (RAG) engine built with **Next.js 16 (TypeScript)**, **Qdrant Cloud** (Rust HNSW + server-side BM25), **Jina AI** (512-d Matryoshka embeddings + listwise cross-encoder reranking), and **Groq** (LPU inference with automatic model fallback).

---

## Key Capabilities

* **Structure-Aware Chunking:** Preserves Markdown headings, tables (row-boundary splits with automatic header re-injection and row overlap), and Markdown fenced code/Mermaid blocks (line-aligned overlap with automatic fence repair).
* **Hybrid Retrieval + Listwise Reranking:** Single-call Qdrant Hybrid Search (**Dense 512-d Cosine + Server-Side `qdrant/bm25` fused via RRF**) feeding Top-20 deduplicated candidates into **`jina-reranker-v3.5`** (Top-5).
* **Two-Layer Grounding & No-Answer Guardrail:** Pre-LLM reranker confidence gate ($\tau = 0.25$) short-circuits unanswerable queries at zero LLM cost, paired with XML-fenced prompt grounding and deterministic post-generation citation auditing (`[1]`, `[2]`).
* **Zero-Friction Isolated Workspaces:** Opens directly into a working session scoped via an `HttpOnly` HMAC-SHA256 signed cookie (`tenant_id`) with automatic **1-hour TTL expiry**—preventing cross-user data collisions without requiring signup.
* **Utilitarian Workspace UI:** Window-wide drag-and-drop (`.txt`, `.md`, `.pdf`), bundled technical sample document (`helios-cache-spec.md`) with optional **Raw | Visual** preview (GFM tables + Mermaid diagrams), on-demand Chunk Inspector (compact single-line rows with token count, overlap %, and per-chunk preview), and a concise 1–2 line latency/cost telemetry bar.
* **Streaming Answers:** Server-Sent Events stream Groq tokens as they arrive; the final server-audited answer replaces the stream so every inline `[n]` is verified against a real source.
* **Industry-Standard Observability & Capacity Profiling:** OpenTelemetry (`@vercel/otel` + `@opentelemetry/api`) tracing correlated with structured Pino NDJSON logging, Dec 2026 list-price micro-USD cost estimates, and a reproducible local non-LLM chunker benchmark.
* **Production Packaging:** Dockerfile for self-hosting, GitHub Actions CI (typecheck, lint, test, build), and a scheduled cleanup/keep-alive.

---

## System Architecture

```mermaid
flowchart LR
    U[User Browser\nWindow Drop / .txt .md .pdf / Sample Preview] -->|HttpOnly Signed Session| P[Next.js 16 proxy.ts\nHeaders & Session Guard]
    P --> API[Next.js Route Handlers\n/api/ingest, /api/query, /api/documents]
    API --> EXT[Extractor\nunpdf + Sanitizer]
    EXT --> CHK[Structure-Aware Chunker\n900 tok / 12% overlap\nProse + Tables + MD Code]
    CHK --> J_EMB[Jina v5-text-small\n512-d Matryoshka]
    J_EMB --> QDR[(Qdrant Cloud\nDense + qdrant/bm25\nRRF Fusion)]
    QDR -->|Top-20 Candidates| J_RR[Jina Reranker v3.5\nListwise Cross-Encoder]
    J_RR -->|Score < 0.25| NA[Graceful No-Answer\n0 LLM Cost]
    J_RR -->|Top-5 >= 0.25| GRQ[Groq LPU Inference\nFallback Chain]
    GRQ --> AUD[Citation Auditor\nVerify & Map Inline Citations]
    AUD --> U
```

### Architecture & Engineering Docs
1. [`docs/01-system-architecture.md`](./docs/01-system-architecture.md) — Separation of concerns, directory layout, provider trade-offs, failure modes
2. [`docs/02-chunking-and-retrieval-spec.md`](./docs/02-chunking-and-retrieval-spec.md) — Block parser state machine, Qdrant index config, hybrid retrieval & reranking
3. [`docs/03-api-contract.md`](./docs/03-api-contract.md) — Endpoint schemas, Zod contracts, request/response envelopes, error codes
4. [`docs/04-security-and-isolation.md`](./docs/04-security-and-isolation.md) — Signed session TTL, upload hardening, threat model, timeouts & XSS defense
5. [`docs/05-observability-and-benchmarking.md`](./docs/05-observability-and-benchmarking.md) — OpenTelemetry + Pino catalog, Dec 2026 list-price cost model, local non-LLM benchmark suite
6. [`docs/06-frontend-eval-and-deployment.md`](./docs/06-frontend-eval-and-deployment.md) — Minimalist UI workspace, on-demand chunk inspector, quality evaluation, Vercel deployment & keep-alive cron
7. [`AGENT.md`](./AGENT.md) — Engineering playbook and release verification gates

---

## Technical Configuration

### 1. Vector Database & Index Configuration (Qdrant Cloud)
* **Collection Name:** `minirag_chunks_v1`
* **Dense Vector (`dense`):** `512` dimensions, `Cosine` distance (Matryoshka-truncated `jina-embeddings-v5-text-small` to halve RAM footprint on Qdrant's 1 GB free tier).
* **Sparse Vector (`bm25`):** Server-side `qdrant/bm25` with `IDF` modifier.
* **Payload Indexes:** `tenant_id` (`keyword`, `is_tenant: true`), `expires_at` (`integer`), `doc_id` (`keyword`).
* **Upsert Strategy:** Deterministic UUIDv5 point IDs from `(tenant_id, doc_id, position)` for idempotent re-ingestion; batched (`64` points) with `wait: true` for immediate read-after-write consistency.

### 2. Chunking & Metadata Strategy
* **Chunk Target / Cap:** `900` tokens target / `1,000` tokens hard cap, `12%` overlap ($\approx 110$ tokens)—inside the common 800–1,200 token / 10–15% range. Chunks never cross heading boundaries, so short sections yield short chunks (the bundled sample indexes to 7 chunks).
* **Table Handling:** Atomic under cap; row-boundary splitting above cap with automatic header + separator row re-injection and row-level overlap.
* **Markdown Code & Mermaid Handling:** Atomic under cap; whole-line splitting above cap with `12–15%` line-aligned overlap and automatic closing/reopening code fences.
* **Breadcrumb Prepending:** `[Document: {title} | Section: {section} | Type: {content_type}]` prepended prior to embedding/reranking.
* **Stored Metadata:** `source`, `title`, `section`, `position`, `content_type`, `language`, `token_count`, `overlap_tokens`, `overlap_percent`, `prev_chunk_id`, `next_chunk_id`, `doc_id`, `tenant_id`, `expires_at`.

### 3. Retriever, Reranker & LLM Settings
* **Stage 1 (Qdrant Hybrid Recall):** Prefetch Top-30 Dense + Top-30 BM25 (filtered by `tenant_id` & `expires_at > now`) $\rightarrow$ RRF Fusion $\rightarrow$ Top-20 + MMR-style Jaccard diversity guard ($> 0.85$, applied client-side after fusion).
* **Stage 2 (Cross-Encoder Reranker):** `jina-reranker-v3.5` (`top_n` = `top_k`, default and max 5; provisional confidence gate $\tau = 0.25$, calibrated with `npm run eval -- --calibrate` and recorded below).
* **Stage 3 (LLM Inference):** Groq ordered fallback chain (`openai/gpt-oss-20b` $\rightarrow$ `openai/gpt-oss-120b` $\rightarrow$ `qwen/qwen3.8-27b`) at `temperature: 0.1` with automatic `429`/`503` failover, low reasoning effort, and SSE streaming.

---

## Human-Centric & Responsible AI

* **Transparent by construction:** every claim links to a visible source snippet with its section and rerank score.
* **Refuses instead of guessing:** low retrieval confidence short-circuits to a plain no-answer before the LLM is called; borderline confidence prompts the user to verify the sources.
* **A relevance signal, not a guarantee:** the confidence pill reflects reranker relevance, which is not calibrated across domains. The README eval reports how the threshold was chosen.
* **Human in the loop:** the system has no tool access and takes no actions; a person checks the cited evidence.
* **Privacy by default:** session-scoped documents auto-delete after 1 hour; raw documents and cookies are never logged.
* **Known limits:** scanned/image-only PDFs and non-text formats are rejected; non-English quality is unmeasured.

---

## Quick Start (Local Development)

### Prerequisites
* Node.js $\ge 20.x$
* API keys from [Qdrant Cloud](https://cloud.qdrant.io/), [Jina AI](https://jina.ai/), and [GroqCloud](https://console.groq.com/)

### Setup
```bash
git clone <YOUR_GITHUB_REPO_URL>
cd minirag
npm install
cp .env.example .env.local
# Fill in QDRANT_URL, QDRANT_API_KEY, JINA_API_KEY, GROQ_API_KEY, SESSION_SECRET, CRON_SECRET
npm run dev
```

Open `http://localhost:3000`. All secrets remain strictly server-side.

**Docker (self-hosted):**
```bash
docker build -t minirag .
docker run --rm -p 3000:3000 --env-file .env.local minirag
```

| Script | Purpose |
| :--- | :--- |
| `npm run typecheck` / `lint` / `test` / `build` | Quality gates (also run in CI) |
| `npm run eval` | 5-case gold-set evaluation (`-- --calibrate` prints rerank scores to tune the no-answer threshold) |
| `npm run bench` | Suite A — chunker/auditor micro-benchmark |
| `npm run bench:stress` | Suite B — stepped virtual-user stress test (non-LLM, mocked upstreams) |

---

## Retrieval & Grounding Evaluation

Run the automated 5-case regression suite against the bundled technical specification (`src/data/sample-corpus.md`):

```bash
npm run eval
npm run eval -- --calibrate   # print top rerank score per case to choose RERANK_MIN_SCORE
```

| # | Query Type | Question | Target Block | Expected Behavior | Result |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | Direct Prose | Replication factor & write quorum for cross-AZ durability | `Durability` (`prose`) | Grounded answer + `[1]` | *[Run after build]* |
| 2 | Markdown Table | Tier-1 vs. Tier-2 p99 write latency & eviction policy | `Tier Specs` (`table`) | Accurate cross-column readout | *[Run after build]* |
| 3 | Fenced Code | Virtual nodes per server & hash algorithm in `ConsistentHashRing` | `Consistent Hashing` (`code`) | Exact code extraction | *[Run after build]* |
| 4 | Multi-Chunk | Interaction between heartbeat interval & ring rebalancing | `Health Checks` + `Hashing` | Multi-citation (`[1][2]`) | *[Run after build]* |
| 5 | Unanswerable | Monthly Enterprise Managed Cloud pricing per TB | *None* | Graceful no-answer (`grounded: false`) | *[Run after build]* |

* **Retrieval Recall@5:** `[TBD post-run]`
* **Citation Precision:** `[TBD post-run]`
* **No-Answer Guardrail Accuracy:** `[TBD post-run]`

---

## Non-LLM Local Capacity & Latency Benchmark

To measure owned application throughput and latency independently of third-party LLM rate limits, run the local production benchmark suite. `bench` is the pure chunker micro-benchmark; `bench:stress` ramps virtual users against the production server with mocked upstreams and **no LLM calls**, and reports the user count at which latency or errors break the SLO:

```bash
npm run build
npm run bench                      # Suite A: chunker + auditor micro-benchmark
npm run bench:stress -- --users=1,5,10,25,50,100,200   # Suite B: user-scaling stress test
```

### Test Machine Specifications
* **CPU:** `[e.g., 8 Cores / 16 Threads — populated by script]`
* **RAM:** `[e.g., 16 GB — populated by script]`
* **OS / Runtime:** `[Node.js v22.x, Next.js 16 Production Build]`

### Observed Performance (Non-LLM)

| Benchmark Suite | Concurrency | Sustained RPS | p50 Latency | p95 Latency | p99 Latency | Peak Node RAM |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Suite A:** Pure Chunker + Auditor (50 KB mixed doc) | 1 (burst) | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` |
| **Suite B:** Stress test, mixed session, **mocked upstreams, no LLM** | ramp `[TBD]` users | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` |
| **Suite C *(stretch)*:** Live Jina Embed + Qdrant RRF + Jina Rerank (measures providers) | `c = 1` | — | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` |

* **Capacity knee (Suite B):** `[TBD]` concurrent users at p95 app-overhead ≤ 250 ms and 0% errors; limiting resource: `[TBD]`. Numbers are labelled *mocked upstream* because they measure the application layer only.
* **Capacity Bottleneck Analysis:** `[TBD post-run]` — written from the measured numbers. Hypothesis to confirm: free-tier concurrency is bounded by upstream quotas (Jina rerank tokens per minute, Groq per-model limits), not local compute.

---

## Remarks, Trade-offs & Future Scope

1. **Why All-in-One Next.js TypeScript (Instead of Separate Rust/Python Backend):** The telemetry bar shows where time goes: upstream network I/O (Jina + Qdrant + Groq) dominates query latency, while local chunking cost is reported separately in Suite A. Deploying a single Next.js app on Vercel eliminates CORS complexity and avoids the 30–50 s cold-start spin-down delays common on free-tier container hosts (e.g., Render).
2. **Groq Free-Tier Quota Mitigation (Dec 2026 Update):** Groq free-tier limits are enforced per model and change over time (observed values: `[fill from console]`). Because quotas are tracked independently per model, `GroqAdapter` implements an ordered fallback chain (`GROQ_MODEL_CHAIN`) that transparently fails over on HTTP `429`.
3. **Qdrant Free-Tier Inactivity Suspension:** Qdrant Cloud suspends free clusters after 7 days of inactivity. A scheduled GitHub Actions workflow pings `/api/health` and `/api/cron/cleanup` every 6 hours to purge expired 1-hour session data and keep the cluster warm.
4. **PDF Extraction Scope:** `unpdf` provides zero-native-dependency serverless extraction for text-based PDFs; scanned/image-only PDFs return a deterministic `422` error because free serverless runtimes cannot host heavy OCR pipelines reliably.
5. **Markdown Code Chunking vs. Full AST (Tree-sitter):** Fenced code blocks use deterministic line-aligned overlap (12–15%) with automatic fence repair rather than Tree-sitter WASM grammars to keep serverless cold starts lean. Very large classes ($>200$ lines) may lose enclosing class headers beyond the overlap window, and naive line heuristics do not parse multi-line string literals.
6. **In-Memory Rate Limiter:** The Phase 1 sliding-window limiter protects single serverless instances cleanly; migrating to Upstash Redis is recommended for strict cross-region rate limiting.
7. **Reranker Threshold Is Empirical:** `0.25` is a provisional default; the shipped value comes from `npm run eval -- --calibrate` on the gold set and may not transfer to other corpora.
8. **CSP Trade-off:** `'unsafe-inline'` is retained for Next.js bootstrap scripts; the primary XSS defense is that raw HTML is never rendered. Nonce-based CSP is a hardening step.
9. **Scheduler Redundancy:** GitHub disables scheduled workflows after 60 days of repo inactivity, so a daily Vercel Cron also calls the cleanup endpoint.
10. **Roadmap (not in this release):** Persistent user authentication (Sign In / Register), a relational document metadata store (Neon Postgres + Drizzle ORM), and persistent cross-session workspaces (reusing the existing `tenant_id` vector schema with zero re-indexing via the `TenantContext` seam).