# 07 — Roadmap: built, optional next, out of scope

## Built and live

| Capability | Status |
| :-- | :-- |
| Ephemeral signed 1 h session workspace with countdown | Built |
| `.txt` / `.md` / `.pdf` / paste ingest, structure-aware chunking | Built |
| Retrieval Stage 1: hybrid recall (dense + BM25, RRF top 20, near-duplicate guard) | Built |
| Retrieval Stage 2: Jina cross-encoder rerank | Built |
| Confidence gate, grounded prompt, citation auditor | Built |
| Streamed answers (SSE), three-zone UI, chunk inspector, Mermaid preview | Built |
| DeepSeek primary with free-chain fallback; 15 AI answers per session | Built |
| Structured JSON logs, log summary, daily smoke test, CI | Built |
| Gold-set evaluation | Built: 5 cases, results in [06](06-evaluation-and-deployment.md), a smoke test and not a benchmark |

## Optional next (not built)

| Item | Why |
| :-- | :-- |
| Shared Redis rate limiter | The in-memory limiter counts per instance |
| User-scaling stress test with mocked providers | Measure the app's own capacity apart from provider latency |
| Security headers and a nonce-based CSP | Hardening beyond "no raw HTML" |
| Fresh live evaluation with the DeepSeek model | The recorded run used the free models |

## Out of scope (decided)

- Accounts, login and registration, and durable storage beyond the 1 h session. The original design called this "Phase 2"; it will not be built, so the app stays a zero-signup, ephemeral workspace.
- OpenTelemetry tracing: dropped, because stage timings already show where time goes at this size.
