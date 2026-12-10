# 04 — Security and isolation

Every external byte (pasted text, uploads, queries, cookies and the retrieved chunks passed to the LLM) is treated as untrusted.

## Boundaries as built

| Boundary | Control | Where |
| :-- | :-- | :-- |
| Session identity | Signed cookie `mr_session = sid.iat.signature` (HMAC-SHA256), `HttpOnly`, `SameSite=Lax`, `Secure` on HTTPS, 1 h; the client never sends a tenant id | `app/infra/session.py` |
| Tenant isolation | `tenant_id` and `expires_at > now` are in the filter of every Qdrant search, scroll and delete, so another session's or an expired point is never returned | `app/infra/qdrant_store.py` |
| CSRF | `Origin` host must equal `Host` on `POST`/`DELETE` | `app/api/deps.py` |
| Abuse | Sliding-window limits per minute, per session and per IP: query 6 / 12, ingest 5 / 10 (in memory, so per serverless instance) | `app/api/deps.py` |
| LLM cost | 15 AI answers per session, counted in Qdrant so it holds across instances; refused questions are free | `app/services/query.py` |
| Uploads | 4 MB, 150,000 characters, 75 PDF pages; magic-byte check, NUL/BOM removal | `app/infra/sanitizer.py` |
| Prompt injection | Sources are XML-fenced, escaped and the system prompt says to treat them as data; the citation auditor strips markers that point to no source | `app/domain/citations/` |
| XSS | The UI never uses `innerHTML` for user content; Mermaid runs in strict mode | `app/web/js/` |
| Secrets | Server-side only; logs carry no cookies, keys or query text | `app/infra/obs.py` |
| Exposure | Only `/` and `/api/*` exist; docs, OpenAPI and static paths return a 404 envelope | `tests/test_exposure.py` |
| Cron | `/api/cron/cleanup` needs `Authorization: Bearer $CRON_SECRET`, compared in constant time | `app/main.py` |

## Known limits (not built)

- **Security headers** (CSP, `X-Frame-Options` and similar) are not set. The main XSS defence is that no raw HTML is rendered.
- **Benchmark-mode guard** does not exist because the mocked-upstream benchmark does not exist either.
- **Rate limiter** is per instance, so it is best effort; the hard backstops are the per-session LLM budget and provider quotas.

The original threat model is in [design/04](design/04-security-and-isolation.md).
