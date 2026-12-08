# 05 — Observability, Logging & Non-LLM Capacity Benchmarking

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

## 3. Non-LLM Local Capacity & Latency Benchmark Harness (`src/bench/local-benchmark.ts`)

To empirically quantify how much traffic and resource load the owned application layer handles independently of third-party LLM rate limits, the project ships a reproducible benchmark runner executed against a local production build (`npm run build && npm run start`).

### 3.1 Mandatory Hardware & Resource Disclosure Header
Every benchmark run automatically collects and prints the exact host machine specifications so published throughput numbers remain reproducible and hardware-transparent:
* **CPU Model & Core Count:** `os.cpus()[0].model`, logical core count (`os.cpus().length`).
* **Total System RAM:** `(os.totalmem() / 1024 ** 3).toFixed(2) GB`.
* **Runtime:** `process.version` (Node.js), `os.platform()` / `os.release()`, Next.js production mode.
* **Memory Footprint:** Baseline RSS vs. Peak RSS & Heap Used (`process.memoryUsage()`).

### 3.2 Benchmark Suites (Suite A required; Suites B and C are stretch)

| Suite | Target Under Test | Synthetic Workload | Concurrency & Duration | Metrics Reported |
| :--- | :--- | :--- | :--- | :--- |
| **Suite A — Pure Domain Micro-Bench** | `StructureAwareChunker` + `CitationAuditor` | 10 KB mixed doc & 50 KB stress doc (prose + oversized 80-row table + oversized 250-line fenced code block) | 1,000 sequential iterations | Mean, p50, p95, p99 `ms`; docs/sec; Peak Heap MB |
| **Suite B — Non-LLM HTTP Ingestion Load Test** *(stretch)* | Local `POST /api/ingest` via `autocannon` with `BENCHMARK_MOCK_UPSTREAM=true` (local-only guard, disabled when `VERCEL=1`) | Isolates Next.js HTTP routing, HMAC cookie verification, Zod parsing, rate-limiter check, chunking, and JSON serialization | `c = 10, 25, 50` connections for `30 s` each | Sustained RPS, p50 / p95 / p99 `ms`, non-2xx error %, Peak Node RSS MB |
| **Suite C — Live Retrieval + Rerank (No LLM)** *(stretch)* | Live `Jina Embed` $\rightarrow$ `Qdrant Hybrid RRF` $\rightarrow$ `Jina Rerank` (bypassing Groq via local `BENCHMARK_SKIP_LLM=true`) | 10 queries against indexed sample corpus | `c = 1` (respecting Jina 100 RPM free tier) | Real network p50 / p95 for `embed_ms`, `retrieve_ms`, `rerank_ms`, `total_non_llm_ms` |

**Suite B isolation rules:** it runs only with `BENCHMARK_MOCK_UPSTREAM=true`, which disables the in-memory rate limiter and per-session document cap and is refused at boot when `VERCEL=1`. Each autocannon request omits the cookie, so every request mints a fresh session and exercises the real cookie-signing path without tripping the 5-document cap.

### 3.3 Concurrent User Capacity Calculation
From Suite B's sustained non-LLM RPS (at p95 $< 100\text{ ms}$ and $0\%$ error rate), interactive user capacity is estimated assuming an average user submits 1 request every $\bar{T}_{\text{think}} = 20\text{ s}$:

$$\text{Estimated Concurrent Users}_{\text{compute}} \approx \text{Sustained RPS} \times \bar{T}_{\text{think}}$$

Capacity reports contrast **Local Compute Ceiling** side-by-side against **Free-Tier Upstream Bottlenecks**:
* **Local Node.js Application Layer:** computed from the measured Suite B RPS and reported in the README; no figure is claimed before it is measured.
* **Jina Free Tier:** bound by tokens per minute, not requests. At the worst-case ≈ 20k rerank tokens per query, a 100K TPM budget supports ≈ 5 queries/min (typical queries use far fewer; confirm limits in the Jina dashboard).
* **Groq Free Tier:** limits are per model and vary by account (record the observed values from the console in README Remarks). The 3-model chain adds headroom, but all users share it, which is why the UI degrades gracefully on exhaustion—scaling here depends on provider tiers, not on rewriting the application server.