# 06 — Evaluation and deployment

## Evaluation

## Gold set

`app/eval/gold_set.json` holds 5 questions over the bundled Helios sample ([`app/data/sample-corpus.md`](../app/data/sample-corpus.md)), one per capability:

| ID | Type | Tests |
| :-- | :-- | :-- |
| Q1 | direct prose | replication factor and write quorum from running text |
| Q2 | markdown table | values for two tiers from a table |
| Q3 | fenced code | a constant and a hash function from a TypeScript block |
| Q4 | multi-chunk | combining a prose section with a code identifier |
| Q5 | unanswerable | pricing that the document does not contain; must be refused |

Each answerable case lists `expected_section_keywords` (which sections must appear in the sources) and `expected_fact_patterns` (regexes that must **all** match the answer).

## Running it

```bash
uv run python -m app.eval.run_eval                                  # in-process app, real providers
uv run python -m app.eval.run_eval --url https://minirag-sand.vercel.app   # a deployment over HTTP
uv run python -m app.eval.run_eval --calibrate                      # retrieval only, no LLM
uv run python -m app.eval.run_eval --out eval/results.md            # also write the report
```

The harness indexes the sample in a fresh session and queries the real API in JSON mode, so it exercises exactly what a user does.

## Metrics

| Metric | Definition |
| :-- | :-- |
| Recall@5 | Fraction of expected target sections present in the top-5 reranked sources, over answerable cases |
| Retrieval precision@5 | Fraction of top-5 sources that come from a target section |
| Citation precision | Fraction of inline `[n]` markers whose source is from a target section |
| No-answer accuracy | The unanswerable case returns `grounded: false` |
| Pass rate | Answerable: grounded and every fact pattern matches. Unanswerable: refused. |

Scoring logic is pure code in `app/eval/metrics.py` with unit tests.

## Results (live deployment, 2026-12-11, DeepSeek)

See [`eval/results.md`](../eval/results.md): Recall@5 100%, citation precision 100% (9/9 markers), no-answer accuracy 100%, pass rate 100% (5/5), retrieval precision@5 50%, answerable latency 1.3-1.6 s. A second run gave identical metrics and retrieval scores. The earlier run on the free OpenRouter models (2026-12-08, before merging, 7 chunks) also passed 5 of 5 with precision@5 45%.

**Caveats.** Five cases and two runs: a smoke test, not a benchmark. Retrieval precision is capped by the 2-chunk corpus (1-2 relevant sections per question, up to 5 slots). The facts the patterns look for were written into the sample on purpose, so this measures the pipeline end to end, not generalisation to unseen documents. I have not measured performance on large or messy real-world corpora.

## Threshold calibration

`--calibrate` indexes the sample, then records the top rerank score for the 5 gold questions plus 5 extra off-topic or near-topic probes (no LLM calls):

| Query | Should answer | Top rerank score |
| :-- | :-- | --: |
| Q1 replication / quorum | yes | 0.729 |
| Q2 tier table | yes | 0.567 |
| Q3 virtual nodes / hash | yes | 0.582 |
| Q4 heartbeat + rebalance | yes | 0.611 |
| Q5 enterprise pricing | no | 0.022 |
| P1 capital of France | no | -0.158 |
| P2 Kubernetes ingress | no | -0.189 |
| P3 who founded Helios | no | 0.090 |
| P4 mobile app price | no | 0.018 |
| P5 Helios vs Redis licence cost | no | 0.154 |

Weakest answerable 0.567, strongest unanswerable 0.154, gap 0.413, midpoint 0.361 (re-run on 2026-12-11 after the chunking change). `RERANK_MIN_SCORE` stays at **0.25**: it clears the strongest unanswerable probe by about 0.10 while leaving about 0.32 of headroom below the weakest answerable question, and the model's `INSUFFICIENT_EVIDENCE` reply catches borderline cases that pass the gate. Ten data points from one corpus is thin evidence; re-run `--calibrate` after changing the corpus or the reranker.

## Unit and integration tests

`uv run pytest` runs 141 tests with no network: chunking (header re-injection, fence repair, overlap, heading breadcrumbs), citation audit, prompt escaping, diversity guard, cost estimator, session signing, rate limiter, upload validation (including a hand-built PDF), the LLM fallback chain (including streaming), the services against fake providers, the API envelope, the SSE event order, and a path-probing test that only `/` and `/api/*` are reachable.

## Deployment

| Piece | How |
| :-- | :-- |
| Hosting | Vercel runs `app/main.py` as a Python function (`vercel.json`: 60 s limit). A push to `main` deploys to production through the Vercel Git integration. The same code runs in Docker (`Dockerfile`). |
| Configuration | Environment variables from [`.env.example`](../.env.example): Qdrant, Jina, LLM chain, optional DeepSeek key, `SESSION_SECRET`, `CRON_SECRET`, chunk and gate settings. Secrets are never sent to the browser. |
| CI | `.github/workflows/ci.yml`: `uv sync --frozen`, ruff check and format, strict mypy, pytest, Docker build |
| Cleanup | Vercel Cron `0 4 * * *` and `keep-alive.yml` (every 6 hours) call `/api/cron/cleanup` with `CRON_SECRET`; the ingest path also sweeps at most every 10 minutes per instance |
| Smoke test | `smoke-test.yml` (daily): index the sample, ask one answerable and one unanswerable question |
| Local | `uv sync`, copy `.env.example` to `.env`, `uv run uvicorn app.main:app --reload` |
