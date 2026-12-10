# 05 — Observability, uptime and alerts

Scope is deliberately small. The system is a thin orchestration layer over managed services (Vercel, Qdrant Cloud, Jina, an OpenAI-compatible LLM provider), so the useful questions are "which step was slow", "which provider failed" and "is it up", not capacity planning of our own cluster. The original, larger design is [05](design/05-observability-and-benchmarking.md).

## 1. Structured logs

Every log line is one JSON object (`app/infra/obs.py`): `time` (ms), `level`, `service`, `event`, `request_id` and the event's own fields. `request_id` is the same value as the `X-Request-Id` response header and the `request_id` in a query response body, so one id finds the request everywhere.

**Never logged:** cookies, API keys, the query text, document text, the raw session id. Fields whose key contains `secret`, `token`, `api_key`, `authorization`, `cookie` or `password` are masked. Tenants appear only as `tenant_hash` (first 12 hex characters of SHA-256 of the session id).

### Event catalogue

| Event | Level | Fields (besides `request_id`) |
| :-- | :-- | :-- |
| `request.completed` | info | `method`, `route`, `status`, `duration_ms` (all `/api/*` except `/api/health`) |
| `ingest.completed` | info | `tenant_hash`, `doc_id`, `source`, `char_count`, `chunk_count`, `block_breakdown`, `deduplicated`, `timing_ms`, `est_cost_usd` |
| `ingest.rejected` | warn | `error_code` |
| `query.completed` | info | `tenant_hash`, `grounded`, `model_used`, `fallback_triggered`, `reranker_enabled`, `retrieved_count`, `reranked_count`, `top_rerank_score` (null with the reranker off), `top_cosine`, `citations_repaired`, `timing_ms`, `tokens`, `est_cost_usd` |
| `query.short_circuited` | info | the `query.completed` fields plus `threshold` (answer refused before the LLM) |
| `llm.fallback` | warn | `failed_model`, `reason` (`rate_limited`, `server_error`, `network_error`, `empty_completion`), `http_status` |
| `upstream.error` | error | `provider`, `http_status`, `message` (truncated) |
| `security.rate_limit_exceeded` | warn | `route`, `retry_after_sec` |
| `cleanup.completed` | info | `cutoff_epoch`, `duration_ms`, `trigger` (`schedule` or `ingest`) |
| `quota.llm_exhausted` | warn | `llm_calls_used`, `llm_calls_limit`, `seconds_left` |

`timing_ms` keys are `embed`, `retrieve`, `rerank`, `llm`, `audit`, `total` for queries and `extract`, `chunk`, `embed`, `upsert`, `total` for ingests.

Differences from the design in 05: no `trace_id` or `span_id` (there is no tracing), `groq.rate_limited_fallback` became the provider-neutral `llm.fallback`, and `ingest.rejected` and `security.rate_limit_exceeded` carry no `tenant_hash` because they are raised before a tenant is resolved.

## 2. Reading and keeping the logs

Platform log retention on free tiers is short (check the current limit for your plan), so logs that are not saved are lost. Save an export of the app's logs to a file, then summarise it:

```bash
uv run python -m app.eval.log_summary saved-logs.ndjson     # or pipe the export on stdin
```

The summary prints answered vs refused counts, p50 / p90 / max per stage, how often the fallback model answered, models used, estimated cost, problem-event counts and the slowest requests. Lines that are not JSON are skipped. A useful sample size: 15–20 queries show the dominant stage; about 100 are needed before trusting p90 and rare spikes. A one-off batch of about 100 questions with the eval harness gives that in minutes.

## 3. Uptime and alerts

| Layer | Tool | Status |
| :-- | :-- | :-- |
| Liveness every 6 h plus session cleanup | `keep-alive.yml` calls `/api/cron/cleanup` and `/api/health`; a failed run emails the repo owner | Built, needs `CRON_SECRET` and `APP_URL` set |
| Real-question check, daily | `smoke-test.yml` runs `run_eval --smoke`: indexes the sample, asks one answerable and one unanswerable question (3 tries each), exit code 1 on failure; a failed run emails the repo owner | Built, needs `APP_URL` set |
| Frequent liveness ping | An external pinger (for example UptimeRobot or Better Stack free tier) on `/api/health` every 5 min with email alerts | Owner setup, no code |
| Log-based alerts (fallback rate, slowness) | Grafana Cloud or similar, fed by a log drain, with an email contact point | Optional, only worth it with real traffic |

The app sends no email itself.

A smoke-test failure with HTTP 429 means the free-tier LLM chain was rate-limited, which is a provider condition and not necessarily a regression. `llm.fallback` and `upstream.error` events show which models failed.

## 4. Dependency chain

| Dependency | Used for | If it fails |
| :-- | :-- | :-- |
| Vercel | Hosts the app | Site down |
| Qdrant Cloud | Vectors and tenancy | `/api/health` returns 503; queries and ingests fail with `ERR_UPSTREAM_PROVIDER` |
| Jina | Embeddings, rerank | Ingest and queries fail with `ERR_UPSTREAM_PROVIDER`; with the rerank switch off, queries still embed so they fail too |
| LLM provider chain | Answers | Falls back model by model; if all fail, `ERR_RATE_LIMITED` / `ERR_UPSTREAM_PROVIDER`; nothing crashes |

Our own scaling limits are the per-instance in-memory rate limiter and session state (see the README limitations). Region placement of the function relative to Qdrant and Jina is the main latency lever we control; the per-stage timings show whether search or embed time is inflated.

## 5. Not built

OpenTelemetry tracing is **dropped**: with four stages in one process, the per-stage timings already attribute latency, and a tracing backend would add a dependency and a destination without answering a new question at this scale. Revisit only if the system gains several services or real traffic.
