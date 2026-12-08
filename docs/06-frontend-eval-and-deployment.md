> **Design specification.** This is the original design for the project. The shipped backend is Python 3.12 / FastAPI (managed with uv) on Vercel, so file names such as `*.ts`, `src/...`, Next.js route handlers, Zod and Pino map to their Python equivalents under `app/` (`pydantic`, `logging`, FastAPI routes). Groq is replaced by an OpenAI-compatible provider chain (OpenRouter). Sections that are not built yet are listed in the README under "Design vs. implementation". The as-built reference is [architecture](architecture.md), [chunking & retrieval](chunking-and-retrieval.md), [API](api.md) and [evaluation](evaluation.md).

# 06 — Frontend Workspace, Quality Evaluation & Deployment

## 1. Frontend Component Architecture & Minimalist UX Specification

Built with **Next.js 16 App Router**, **TypeScript**, and **Tailwind CSS** using a crisp, utilitarian dark technical-console aesthetic—zero decorative SVG flow-arrows, zero verbose helper paragraphs, **zero Sign In / Register controls**, and **zero countdown timers**.

> **Scope tiers:** items marked **[Stretch]** are optional polish, built only after the deployed core flow (paste/upload → hybrid retrieval → rerank → streamed cited answer → telemetry) is verified. Everything unmarked is core.

### 1.1 Global Window-Level Drag-and-Drop (`WindowDropOverlay`)
* File drag-and-drop listeners (`dragenter`, `dragover`, `dragleave`, `drop`) are attached at the **`window` level**, not restricted to a small upload box.
* Dragging a `.txt`, `.md`, or `.pdf` file anywhere over the browser viewport triggers a clean full-window translucent drop overlay (`Drop .txt, .md, or .pdf to index`).
* Dropping anywhere immediately validates extension + size ($\le 2\text{ MB}$) and dispatches `POST /api/ingest`.

### 1.2 Three-Zone Workspace Layout (Desktop) / Stacked Tabs (Mobile)

```text
WorkspaceShell (page.tsx)
├── WindowDropOverlay (global window drag-and-drop for .txt, .md, .pdf)
├── HeaderBar (single compact row)
│   ├── BrandTitle ("Minirag")
│   ├── StaticSessionNotice ("Session data auto-deletes after 1 hour.")
│   └── ResetButton ("Clear")
├── Zone 1 — Intake & Documents (Left Pane)
│   ├── CompactInputBox (Paste text / Click to browse — minimal copy, no verbose instructions)
│   ├── SampleDocBar ("helios-cache-spec.md" • [Preview] • [Index])
│   ├── OptionalDocumentPreview (collapsed by default; toggled via [Preview] on active/sample doc)
│   │   └── ModeSwitch ("Visual" | "Raw")
│   │       ├── VisualView (react-markdown w/ GFM tables + code blocks; rendered Mermaid SVG is [Stretch] — falls back to a code block)
│   │       └── RawView (monospace plain Markdown source)
│   └── ActiveDocumentsList (clickable doc selector + delete icon)
├── Zone 2 — On-Demand Chunk Inspector (Center Pane)
│   ├── ChunkSummaryHeader ("7 chunks · 900 tok target · 12% overlap")
│   └── ChunkRow[] (all collapsed by default — compact single-line rows)
│       ├── Left:  "#01  8e11a9c0…  [section / title truncated]"
│       ├── Right: "850 tok · 12% ovlp · [Preview]"
│       └── OnDemandChunkPreview (expands/opens ONLY when [Preview] is clicked; Raw text is core, the Visual tab is [Stretch])
│           └── ModeSwitch ("Visual" | "Raw")
│               ├── VisualView (rendered Markdown / GFM table / code / Mermaid diagram)
│               └── RawView (exact raw chunk text + overlap indicator)
└── Zone 3 — Query, Answer & Concise Telemetry (Right Pane)
    ├── AnswerPanel
    │   ├── GroundedAnswerCard (react-markdown w/ clickable [1], [2] pills; streams token-by-token, then swaps to the audited `done.answer`)
    │   ├── NoAnswerCallout (single concise line when grounded === false)
    │   └── ConfidencePill ("Confidence: 89%" — rendered only when retrieval returns chunks; low band shows "Low confidence — verify sources")
    ├── (no separate source list: citation badges point into the chunk inspector)
    ├── ConciseTelemetryBar (strictly 1–2 lines max — zero explanatory prose)
    │   ├── Line 1: "696ms (Embed 112 · Search 48 · Rerank 195 · LLM 340)"
    │   └── Line 2: "Est. $0.00033 · 3,472 tok · gpt-oss-20b"
    └── QueryInputBar (input box + send/abort button + compact starter chips)
```

### 1.3 Visual Rendering Standards (Markdown & Mermaid)
* **Markdown Rendering:** Use `react-markdown` + `remark-gfm` (strictly **without** `rehype-raw`) so headings, lists, blockquotes, and Markdown tables render cleanly and XSS-safely in both Document Preview and Chunk Preview.
* **Mermaid Diagrams (Stretch):** Fenced ```` ```mermaid ```` blocks render via `mermaid` (client-side SVG render with `securityLevel: "strict"`) in **Visual** mode and display exact syntax in **Raw** mode.
* **On-Demand Fetching:** Chunk rows for a selected document are fetched lazily via `GET /api/documents/[docId]/chunks` so initial page hydration stays fast and lightweight.

### 1.4 Frontend Reliability Rules
* **Clean Hydration & Error Resilience:** Initial page load invokes `GET /api/sample` and `GET /api/documents` with clean loading skeletons and single-line error states—zero unhandled promise rejections or browser console errors.
* **In-Flight Request Cancellation:** Submitting a new query aborts any pending previous `/api/query` fetch (and its SSE stream) via `AbortController`.
* **Streaming UX:** The UI consumes the SSE events from `docs/03-api-contract.md` §3.4.1: sources appear as soon as rerank completes, tokens stream into the answer, and the final audited answer replaces the streamed text on `done`. A stream that ends with `error` keeps the partial text, marked incomplete.
* **Interactive Citation Linking:** Inline `[n]` citations render as badges showing the chunk inspector's own number (`#04`); clicking one opens that chunk in the inspector, scrolls to it and applies a brief highlight ring. The answer zone does not repeat the source snippets.

### 1.5 Human-Centric & Responsible-AI Behaviors
* **Transparency:** every claim carries a clickable citation that opens the chunk in the inspector; the badge tooltip shows its section and rerank score.
* **Calibrated humility:** unanswerable queries get a plain no-answer message instead of a guess; borderline retrieval shows a low-confidence prompt to verify the sources. The confidence pill is a retrieval-relevance signal, not a correctness guarantee—the README states this.
* **Human in the loop:** the system takes no actions and has no tool access; it only returns evidence-linked text for a person to check.
* **Privacy by default:** documents are session-scoped and auto-deleted after 1 hour; raw documents and cookies are never logged.
* **Known limitations (documented):** reranker scores are not calibrated across domains; non-English and scanned-image PDFs are not supported.

---

## 2. Bundled Sample Document Blueprint (`src/data/sample-corpus.md`)

Title: **`Helios Distributed Cache — Engineering Spec v2.4`** ($\approx 7{,}500\text{--}9{,}000$ characters)  
Designed as a realistic technical onboarding document exercising every supported Markdown construct:
1. **Section 1 — Architecture & Cross-AZ Durability (`prose`):** Covers 3-way replication (`RF=3`), quorum write rule (`W=2, R=2`), and WAL flush interval.
2. **Section 2 — System Topology (`code` — `mermaid`):** A fenced `mermaid` flowchart illustrating Client $\rightarrow$ Router $\rightarrow$ Tier-1/Tier-2 shard nodes (verifying atomic diagram preservation and Visual/Raw rendering).
3. **Section 3 — Performance Benchmarks & Tier Specifications (`table`):** A multi-column Markdown table comparing `Tier-1`, `Tier-2`, and `Tier-3` nodes across p50/p99 read/write latency, RAM ceiling, and eviction policies (`LRU-K (K=2)` vs. `LFU-TinyLFU`).
4. **Section 4 — Consistent Hashing Implementation (`code` — `typescript`):** A realistic fenced TypeScript implementation of `ConsistentHashRing` defining `VIRTUAL_NODES_PER_SERVER = 150`, `FNV-1a 32-bit` hashing, and `rebalanceRange()` logic.
5. **Section 5 — Health Checks & Rebalancing Protocol (`prose`):** Explains the `500 ms` gossip heartbeat, `3`-miss failure detector threshold (`1.5 s`), and handoff into `rebalanceRange()`.

The sample must contain the literal phrases the gold set asserts (e.g., `RF = 3`, `W = 2`, `1.8 ms`, `LRU-K (K=2)`, `LFU-TinyLFU`, `VIRTUAL_NODES_PER_SERVER = 150`, `FNV-1a`, `500 ms`, `rebalanceRange`). Because chunks are section-bounded, it indexes to **7 chunks** (4 prose, 1 table, 2 code) totaling ≈ 1,230 tokens (measured with the estimator in `src/domain`).

---

## 3. Retrieval & Grounding Regression Suite (`src/eval/`)

### `src/eval/gold-set.json` Schema
```json
[
  {
    "id": "Q1",
    "type": "direct_prose",
    "query": "What replication factor and write quorum does Helios use for cross-AZ durability?",
    "expect_grounded": true,
    "expected_section_keywords": ["Durability"],
    "expected_fact_patterns": ["(RF|replication factor)[^.\\n]{0,20}\\b3\\b|3-way|three-way", "W\\s*=\\s*2|quorum of 2"]
  },
  {
    "id": "Q2",
    "type": "markdown_table",
    "query": "What is the p99 write latency and eviction policy for Tier-1 vs. Tier-2 nodes?",
    "expect_grounded": true,
    "expected_section_keywords": ["Tier Specifications"],
    "expected_fact_patterns": ["1\\.8\\s*ms", "LRU-K", "TinyLFU"]
  },
  {
    "id": "Q3",
    "type": "fenced_code",
    "query": "How many virtual nodes per physical server are assigned in ConsistentHashRing, and which hash function is used?",
    "expect_grounded": true,
    "expected_section_keywords": ["Consistent Hashing"],
    "expected_fact_patterns": ["150", "FNV-1a"]
  },
  {
    "id": "Q4",
    "type": "multi_chunk",
    "query": "How do the failure-detector heartbeat interval and ring rebalancing interact during a node outage?",
    "expect_grounded": true,
    "expected_section_keywords": ["Health Checks", "Consistent Hashing"],
    "expected_fact_patterns": ["500\\s*ms", "rebalanceRange"]
  },
  {
    "id": "Q5",
    "type": "unanswerable",
    "query": "What is the monthly enterprise pricing per terabyte for Helios Managed Cloud?",
    "expect_grounded": false,
    "expected_section_keywords": [],
    "expected_fact_patterns": []
  }
]
```

### Evaluation Metrics (`src/eval/run-eval.ts`)
1. **Retrieval Recall@5:** Across answerable queries (Q1–Q4), fraction of target sections present in the Top-5 reranked sources.
2. **Citation Precision:** Fraction of emitted inline `[n]` markers whose mapped source snippet matches a target section.
3. **No-Answer Guardrail Accuracy:** `100%` if Q5 returns `grounded: false` without fabricating pricing; `0%` otherwise.
4. **Overall Pass Rate:** Fraction of all 5 cases passing both grounding and factual assertions, printed as a structured Markdown summary for regression tracking. All patterns in `expected_fact_patterns` must match the answer text (AND semantics).
5. **Threshold Calibration:** `npm run eval -- --calibrate` prints the top rerank score per case and the gap between answerable and unanswerable cases, from which `RERANK_MIN_SCORE` is chosen and recorded in the README.

The harness drives the real HTTP API in JSON mode (sending a same-origin `Origin` header and a fresh session cookie).

---

## 4. Environment Configuration & Deployment Runbook

### `.env.example`
```env
# Vector Database (Qdrant Cloud)
QDRANT_URL=https://your-cluster-id.region.aws.cloud.qdrant.io:6333
QDRANT_API_KEY=your_qdrant_api_key
QDRANT_COLLECTION=minirag_chunks_v1

# Embeddings & Cross-Encoder Reranker (Jina AI)
JINA_API_KEY=your_jina_api_key
JINA_EMBED_MODEL=jina-embeddings-v5-text-small
JINA_RERANK_MODEL=jina-reranker-v3.5
# EMBED_DIM=512 is a code constant (src/domain/types.ts) shared with the Qdrant collection bootstrap — not configurable.

# LLM Inference (GroqCloud — ordered fallback chain)
LLM_API_KEY=your_groq_api_key
# Confirm exact model IDs in the Groq console before release.
LLM_MODEL_CHAIN=openai/gpt-oss-20b,openai/gpt-oss-120b,qwen/qwen3.8-27b
LLM_REASONING_EFFORT=low

# Security & Lifecycle
SESSION_SECRET=replace_with_32_byte_random_hex_string
CRON_SECRET=replace_with_32_byte_random_hex_string
SESSION_TTL_SECONDS=3600
# Provisional thresholds — calibrate with `npm run eval -- --calibrate`.
RERANK_MIN_SCORE=0.25
RERANK_KEEP_SCORE=0.20
RERANK_WARN_SCORE=0.50

# Optional OpenTelemetry OTLP Export
# OTEL_EXPORTER_OTLP_ENDPOINT=https://otlp-gateway.example.com
```

### Keep-Alive & TTL Purge Workflow (`.github/workflows/keep-alive.yml`)
```yaml
name: Session TTL Cleanup & Qdrant Keep-Alive
on:
  schedule:
    - cron: "0 */6 * * *"
  workflow_dispatch:

jobs:
  cleanup-and-ping:
    runs-on: ubuntu-latest
    steps:
      - name: Purge expired 1-hour session chunks
        run: |
          curl --fail -sS -X POST "${{ secrets.APP_BASE_URL }}/api/cron/cleanup" \
            -H "Authorization: Bearer ${{ secrets.CRON_SECRET }}"
      - name: Verify live health & Qdrant reachability
        run: |
          curl --fail -sS "${{ secrets.APP_BASE_URL }}/api/health"
```

> **Note:** GitHub disables scheduled workflows after 60 days without repository activity. `vercel.json` therefore also registers a daily Vercel Cron for `/api/cron/cleanup` (`GET`, auto-authenticated with `CRON_SECRET`), so Qdrant keep-alive does not depend on a single scheduler.

### CI Workflow (`.github/workflows/ci.yml`)
```yaml
name: CI
on: [push, pull_request]
jobs:
  verify:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-node@v4
        with: { node-version: 22, cache: npm }
      - run: npm ci
      - run: npm run typecheck
      - run: npm run lint
      - run: npm run test
      - run: npm run build
        env: # placeholder values only; no real secrets in CI
          QDRANT_URL: https://example.invalid
          QDRANT_API_KEY: ci
          JINA_API_KEY: ci
          LLM_API_KEY: ci
          SESSION_SECRET: ci-ci-ci-ci-ci-ci-ci-ci-ci-ci-ci-ci-ci-ci
          CRON_SECRET: ci-ci-ci-ci-ci-ci-ci-ci-ci-ci-ci-ci-ci-ci
```

### Container (`Dockerfile`)
Multi-stage build on `node:22-alpine` using Next.js `output: "standalone"`: `deps` (`npm ci`) → `build` (`npm run build`) → `runner` (non-root user, copies `.next/standalone` + `.next/static`, `EXPOSE 3000`, `CMD ["node", "server.js"]`). Secrets are passed at runtime via `--env-file`, never baked into the image.

```bash
docker build -t minirag .
docker run --rm -p 3000:3000 --env-file .env.local minirag
```

### Vercel Cron (`vercel.json`)
```json
{ "crons": [{ "path": "/api/cron/cleanup", "schedule": "0 4 * * *" }] }
```

### Production Deployment Steps (Vercel Hobby)
> Deploy early: the first Vercel deploy happens at milestone M2 (thin vertical slice), not at the end, so runtime, timeout, and environment issues surface on day one.

1. Push repository to GitHub (confirm `.env.local` is gitignored and `.env.example` is committed).
2. Import repository in Vercel and configure all variables from `.env.example` under **Project Settings $\rightarrow$ Environment Variables** (Production & Preview).
3. Add `APP_BASE_URL` and `CRON_SECRET` to GitHub Repository Secrets for the keep-alive workflow.
4. Run post-deploy smoke test: open live URL $\rightarrow$ verify zero console errors $\rightarrow$ test window-wide drag-and-drop & Sample Preview (Raw/Visual) $\rightarrow$ inspect collapsed chunk rows & per-chunk Preview $\rightarrow$ run table, code, and unanswerable queries $\rightarrow$ confirm inline citations & 1–2 line telemetry bar.