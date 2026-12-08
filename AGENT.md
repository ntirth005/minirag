# AGENT.md — Minirag Engineering Playbook & Execution Rules

This file is the authoritative instruction set for any coding agent or engineer implementing **Minirag** (`minirag`). Always consult the modular design specifications in `docs/` before modifying code or contracts. If code and a spec disagree, fix the spec in the same commit.

---

## 1. Strict Phase 1 Scope Boundaries (DO NOT VIOLATE)

1. **No Authentication / No Login UI in Phase 1:** Do **NOT** render Sign In, Register, or Guest Mode buttons, modals, auth tables, or auth routes. User accounts are on the README roadmap only.
2. **Product-First Documentation & UI Tone:** Write all docs, UI copy, comments, and `README.md` as a real-world engineering system built for end users.
3. **Ephemeral 1-Hour Session Notice Only:** Show a static notice in the UI (*"Session data auto-deletes after 1 hour."*)—do **NOT** implement a live countdown timer.
4. **Strict Upload Allowlist:** Accept raw text/Markdown paste and `.txt`, `.md`, `.pdf` uploads only. Do **NOT** add upload handlers for standalone source files (`.py`, `.ts`, `.rs`, etc.), `.docx`, or image OCR. Code handling applies strictly to **Markdown fenced code blocks** (```` ```lang ... ``` ```` and `mermaid`).
5. **Minimalist UI Guardrails:**
   * Drag-and-drop listeners are attached at the **`window` level** (`WindowDropOverlay`), not confined to a small upload box.
   * Document Preview is optional/on-demand with **Raw | Visual** tabs (GFM tables). Mermaid rendering (`securityLevel: "strict"`) and per-chunk **Visual** preview are **[Stretch]**.
   * Chunk Inspector rows render **collapsed by default** on a single compact line (`#01  8e11a9c0…  [section]` left; `tokens · overlap% · [Preview]` right); `[Preview]` reveals the raw chunk text.
   * Telemetry bar stays **1–2 concise lines max** (latency breakdown, rough cost, tokens, model) plus a single `Confidence: XX%` pill—no decorative flow arrows or verbose helper copy.
6. **Zero Tree-sitter / Native Binaries:** Keep the serverless bundle pure TypeScript (`unpdf` for PDFs, deterministic block parser for Markdown). Never install `canvas`, `pdf-parse`, or `web-tree-sitter`.
7. **README Claims Must Match Shipped Code:** Never document a feature, number, or limit that has not been built or measured. Unmeasured values stay as explicit `[TBD]` until a real run fills them.

### Scope Tiers
* **Core (must ship):** paste/upload → structure-aware chunking → Qdrant hybrid search → Jina rerank → Groq streamed answer with audited inline citations → graceful no-answer → timing/token/cost line → 5-case eval with real numbers → README + `.env.example` → Dockerfile + CI → live Vercel URL.
* **[Stretch] (only after Core is deployed and verified):** Mermaid Visual rendering, per-chunk Visual preview tab, benchmark Suite C (live provider mini-ramp). Mark unshipped stretch items as such in the README rather than claiming them.

---

## 2. Architecture & Separation of Concerns Rules

Follow the unidirectional dependency rule strictly:

$$\text{src/app/api} \longrightarrow \text{src/services} \longrightarrow \text{src/domain} \ \& \ \text{src/infra}$$

* **`src/domain/` MUST remain 100% pure TypeScript:** Zero `fetch`, zero `process.env`, zero `fs`, zero Next.js/React/SDK imports. Every algorithm here must be directly unit-testable and benchmarkable.
* **`src/app/api/` MUST remain thin transport adapters:** Validate via Zod, check `Origin`/rate limits, delegate to `src/services/`, and format responses using the canonical error envelope from `docs/03-api-contract.md`.
* **`src/infra/qdrant.adapter.ts` MUST enforce tenant isolation structurally:** Every read, chunk-list, or delete call must require a `TenantContext` and unconditionally apply `tenant_id === tenant.tenantId` and `expires_at > now`.
* **Industry-Standard Observability:** Register OpenTelemetry in `src/instrumentation.ts` (`@vercel/otel`, service name `minirag`), emit child spans in `src/services/` via `@opentelemetry/api`, and log exclusively via Pino (`src/infra/logger.ts`) with `trace_id`/`span_id` correlation. **Never** use `console.log` in server code (`src/app/api`, `src/services`, `src/infra`).
* **No Secrets on Client:** Never prefix server secrets with `NEXT_PUBLIC_`. Validate all env vars at startup in `src/infra/env.ts` via Zod.

---

## 3. Non-Negotiable Implementation Invariants

1. **Chunking (`docs/02`):** Target `900` tokens (hard cap `1,000` on `display_text`), `12%` overlap **within a section only**, section-bounded chunks, breadcrumb prepending, header-preserving row-boundary splitting for overflowing Markdown tables, line-aligned overlap + fence repair for overflowing fenced code blocks, and exact `overlap_tokens` / `overlap_percent` metadata.
2. **Hybrid Search + Rerank (`docs/02`):** Single-call Qdrant `client.query()` prefetching Top-30 `dense` (`EMBED_DIM = 512` code constant, `jina-embeddings-v5-text-small`) + Top-30 `bm25` (`qdrant/bm25`) fused via `rrf` (Top-20) → client-side MMR-style Jaccard diversity guard (`> 0.85`) → `jina-reranker-v3.5` (`top_n = top_k`, max 5).
3. **Two-Layer No-Answer Gate (`docs/02`):** If `max(rerank_score) < RERANK_MIN_SCORE` (provisional `0.25`, calibrated via `npm run eval -- --calibrate`), short-circuit **before** calling Groq (`llm_ms: 0`, `llm_cost_usd: 0`, `grounded: false`). Otherwise enforce XML `<sources>` fencing and the `INSUFFICIENT_EVIDENCE` sentinel.
4. **Groq Fallback Chain (`docs/01` & `docs/05`):** Respect `LLM_MODEL_CHAIN` (default `openai/gpt-oss-20b,openai/gpt-oss-120b,qwen/qwen3.8-27b`; **confirm every ID in the Groq console before use**). On HTTP `429`/`503` or an empty completion, log `groq.rate_limited_fallback` and advance to the next model. Use low reasoning effort and exclude reasoning from `content`.
5. **Streaming (`docs/03` §3.4.1):** `POST /api/query` streams SSE when `Accept: text/event-stream`, otherwise returns JSON. The audited `done.answer` is authoritative; fallback is allowed only before the first token.
6. **Security (`docs/04`):** HMAC-SHA256 `mr_session` cookie verified via `crypto.timingSafeEqual`, PDF `%PDF-` magic-byte check, UTF-8 text validation, `Origin`/`Host` check on mutations, one shared per-request deadline with `AbortController` timeouts on all upstream calls, and `react-markdown` strictly **without** `rehype-raw`.
7. **Pricing (`docs/05`):** Rates live in one config map in `cost-estimator.ts` with a `PRICING_VERIFIED_ON` date. Dec 2026 list prices: Jina `$0.05/1M` (embed + rerank), Groq `gpt-oss-20b` (`$0.17/$0.36`), `gpt-oss-120b` (`$0.33/$0.71`), `qwen/qwen3.8-27b` (`$0.80/$4.00`). **Re-verify against provider pricing pages before release.**
8. **Provider Facts Are Verified, Not Assumed:** Before hardcoding, confirm each model ID and quota with one live call or the provider console, and record observed limits in README Remarks.

---

## 4. Ordered Implementation Milestones

Each milestone ends with the quality commands in §5 passing and **one focused commit** (Conventional Commits, e.g. `feat(domain): table splitter with header re-injection`). The history should read as the plan below.

| # | Milestone | Deliverables | Exit Check |
| :--- | :--- | :--- | :--- |
| **M0** | Design & Contracts | `README.md`, `AGENT.md`, `docs/01–06` | Docs consistent with each other |
| **M1** | Scaffold & Pure Domain | Next.js 16 + TS + Tailwind + Vitest; `.env.example`, `src/instrumentation.ts`, `src/infra/env.ts`, `src/infra/logger.ts`, `src/domain/*` (parser, prose/table/code splitters, tokenizer, prompt builder, auditor, cost estimator) | Unit tests: header re-injection, fence repair, overlap %, citation stripping |
| **M2** | **Thin Vertical Slice → first deploy** | `qdrant.adapter.ts` (bootstrap + hybrid query), `jina.adapter.ts`, `llm.adapter.ts` (fallback chain), `IngestionService`, `QueryService` (JSON mode), minimal UI (paste, query, answer + sources + telemetry line), `sample-corpus.md`, **deploy to Vercel** | Live URL answers a cited question on the sample; zero console errors |
| **M3** | Hardening & Full API | `src/proxy.ts`, session signer, rate limiter, sanitizer, `pdf-extractor.ts` (`unpdf`), `/api/documents`, `/api/documents/[docId]/chunks`, `DELETE`, `/api/sample`, `/api/health`, `/api/cron/cleanup`, **SSE streaming**, deadline budget | Contract tests against `docs/03`; tenant-isolation tests |
| **M4** | Workspace UI | `WindowDropOverlay`, optional Raw/Visual document preview, compact Chunk Inspector, streamed Answer/Citations with clickable `[n]`, 1–2 line Telemetry Bar, human-centric AI states (no-answer, low confidence) | Manual smoke test of every state in `docs/06` |
| **M5** | Evaluation & Benchmarks | `src/eval/gold-set.json`, `run-eval.ts` (+ `--calibrate`), `src/bench/local-benchmark.ts` (Suite A), `src/bench/stress.ts` + `src/infra/container.ts` + `src/infra/mocks/*` (Suite B user-scaling stress test, no LLM; `BENCHMARK_MOCK_UPSTREAM`/`BENCHMARK_SKIP_LLM` refused when `VERCEL=1`); Suite C stretch | Real Recall@5, Citation Precision, No-Answer score; calibrated `RERANK_MIN_SCORE`; stress-test capacity knee recorded |
| **M6** | Packaging & Release | `Dockerfile`, `.github/workflows/ci.yml` + `keep-alive.yml`, `vercel.json` cron, final README (real numbers, remarks), release gate (§6) | All §6 boxes checked |
| **S** | [Stretch] | Mermaid Visual rendering, per-chunk Visual tab, benchmark Suite C | Only after M6 |

---

## 5. Pre-Commit Quality Commands

Before marking any milestone complete, verify all checks pass cleanly:
```bash
unset PYTHONPATH            # some shells export a ROS PYTHONPATH that breaks pytest
uv run ruff check .         # lint (also forbids print() in app code)
uv run ruff format --check .
uv run mypy                 # strict type check of app/
uv run pytest               # domain, service, API and rate-limit tests
```

---

## 6. Release Verification Gate

Before publishing or sharing the repository and live URL, verify every item below:

- [ ] **Live Deployment:** Working public Vercel URL; first screen loads cleanly with zero browser console errors and zero broken links.
- [ ] **End-to-End Query Flow:** Upload/paste (or load sample) → Qdrant hybrid retrieval → Jina rerank → Groq streamed grounded answer with clickable inline `[1]`, `[2]` citations mapped to visible source snippets.
- [ ] **No-Answer & Limits Handling:** Unanswerable query returns a graceful no-answer without hallucination; Groq exhaustion shows a friendly retry message.
- [ ] **Telemetry & UI:** Timing breakdown and rough token/cost estimates render in the 1–2 line telemetry bar; API keys are strictly server-side; `.env.example` is committed.
- [ ] **Evaluation Suite:** `npm run eval` executed against the 5-case gold set; real Recall@5, Citation Precision, No-Answer score, and the calibrated threshold populated in `README.md`.
- [ ] **Capacity Benchmark:** `npm run bench` (Suite A) and `npm run bench:stress` (Suite B) executed; real host CPU/RAM specs, run-mode banner (*mocked upstream*), per-step table and the capacity knee populated; Suite C removed or marked stretch if unbuilt.
- [ ] **Packaging:** `docker build` succeeds; CI is green; keep-alive workflow and Vercel Cron configured.
- [ ] **Docs Honest & Consistent:** Every README claim matches shipped code; provider limits observed in consoles are recorded in Remarks; doc links resolve.
- [ ] **Public Repository & README:** Public GitHub repo (`minirag`) with architecture diagram, Qdrant index/collection config, chunking/retriever/reranker/provider settings, quick-start, Remarks/trade-offs, any cited templates, and author resume link.
