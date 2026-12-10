import hmac
import json
import logging
import time
import uuid
from collections.abc import Iterator
from pathlib import Path as FsPath
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Path, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import HTTPException, RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, StringConstraints, ValidationError

from app.api.deps import (
    ForbiddenOrigin,
    NotFound,
    RateLimited,
    Unauthorized,
    rate_limit,
    require_same_origin,
    resolve_tenant,
)
from app.api.errors import error_response, install_error_handlers
from app.config import get_settings
from app.container import get_container
from app.domain.types import TenantContext
from app.infra.errors import InputError, QuotaExceeded, UpstreamError
from app.infra.obs import configure_logging, log_event, request_id_var
from app.infra.sanitizer import MAX_FILE_BYTES, MAX_TEXT_CHARS, extract_upload
from app.page import render_page
from app.services.ingestion import MAX_ACTIVE_DOCS, IngestInput, IngestionService, title_from
from app.services.query import QueryService, Thresholds

log = logging.getLogger("minirag.api")

configure_logging()

ROOT = FsPath(__file__).parent
SAMPLE_QUERIES = [
    "What replication factor and write quorum does Helios use for cross-AZ durability?",
    "What is the p99 write latency and eviction policy for Tier-1 vs. Tier-2 nodes?",
    "How many virtual nodes per physical server are assigned in ConsistentHashRing, and which hash function is used?",
    "How do the failure-detector heartbeat interval and ring rebalancing interact during a node outage?",
    "What is the monthly enterprise pricing per terabyte for Helios Managed Cloud?",
]

# No auto-generated docs or schema, and no trailing-slash redirects: only the documented routes exist.
app = FastAPI(title="Minirag", docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)
install_error_handlers(app)


@app.middleware("http")
async def request_context(request: Request, call_next: Any) -> Response:
    request.state.request_id = str(uuid.uuid4())
    request_id_var.set(request.state.request_id)
    t0 = time.perf_counter()
    try:
        response: Response = await call_next(request)
    except Exception:  # handled by the generic handler; keep the middleware chain intact
        raise
    response.headers["X-Request-Id"] = request.state.request_id
    path = request.url.path
    if path.startswith("/api/") and path != "/api/health":  # health pings would drown the log
        log_event(
            log,
            logging.INFO,
            "request.completed",
            method=request.method,
            route=path,
            status=response.status_code,
            duration_ms=round((time.perf_counter() - t0) * 1000),
        )
    if request.url.path.startswith("/api/") and "cache-control" not in response.headers:
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(RateLimited)
async def _rate_limited(request: Request, exc: RateLimited) -> JSONResponse:
    log_event(
        log,
        logging.WARNING,
        "security.rate_limit_exceeded",
        route=request.url.path,
        retry_after_sec=exc.retry_after,
    )
    return error_response("ERR_RATE_LIMITED", str(exc), request, retry_after=exc.retry_after)


@app.exception_handler(HTTPException)
async def _http(request: Request, exc: HTTPException) -> JSONResponse:
    if isinstance(exc, ForbiddenOrigin):
        return error_response("ERR_FORBIDDEN_ORIGIN", str(exc.detail), request)
    if isinstance(exc, NotFound):
        return error_response("ERR_NOT_FOUND", str(exc.detail), request)
    if isinstance(exc, Unauthorized):
        return error_response("ERR_UNAUTHORIZED", str(exc.detail), request)
    return error_response(
        "ERR_INTERNAL" if exc.status_code >= 500 else "ERR_VALIDATION_FAILED", str(exc.detail), request
    )


class IngestBody(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)] | None = (
        None
    )
    source: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)] = (
        "pasted-text"
    )
    text: Annotated[str, Field(min_length=20, max_length=MAX_TEXT_CHARS)]


class QueryBody(BaseModel):
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=1000)]
    top_k: Annotated[int, Field(ge=1, le=5)] = 5
    rerank: bool = True
    doc_ids: list[Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{24}$")]] | None = Field(
        default=None, max_length=5
    )


Tenant = Annotated[TenantContext, Depends(resolve_tenant)]


@app.post(
    "/api/ingest", status_code=201, dependencies=[Depends(require_same_origin), Depends(rate_limit("ingest"))]
)
async def ingest(request: Request, tenant: Tenant) -> dict[str, Any]:
    """Index pasted text (application/json) or an uploaded .txt/.md/.pdf (multipart/form-data)."""
    ctype = request.headers.get("content-type", "")
    if ctype.startswith("multipart/form-data"):
        if int(request.headers.get("content-length") or 0) > MAX_FILE_BYTES + 64 * 1024:
            raise InputError(
                "ERR_PAYLOAD_TOO_LARGE", f"File exceeds the {MAX_FILE_BYTES // (1024 * 1024)} MB limit."
            )
        form = await request.form()
        upload = form.get("file")
        if upload is None or isinstance(upload, str):
            raise InputError("ERR_VALIDATION_FAILED", "Attach the document in a 'file' form field.")
        data = await upload.read(MAX_FILE_BYTES + 1)
        name, text = await run_in_threadpool(extract_upload, upload.filename or "upload", data)
        title = str(form.get("title") or "").strip()[:160] or None
        inp = IngestInput(name, text, title)
    else:
        try:
            body = IngestBody.model_validate(await request.json())
        except ValidationError as e:
            raise RequestValidationError(e.errors()) from e
        except ValueError as e:
            raise InputError("ERR_VALIDATION_FAILED", "Request body must be valid JSON.") from e
        inp = IngestInput(body.source, body.text, body.title)
    result = await run_in_threadpool(
        IngestionService(get_container(), get_settings().chunk_limits).ingest, tenant, inp
    )
    await run_in_threadpool(_purge_if_due)
    return result


_PURGE_EVERY_SECONDS = 600
_last_purge = 0.0


def _purge(trigger: str) -> dict[str, Any]:
    """Delete every expired point, for all sessions. Expired data is already invisible to queries (every
    search filters on expires_at); this reclaims the storage."""
    t0, now = time.perf_counter(), int(time.time())
    get_container().qdrant.purge_expired(now)
    duration_ms = round((time.perf_counter() - t0) * 1000)
    log_event(
        log, logging.INFO, "cleanup.completed", cutoff_epoch=now, duration_ms=duration_ms, trigger=trigger
    )
    return {"purged": True, "cutoff_epoch": now, "duration_ms": duration_ms}


def _purge_if_due() -> None:
    """Housekeeping on the ingest path, at most once per 10 minutes per instance, so expired data is
    removed within minutes whenever the app is in use, even between the scheduled sweeps."""
    global _last_purge
    if time.time() - _last_purge < _PURGE_EVERY_SECONDS:
        return
    _last_purge = time.time()
    try:
        _purge("ingest")
    except UpstreamError:
        log.warning("cleanup.failed", exc_info=True)


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@app.post(
    "/api/query",
    dependencies=[Depends(require_same_origin), Depends(rate_limit("query"))],
    response_model=None,
)
def query(body: QueryBody, tenant: Tenant, request: Request) -> Any:
    s = get_settings()
    svc = QueryService(
        get_container(),
        Thresholds(s.rerank_min_score, s.rerank_keep_score, s.rerank_warn_score),
        s.llm_calls_per_session,
    )
    if "text/event-stream" not in request.headers.get("accept", ""):
        return svc.query(tenant, body.query, body.top_k, body.doc_ids, body.rerank)

    request_id = request.state.request_id  # same id as the X-Request-Id header and the log lines

    def stream() -> Iterator[str]:
        try:
            for name, payload in svc.events(
                tenant, body.query, body.top_k, body.doc_ids, stream=True, rerank=body.rerank
            ):
                yield _sse(name, payload)
        except QuotaExceeded as e:
            log_event(
                log,
                logging.WARNING,
                "quota.llm_exhausted",
                llm_calls_used=e.used,
                llm_calls_limit=e.limit,
                seconds_left=e.seconds_left,
            )
            yield _sse(
                "error",
                {
                    "error": {
                        "code": "ERR_LLM_QUOTA",
                        "message": str(e),
                        "details": {"llm_calls_used": e.used, "llm_calls_limit": e.limit},
                        "request_id": request_id,
                    }
                },
            )
        except UpstreamError as e:
            busy = e.provider == "llm" and e.status == 429
            code = "ERR_RATE_LIMITED" if busy else "ERR_UPSTREAM_PROVIDER"
            msg = (
                "The language models are busy. Please retry shortly."
                if busy
                else "An upstream provider failed. Please retry."
            )
            log_event(
                log,
                logging.ERROR,
                "upstream.error",
                provider=e.provider,
                http_status=e.status,
                message=str(e)[:200],
            )
            yield _sse("error", {"error": {"code": code, "message": msg, "request_id": request_id}})
        except Exception:
            log.exception("query.stream_failed")
            yield _sse(
                "error",
                {"error": {"code": "ERR_INTERNAL", "message": "Unexpected error.", "request_id": request_id}},
            )

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no"},
    )


@app.get("/api/session")
def session_info(tenant: Tenant) -> dict[str, Any]:
    """Countdown and LLM budget for the header. The session lives in a signed cookie, so nothing is
    stored for it: the expiry is the cookie's issue time plus the TTL, and the same instant is written
    into every point stored for the session."""
    s = get_settings()
    try:
        used: int | None = get_container().qdrant.llm_calls_used(tenant)
    except UpstreamError:
        used = None
    return {
        "expires_at": _iso(tenant.expires_at),
        "seconds_left": max(0, tenant.expires_at - int(time.time())),
        "ttl_seconds": s.session_ttl_seconds,
        "llm_calls_used": used,
        "llm_calls_limit": s.llm_calls_per_session,
    }


@app.get("/api/sample")
def sample() -> JSONResponse:
    content = (ROOT / "data" / "sample-corpus.md").read_text(encoding="utf-8")
    return JSONResponse(
        {
            "title": title_from(content, "Sample"),
            "source": "helios-cache-spec.md",
            "content": content,
            "char_count": len(content),
            "suggested_queries": SAMPLE_QUERIES,
        },
        headers={"Cache-Control": "public, max-age=3600"},
    )


@app.get("/api/health")
def health() -> JSONResponse:
    reachable = get_container().qdrant.health()
    return JSONResponse(
        {
            "status": "ok" if reachable else "degraded",
            "qdrant": {"reachable": reachable, "collection": get_settings().qdrant_collection},
        },
        status_code=200 if reachable else 503,
    )


def _doc_summaries(tenant: TenantContext) -> dict[str, dict[str, Any]]:
    docs: dict[str, dict[str, Any]] = {}
    for r in get_container().qdrant.list_chunks(tenant):
        p = r.payload
        d = docs.setdefault(
            p["doc_id"],
            {
                "doc_id": p["doc_id"],
                "title": p["title"],
                "source": p["source"],
                "chunk_count": p["chunk_count"],
                "block_breakdown": {"prose": 0, "table": 0, "code": 0},
                "expires_at": _iso(p["expires_at"]),
            },
        )
        for block_type in p.get("block_types") or [p["content_type"]]:
            d["block_breakdown"][block_type] += 1
    return docs


def _core_text(p: dict[str, Any]) -> str:
    """The chunk without the overlap borrowed from its neighbours (display_text = before + core + after)."""
    text: str = p["display_text"]
    before, after = p.get("overlap_before", ""), p.get("overlap_after", "")
    if before and text.startswith(before):
        text = text[len(before) :].lstrip("\n")
    if after and text.endswith(after):
        text = text[: -len(after)].rstrip("\n")
    return text


def _iso(epoch: int) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(epoch))


@app.get("/api/documents")
def list_documents(tenant: Tenant) -> dict[str, Any]:
    return {
        "session_ttl_seconds": get_settings().session_ttl_seconds,
        "max_documents": MAX_ACTIVE_DOCS,
        "documents": list(_doc_summaries(tenant).values()),
    }


@app.get("/api/documents/{doc_id}/chunks")
def document_chunks(
    doc_id: Annotated[str, Path(pattern=r"^[a-f0-9]{24}$")], tenant: Tenant
) -> dict[str, Any]:
    rows = get_container().qdrant.list_chunks(tenant, doc_id, with_text=True)
    if not rows:
        raise NotFound()
    return {
        "doc_id": doc_id,
        "title": rows[0].payload["title"],
        "chunks": [
            {
                "chunk_id": r.id,
                "short_id": r.id[:8],
                "position": r.payload["position"],
                "section": r.payload["section"],
                "content_type": r.payload["content_type"],
                "block_types": r.payload.get("block_types", []),
                "overlap_before": r.payload.get("overlap_before", ""),
                "overlap_after": r.payload.get("overlap_after", ""),
                "core_text": _core_text(r.payload),
                "embed_header": str(r.payload.get("contextual_text", "")).split("\n\n", 1)[0],
                "language": r.payload.get("language"),
                "token_count": r.payload["token_count"],
                "overlap_tokens": r.payload["overlap_tokens"],
                "overlap_percent": r.payload["overlap_percent"],
                "display_text": r.payload["display_text"],
            }
            for r in rows
        ],
    }


@app.delete("/api/documents", dependencies=[Depends(require_same_origin)])
def delete_documents(
    tenant: Tenant, doc_id: Annotated[str | None, Query(pattern=r"^[a-f0-9]{24}$")] = None
) -> dict[str, Any]:
    if doc_id:
        get_container().qdrant.delete_document(tenant, doc_id)
        return {"deleted": True, "scope": "single", "doc_id": doc_id}
    get_container().qdrant.delete_tenant(tenant)
    return {"deleted": True, "scope": "all"}


@app.api_route("/api/cron/cleanup", methods=["GET", "POST"])
def cron_cleanup(request: Request) -> dict[str, Any]:
    """Purge expired points. Vercel Cron (GET) and GitHub Actions (POST) both send the bearer token."""
    expected = f"Bearer {get_settings().cron_secret}"
    if not hmac.compare_digest(request.headers.get("authorization", ""), expected):
        raise Unauthorized()
    return _purge("schedule")


@app.get("/")
def index() -> HTMLResponse:
    return HTMLResponse(render_page())
