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

## First results (live deployment, 2026-12-08, free OpenRouter models)

See [`eval/results.md`](../eval/results.md): Recall@5 100%, citation precision 100% (8/8 markers), no-answer accuracy 100%, pass rate 100% (5/5), retrieval precision@5 45%. A second run on the final deployment gave the same percentages; the only difference was Q4's marker count (7 of 7 instead of 8 of 8 overall), which is expected LLM variance.

**Caveats.** Five cases and one run on free, non-deterministic models: a smoke test, not a benchmark. Retrieval precision is capped by the 7-chunk corpus (5 slots returned, 1–2 relevant sections per question). The facts the patterns look for were written into the sample on purpose, so this measures the pipeline end to end, not generalisation to unseen documents. I have not measured performance on large or messy real-world corpora.

## Threshold calibration

`--calibrate` indexes the sample, then records the top rerank score for the 5 gold questions plus 5 extra off-topic or near-topic probes (no LLM calls):

| Query | Should answer | Top rerank score |
| :-- | :-- | --: |
| Q1 replication / quorum | yes | 0.800 |
| Q2 tier table | yes | 0.677 |
| Q3 virtual nodes / hash | yes | 0.671 |
| Q4 heartbeat + rebalance | yes | 0.562 |
| Q5 enterprise pricing | no | -0.009 |
| P1 capital of France | no | -0.092 |
| P2 Kubernetes ingress | no | -0.062 |
| P3 who founded Helios | no | 0.012 |
| P4 mobile app price | no | -0.011 |
| P5 Helios vs Redis licence cost | no | 0.129 |

Weakest answerable 0.562, strongest unanswerable 0.129, gap 0.432, midpoint 0.346. `RERANK_MIN_SCORE` stays at **0.25**: it clears the strongest unanswerable probe by about 0.12 while leaving about 0.31 of headroom below the weakest answerable question, and the model's `INSUFFICIENT_EVIDENCE` reply catches borderline cases that pass the gate. Ten data points from one corpus is thin evidence; re-run `--calibrate` after changing the corpus or the reranker.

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
