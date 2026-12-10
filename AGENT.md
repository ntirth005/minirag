# AGENT.md — Minirag Engineering Playbook

Rules for any engineer or coding agent working in this repository. Read the [README](README.md) and [docs/](docs/) first; if code and docs disagree, fix the docs in the same commit.

## 1. Scope

**In scope:** paste or upload (`.txt`, `.md`, `.pdf`) → structure-aware chunking → Qdrant hybrid search → Jina rerank → cited LLM answer with a graceful no-answer → timing / token / cost telemetry → gold-set evaluation.

**Out of scope (decided, will not be built):** accounts, login and registration, and durable storage beyond the 1-hour session. **Designed in docs/design/01–06 but not built yet** (never half-built in the UI; see the README status table and section 7): stress-test harness, security headers. OpenTelemetry tracing is **dropped** (see [docs/05-observability.md](docs/05-observability.md) section 5).

1. **README claims must match shipped code.** Never document a feature, number or limit that has not been built or measured. Unmeasured values stay explicit (`[TBD]`) until a real run fills them.
2. **Uploads stay on the allowlist:** pasted text, `.txt`, `.md`, `.pdf`. No other file types, no OCR.
3. **No native or heavy dependencies** in the serverless bundle (the PDF path uses pure-Python `pypdf`).
4. **UI rules:** edit the source files under `app/web` (one JS file per concern, keep each short); `app/page.py` assembles them into one page. Do not add a static-file route: only `/` and `/api/*` may be reachable (`tests/test_exposure.py`). Insert user or model text with `textContent` or DOM nodes only, never `innerHTML`.
5. The UI header shows a session countdown (`GET /api/session`) and the AI-answer count; data auto-deletes after 1 hour.

## 2. Architecture rules

```text
app/main.py ──▶ app/services ──▶ app/domain   (pure)
                              └▶ app/infra    (providers, security)
```

- `app/domain/` is pure Python: no `fetch`/HTTP, no `os.environ`, no file I/O, no SDK or framework imports. Every algorithm there must be unit-testable offline.
- `app/main.py` and `app/api/` are thin: validate, check `Origin` and rate limits, call a service, return the canonical error envelope ([docs/03-api-contract.md](docs/03-api-contract.md)).
- `app/infra/qdrant_store.py` enforces tenancy: every read, scroll and delete takes a `TenantContext` and applies `tenant_id` **and** `expires_at > now` itself.
- Secrets are read only through `app/config.py` and never reach the browser. Do not log secrets, cookies or document text.
- Use `logging`, not `print`, in `app/` (ruff enforces this; only the eval CLIs may print). Emit events with `log_event` (`app/infra/obs.py`) using names and fields from the catalogue in [docs/05-observability.md](docs/05-observability.md); never log cookies, keys, query text or document text, and identify tenants only by `tenant_hash`. Adding or renaming an event means updating that catalogue and `tests/test_observability.py`.

## 3. Invariants (change only with tests and doc updates)

1. **Chunking:** 900-token target and 1,200-token hard cap that includes the overlap (`CHUNK_TARGET_TOKENS`, `CHUNK_HARD_CAP_TOKENS`; cap at least target + 100), blocks of one section merged up to the target (small final block may stretch to the cap), then chunks under `CHUNK_MIN_TOKENS` (600) merged with a neighbour across headings (`section` lists every section joined with " | "), ~6% overlap per side (~12% total, no padded floor) borrowed from each neighbour across sections and kept inside the cap, in-section overlap for split sections, header re-injection for split tables, fence repair for split code, atomic mermaid. Overlap is part of the chunk text and is only drawn dotted in the UI. Domain code takes limits as a `ChunkLimits` argument; it never reads the environment.
2. **Retrieval:** one Qdrant `query_points` call: dense (512-d, `EMBED_DIM` constant) + server-side `qdrant/bm25`, RRF to the top 20, Jaccard (> 0.85) near-duplicate guard, then `jina-reranker-v3.5` with `top_n = top_k` (max 5).
3. **No-answer gate:** best rerank score below `RERANK_MIN_SCORE` (0.25) returns a no-answer **before** the LLM is called; an empty index returns `no_documents` ("No document is attached or indexed yet") with no rerank call. Re-run `--calibrate` whenever the corpus, reranker or threshold changes.
4. **Prompt safety:** sources are XML-fenced, delimiter text inside chunks is escaped, the model is told to treat sources as data, and every answer goes through the citation auditor.
5. **LLM client:** OpenAI-compatible. DeepSeek (`deepseek-flash`) is primary when its key is set, then the ordered `LLM_MODEL_CHAIN` on 429 / 5xx / network error / empty completion. 15 AI answers per session (`LLM_CALLS_PER_SESSION`), checked after the gate. Confirm model ids and limits in the provider console before relying on them.
6. **Security:** HMAC-signed `HttpOnly` session cookie verified with `hmac.compare_digest`; `Origin` check on mutations; upload checks (extension, size, UTF-8, `%PDF-` magic bytes); UI renders untrusted text with `textContent`, never `innerHTML`.
7. **Pricing:** list prices live in one map in `app/domain/telemetry/cost.py` with a verification date; re-verify before release.

## 4. Quality gate (every commit)

```bash
unset PYTHONPATH            # a stray ROS PYTHONPATH breaks pytest in some shells
uv run ruff check .
uv run ruff format --check .
uv run mypy                 # strict
uv run pytest
```

CI runs the same commands plus `docker build`. When dependencies change, regenerate `requirements.txt` (`uv export --no-dev --no-hashes --no-emit-project -o requirements.txt`) because Vercel installs from it.

## 5. Commits

Conventional Commits (`feat(scope): …`, `fix(scope): …`, `docs: …`, `refactor!: …`) with a body that explains **why**, one focused change per commit. Do not add co-author or "generated by" trailers.

## 6. Release checklist

- [ ] Live URL loads, sample works end to end, no console errors, unanswerable question is refused
- [ ] `uv run python -m app.eval.run_eval --url <live>` re-run; numbers in README and `eval/results.md` match
- [ ] Provider limits and prices re-checked (DeepSeek and Jina); `DEEPSEEK_API_KEY` set in Vercel; README remarks updated
- [ ] CI green; `docker build` succeeds
- [ ] GitHub repo `CRON_SECRET` secret and `APP_URL` variable set; keep-alive workflow run once
- [ ] README has the author name and resume link filled in, all doc links resolve
- [ ] Repository is public and contains no secrets (`.env` is untracked)

## 7. Session handoff (state as of 2026-12-10)

**Live:** https://minirag-sand.vercel.app (Vercel, FastAPI). Pushed and deployed up to `27b423e` (DeepSeek, quota, countdown); the no-document message (`0ebec90`) and the docs restructure are local and not pushed until the owner says push. The Vercel project is connected to this GitHub repo (Git integration, production branch `main`), so every push to `main` deploys to production by itself. Previews would need the 16 environment variables copied to Vercel's Preview environment (they are Production-only today). CI green, tag `v1` marks the pre-UI-upgrade baseline. 141 tests pass; ruff and mypy strict are clean.

**Done:** hybrid retrieval + Jina cross-encoder rerank, no-answer gate, citation auditor, SSE streaming (`Accept: text/event-stream` on `POST /api/query`), three-zone UI (answer citations are badges showing the chunk inspector's own `#NN` number and open that chunk; no repeated source cards; collapsible/resizable, layout in `localStorage["minirag.layout"]`), Markdown/Mermaid preview, exposure lockdown, original design kept in `docs/design/`, as-built docs numbered `docs/01`–`07`. Live eval: Recall@5 100%, citation precision 100%, no-answer accuracy 100%, 5/5 pass, retrieval precision@5 45%.

**Owner to do (not Claude):** add `DEEPSEEK_API_KEY` to Vercel Production variables and redeploy; fill `[INSERT_NAME]` / `[INSERT_RESUME_LINK]` in the README; add the external 5-minute pinger on `/api/health` with email alerts (the GitHub `CRON_SECRET` secret and `APP_URL` variable are set and keep-alive passed); make the repo public (only when told: `gh repo edit --visibility public --accept-visibility-change-consequences`).

**Observability plan (decided 2026-12-08, built):** structured JSON logs with the event catalogue, `python -m app.eval.log_summary` for saved logs, `keep-alive.yml` (6-hourly liveness) and `smoke-test.yml` (daily real-question check). No tracing, no app-sent email. The app is a thin layer over managed providers, so the goal is to see which stage or provider is slow or failing, not to size our own cluster. Owner setup still open: external 5-minute pinger on `/api/health` with email alerts; Grafana log alerts only if real traffic appears.

**LLM and session limits (built and deployed 2026-12-10):** DeepSeek (`deepseek-flash`, thinking off) is the primary LLM when `DEEPSEEK_API_KEY` is set; the free OpenRouter chain is the fallback. `DEEPSEEK_API_KEY` must also be added to Vercel's Production environment variables. Each session gets `LLM_CALLS_PER_SESSION` (15) AI answers, counted in a Qdrant counter point (holds across instances, survives Clear, error `ERR_LLM_QUOTA`). A question refused by the 0.25 gate never reaches the LLM and is free. The header shows a session countdown plus the count (`GET /api/session`); the browser never sends a delete for an expired session, the server sweeps expired data (daily cron, 6-hourly Action, and at most every 10 min on the ingest path). Local check: a vague question without the document's subject ("default replication factor") scored 0.24 and was refused by the gate; naming Helios scored 0.63 and DeepSeek answered.

**Pipeline is frozen:** retrieval and rerank follow [docs/02](docs/02-chunking-and-retrieval.md) strictly (hybrid RRF top 20 → Jaccard guard → Jina rerank → fixed thresholds 0.25 / 0.20 / 0.50 → gate → LLM). Do not propose neighbour expansion, smarter cut-offs, query rewriting, faithfulness checks or extractive fallbacks.

**Not built (ask which to start; no decision yet):**
- From docs/design/01–06 (see docs/07-roadmap.md): user-scaling stress test, security headers, benchmark-mode guard, shared Redis rate limiter.
- Optional: paid OpenRouter model for demo stability (free models rate-limit); the final short tail chunk can show a high overlap percentage (cosmetic).

**Declined by the owner, do not re-propose:** splitting commit 013c1ac with a force-push; a `/v1` URL alias.

**Working rules learned:**
- Debug locally, then make **one** commit per finished change; no tiny extra commits, no mixing debug fixes with UI upgrades. No co-author lines.
- A push to `main` deploys by itself. For a manual deploy use the **foreground** (`npx vercel deploy --prod --yes`); background deploys silently produced no deployment. Always verify the live URL afterwards (curl plus headless Chromium via `uvx --from playwright python`).
- Run `unset PYTHONPATH` before uv commands. Kill local servers by PID, never `pkill -f` with a pattern that matches your own shell.
- Do not let the Vercel CLI leave `.env*` additions in `.gitignore`.
- Answers on the free fallback chain take ~2–7 s; DeepSeek is primary. Both clients and the fallback are in `app/infra/llm.py`.
