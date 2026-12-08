import logging
import uuid
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Request, Response
from fastapi.exceptions import HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StringConstraints

from app.api.deps import ForbiddenOrigin, require_same_origin, resolve_tenant
from app.api.errors import error_response, install_error_handlers
from app.config import get_settings
from app.container import get_container
from app.domain.types import TenantContext
from app.services.ingestion import IngestInput, IngestionService, title_from
from app.services.query import QueryService, Thresholds

logging.basicConfig(
    level=logging.INFO,
    format='{"ts":"%(asctime)s","level":"%(levelname)s","logger":"%(name)s","msg":"%(message)s"}',
)

logging.getLogger("httpx").setLevel(logging.WARNING)  # request logs would expose provider URLs

ROOT = Path(__file__).parent
SAMPLE_QUERIES = [
    "What replication factor and write quorum does Helios use for cross-AZ durability?",
    "What is the p99 write latency and eviction policy for Tier-1 vs. Tier-2 nodes?",
    "How many virtual nodes per physical server are assigned in ConsistentHashRing, and which hash function is used?",
    "How do the failure-detector heartbeat interval and ring rebalancing interact during a node outage?",
    "What is the monthly enterprise pricing per terabyte for Helios Managed Cloud?",
]

app = FastAPI(title="Minirag", docs_url=None, redoc_url=None)
install_error_handlers(app)


@app.middleware("http")
async def request_context(request: Request, call_next: Any) -> Response:
    request.state.request_id = str(uuid.uuid4())
    try:
        response: Response = await call_next(request)
    except Exception:  # handled by the generic handler; keep the middleware chain intact
        raise
    response.headers["X-Request-Id"] = request.state.request_id
    if request.url.path.startswith("/api/") and "cache-control" not in response.headers:
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(HTTPException)
async def _http(request: Request, exc: HTTPException) -> JSONResponse:
    if isinstance(exc, ForbiddenOrigin):
        return error_response("ERR_FORBIDDEN_ORIGIN", str(exc.detail), request)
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
    text: Annotated[str, Field(min_length=20, max_length=50_000)]


class QueryBody(BaseModel):
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=1000)]
    top_k: Annotated[int, Field(ge=1, le=5)] = 5
    doc_ids: list[Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{24}$")]] | None = Field(
        default=None, max_length=5
    )


Tenant = Annotated[TenantContext, Depends(resolve_tenant)]


@app.post("/api/ingest", status_code=201, dependencies=[Depends(require_same_origin)])
def ingest(body: IngestBody, tenant: Tenant) -> dict[str, Any]:
    return IngestionService(get_container()).ingest(tenant, IngestInput(body.source, body.text, body.title))


@app.post("/api/query", dependencies=[Depends(require_same_origin)])
def query(body: QueryBody, tenant: Tenant) -> dict[str, Any]:
    s = get_settings()
    svc = QueryService(
        get_container(), Thresholds(s.rerank_min_score, s.rerank_keep_score, s.rerank_warn_score)
    )
    return svc.query(tenant, body.query, body.top_k, body.doc_ids)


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


@app.get("/")
def index() -> FileResponse:
    return FileResponse(ROOT / "static" / "index.html")


app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
