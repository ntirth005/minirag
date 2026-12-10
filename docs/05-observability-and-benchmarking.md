> **Design specification.** This is the original design for the project. The shipped backend is Python 3.12 / FastAPI (managed with uv) on Vercel, so file names such as `*.ts`, `src/...`, Next.js route handlers, Zod and Pino map to their Python equivalents under `app/` (`pydantic`, `logging`, FastAPI routes). Groq is replaced by an OpenAI-compatible provider chain (OpenRouter). Sections that are not built yet are listed in the README under "Design vs. implementation". The as-built reference is [architecture](architecture.md), [chunking & retrieval](chunking-and-retrieval.md), [API](api.md) and [evaluation](evaluation.md).

# 05 — Observability, Logging & Non-LLM Capacity Benchmarking

> **Status.** Section 1.2 (structured logs and the event catalogue) is built in Python as described in [observability.md](observability.md), with the differences listed there. Section 1.1 (OpenTelemetry tracing) was **dropped as unnecessary at this scale**. The capacity benchmark (section 3) is not built.

## 1. Industry-Standard Backend Observability (OpenTelemetry + Pino)

Rather than building a bespoke tracing or metrics framework, backend observability is implemented using **OpenTelemetry** (`@vercel/otel` + `@opentelemetry/api`) paired with **Pino** structured NDJSON logging (`src/infra/logger.ts`).

### 1.1 Distributed Tracing via Next.js `src/instrumentation.ts`
Next.js natively invokes `register()` in `src/instrumentation.ts` on server boot:
```typescript
import { registerOTel } from "@vercel/otel";

export function register() {
  registerOTel({ serviceName: "minirag" });
}
```
* Exports standard **OTLP** traces automatically to any compatible backend (Grafana Tempo, Honeycomb, Datadog, Jaeger, or Vercel OTel drains) via standard `OTEL_EXPORTER_OTLP_ENDPOINT` env vars with zero vendor lock-in.
* `IngestionService` and `QueryService` emit semantic child spans via `trace.getTracer("minirag")`:
  * `rag.ingest.extract`, `rag.ingest.chunk`, `rag.ingest.embed`, `rag.ingest.qdrant_upsert`
  * `rag.query.embed`, `rag.query.qdrant_hybrid`, `rag.query.jina_rerank`, `rag.query.groq_generate`, `rag.query.citation_audit`
* Each span attaches standard attributes (`rag.tenant_hash`, `rag.model`, `rag.chunk_count`, `rag.rerank_top_score`, `rag.tokens_in`, `rag.tokens_out`, `rag.est_cost_usd`).

### 1.2 Structured Logging (`src/infra/logger.ts`)
All server-side logging uses **Pino** emitting single-line **NDJSON** to `stdout`, automatically injecting the active OpenTelemetry `trace_id` and `span_id` (from `trace.getActiveSpan()?.spanContext()`) alongside `request_id` for unified log-trace correlation. `console.log` is prohibited in `src/app/api`, `src/services`, and `src/infra`.

### Redaction & Privacy Policy
* Pino `redact` explicitly masks `req.headers.authorization`, `req.headers.cookie`, `*.apiKey`, `*.secret`, and `*.token`.
* Raw session cookies and raw uploaded document bodies are **never** logged. Instead, logs carry `tenant_hash = SHA-256(tenant_id).slice(0, 12)` and `request_id`.

### Canonical Log Event Catalog

| Event Name | Level | Required Structured Fields |
| :--- | :--- | :--- |
| `ingest.completed` | `info` | `request_id`, `trace_id`, `tenant_hash`, `doc_id`, `source`, `char_count`, `chunk_count`, `block_breakdown`, `deduplicated`, `timing_ms`, `est_cost_usd` |
| `ingest.rejected` | `warn` | `request_id`, `trace_id`, `tenant_hash`, `error_code`, `source`, `size_bytes` |
| `query.completed` | `info` | `request_id`, `trace_id`, `tenant_hash`, `grounded`, `model_used`, `fallback_triggered`, `retrieved_count`, `reranked_count`, `top_rerank_score`, `citations_repaired`, `timing_ms`, `tokens`, `est_cost_usd` |
| `query.short_circuited` | `info` | `request_id`, `trace_id`, `tenant_hash`, `top_rerank_score`, `threshold`, `timing_ms`, `est_cost_usd` |
| `groq.rate_limited_fallback` | `warn` | `request_id`, `trace_id`, `failed_model`, `next_model`, `http_status`, `retry_after_sec` |
| `cleanup.completed` | `info` | `request_id`, `trace_id`, `cutoff_epoch`, `duration_ms` |
| `security.rate_limit_exceeded` | `warn` | `request_id`, `trace_id`, `route`, `tenant_hash`, `retry_after_sec` |
| `upstream.error` | `error` | `request_id`, `trace_id`, `provider`, `operation`, `http_status`, `duration_ms`, `message` |

### Sample Production Log Record
```json
{
  "level": "info",
  "time": 1765188900412,
  "service": "minirag",
  "event": "query.completed",
  "request_id": "6f2e8a10-4c91-4d2b-8a01-9f88a1c3d210",
  "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736",
  "span_id": "00f067aa0ba902b7",
  "tenant_hash": "c81e728d9d4c",
  "grounded": true,
  "model_used": "openai/gpt-oss-20b",
  "fallback_triggered": false,
  "retrieved_count": 5,
  "reranked_count": 5,
  "top_rerank_score": 0.892,
  "citations_repaired": 0,
  "timing_ms": {
    "embed": 112,
    "retrieve": 48,
    "rerank": 195,
    "llm": 340,
    "audit": 1,
    "total": 696
  },
  "tokens": {
    "embed": 18,
    "rerank": 2310,
    "llm_in": 1050,
    "llm_out": 94
  },
  "est_cost_usd": 0.000329
}
```

---

## 2. Per-Request Telemetry & Cost Model (`src/domain/telemetry/cost-estimator.ts`)

Every `/api/ingest` and `/api/query` response surfaces deterministic stage timing (measured via `performance.now()`) and micro-USD cost estimates directly to the compact frontend telemetry bar.

### Provider Pricing Table (December 2026 list prices — re-verify before release)

Rates live in one config map in `cost-estimator.ts` with a `PRICING_VERIFIED_ON` date constant; confirm them (and the exact Groq model IDs) against provider pricing pages before publishing.

| Provider / Model | Input Rate (per 1M tokens) | Output Rate (per 1M tokens) | Usage Source |
| :--- | :--- | :--- | :--- |
| `jina-embeddings-v5-text-small` | $\$0.05$ | — | Jina `usage.total_tokens` (fallback: local tokenizer) |
| `jina-reranker-v3.5` | $\$0.05$ | — | Jina `usage.total_tokens` (fallback: local tokenizer) |
| `openai/gpt-oss-20b` (Groq) | $\$0.17$ | $\$0.36$ | Groq `usage.prompt_tokens` / `completion_tokens` |
| `openai/gpt-oss-120b` (Groq) | $\$0.33$ | $\$0.71$ | Groq `usage.prompt_tokens` / `completion_tokens` |
| `qwen/qwen3.8-27b` (Groq) | $\$0.80$ | $\$4.00$ | Groq `usage.prompt_tokens` / `completion_tokens` |

### Cost Formula
$$\text{Cost}_{\text{USD}} = \frac{T_{\text{emb}} \cdot 0.05 + T_{\text{rerank}} \cdot 0.05 + T_{\text{in}} \cdot R_{\text{in}} + T_{\text{out}} \cdot R_{\text{out}}}{10^6}$$

*Example verification (matching `docs/03` sample response):*
$$\frac{18(0.05) + 2310(0.05) + 1050(0.17) + 94(0.36)}{10^6} = \$0.000001 + \$0.000116 + \$0.000212 = \$0.000329$$

---

## 3. Non-LLM Capacity & User-Scaling Stress Test (`src/bench/*`)

To empirically quantify how the owned application layer behaves as the number of concurrent users grows—independently of third-party LLM, embedding, and reranker rate limits—the project ships a reproducible benchmark and stress-test harness executed against a local production build (`npm run build && npm run start`).

### 3.1 Mandatory Hardware & Resource Disclosure Header
Every benchmark run automatically collects and prints the exact host machine specifications so published numbers remain reproducible and hardware-transparent:
* **CPU Model & Core Count:** `os.cpus()[0].model`, logical core count (`os.cpus().length`).
* **Total System RAM:** `(os.totalmem() / 1024 ** 3).toFixed(2) GB`.
* **Runtime:** `process.version` (Node.js), `os.platform()` / `os.release()`, Next.js production mode.
* **Run Mode Banner:** `MOCKED UPSTREAM — measures the application layer only` or `LIVE UPSTREAM (no LLM)`, printed on every report and copied into the README table so mocked numbers are never mistaken for end-to-end numbers.
* **Load-generator caveat:** the generator and the server share the same host, so both processes' CPU is reported.

### 3.2 Benchmark Suites (A and B required; C stretch)

| Suite | Target Under Test | Workload | Load Shape | Metrics Reported |
| :--- | :--- | :--- | :--- | :--- |
| **A — Pure Domain Micro-Bench** | `StructureAwareChunker` + `CitationAuditor` | 10 KB mixed doc & 50 KB stress doc (prose + oversized 80-row table + oversized 250-line fenced code block) | 1,000 sequential iterations | Mean, p50, p95, p99 `ms`; docs/sec; Peak Heap MB |
| **B — User-Scaling Stress Test (non-LLM)** | Whole Next.js app (proxy, cookie signing, Zod, rate-limit path, chunking, retrieval orchestration, citation/telemetry assembly) with **mocked upstreams** | Mixed virtual-user session (§3.3) | Stepped ramp of concurrent virtual users (§3.4) | Per-step users, RPS, p50/p95/p99, app-overhead p95, error %, server CPU %, peak RSS, event-loop lag; **capacity knee** (§3.5) |
| **C — Live Retrieval + Rerank (No LLM)** *(stretch)* | Live Jina Embed → Qdrant Hybrid RRF → Jina Rerank (Groq bypassed) | 10 queries against the indexed sample corpus | `c = 1` baseline, then a 1 → 2 → 3 virtual-user mini-ramp | Real network p50 / p95 for `embed_ms`, `retrieve_ms`, `rerank_ms`, `total_non_llm_ms`; first `429` step. Labelled as measuring **providers**, not the app |

### 3.3 Suite B Virtual-User Session
Each virtual user (VU) owns a cookie jar and loops through a realistic mixed session:
1. `GET /` (mints the signed session) → `POST /api/ingest` with the bundled sample (once per VU session).
2. Repeat until the step ends, picking by weight: **70%** `POST /api/query` (JSON mode, rotating the 5 starter queries), **15%** `GET /api/documents`, **10%** `GET /api/documents/[docId]/chunks`, **5%** re-ingest (idempotent upsert path).
3. Wait a configurable **think time** between requests.

Queries run with `BENCHMARK_SKIP_LLM=true`: the pipeline stops after rerank/gate and returns sources with `answer: ""`, `model_used: null`, `llm_ms: 0`. This mode exists only for benchmarking and is refused when `VERCEL=1`.

### 3.4 Load Shape, Mocked Upstreams & Isolation Rules
* **Stepped ramp:** `npm run bench:stress -- --users=1,5,10,25,50,100,200 --warmup=10 --measure=30 --think-ms=2000`. Each step runs a 10 s warm-up (discarded) then a 30 s measurement window. A final **saturation step** with `--think-ms=0` finds the maximum sustained RPS.
* **Mocked upstreams:** `BENCHMARK_MOCK_UPSTREAM=true` swaps Jina, Qdrant, and Groq for in-process mocks (`src/infra/mocks/*`) implementing the same port interfaces as the real adapters—including the mandatory `TenantContext` filter—and injecting **configurable async latency** (`MOCK_LATENCY_MS_EMBED / _QDRANT / _RERANK`, defaulting to the medians measured in Suite C, otherwise documented constants). This keeps the event loop waiting on I/O the way production does, so the test measures queueing and CPU rather than a trivially instant stub.
* **Guards:** the composition root (`src/infra/container.ts`) throws at boot if either benchmark flag is set while `VERCEL=1`; in mock mode the in-memory rate limiter and 5-document cap are disabled so the test measures capacity, not the limiter. A local-only `GET /api/bench/metrics` route (returns `404` unless mock mode is on) exposes event-loop-delay percentiles via `perf_hooks.monitorEventLoopDelay`.
* **Resource sampling:** `stress.ts` spawns the production server itself, then samples that PID's RSS and CPU % once per second (`ps -o rss=,pcpu= -p <pid>`; Linux/macOS).
* **Closed-loop caveat:** VUs wait for each response, so overload shows up as rising latency rather than dropped requests (coordinated omission). Latency is measured per request from send to full response, and the saturation step is reported separately for this reason.

### 3.5 Metrics, SLO & Capacity Knee
Per step the harness records:

| Column | Definition |
| :--- | :--- |
| Users | Concurrent virtual users in the step |
| Sustained RPS | Completed 2xx requests ÷ measurement seconds |
| p50 / p95 / p99 | End-to-end latency percentiles (ms) |
| App-overhead p95 | p95 of `total latency − injected mock latency` (isolates the app's own cost from simulated I/O) |
| Error % | Non-2xx or timed-out requests ÷ total |
| Server CPU % / Peak RSS | Sampled from the server PID |
| Event-loop lag p99 | From `/api/bench/metrics` |

A step **passes** when `error % = 0` and `app-overhead p95 ≤ SLO` (`--slo-p95-ms`, default `250`). The **capacity knee** is the highest user count whose step (and all lower steps) pass. The report also names the **limiting resource** at the first failing step: CPU-bound (server CPU ≈ 100% of one core), event-loop-bound (lag p99 > 100 ms), memory-bound (RSS growth), or error-bound.

### 3.6 Output
* Console Markdown table plus a machine-readable `bench-results/stress-<timestamp>.json` (git-ignored); the final table is copied into the README together with the hardware header and the run-mode banner.
* Optional `--think-ms` sensitivity: the report states the arrival rate each step offered, so readers can re-scale to their own think time.

### 3.7 Concurrent User Capacity Calculation
From the Suite B knee, interactive capacity is estimated for a human think time $\bar{T}_{\text{think}} = 20\text{ s}$ (a user submits one request every ~20 s):

$$\text{Estimated Interactive Users}_{\text{compute}} \approx \text{Sustained RPS}_{\text{at knee}} \times \bar{T}_{\text{think}}$$

Because the stress test accelerates think time (default 2 s), this conversion is applied to the **sustained RPS**, not to the VU count. Capacity reports contrast the **Local Compute Ceiling** with the **Free-Tier Upstream Bottlenecks**:
* **Local Node.js Application Layer:** computed from the measured Suite B knee and reported in the README; no figure is claimed before it is measured.
* **Jina Free Tier:** bound by tokens per minute, not requests. At the worst-case ≈ 20k rerank tokens per query, a 100K TPM budget supports ≈ 5 queries/min (typical queries use far fewer; confirm limits in the Jina dashboard). Suite C's mini-ramp shows the first user count that hits `429`.
* **Groq Free Tier:** limits are per model and vary by account (record observed values from the console in README Remarks). The 3-model chain adds headroom, but all users share it, which is why the UI degrades gracefully on exhaustion—scaling here depends on provider tiers, not on rewriting the application server.
