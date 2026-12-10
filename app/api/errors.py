import logging
import uuid

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.infra.errors import InputError, QuotaExceeded, UpstreamError
from app.infra.obs import log_event
from app.services.ingestion import IngestError

log = logging.getLogger("minirag.api")

STATUS = {
    "ERR_VALIDATION_FAILED": 400,
    "ERR_UNAUTHORIZED": 401,
    "ERR_FORBIDDEN_ORIGIN": 403,
    "ERR_NOT_FOUND": 404,
    "ERR_METHOD_NOT_ALLOWED": 405,
    "ERR_UNSUPPORTED_MEDIA_TYPE": 415,
    "ERR_PDF_NO_TEXT_LAYER": 422,
    "ERR_PAYLOAD_TOO_LARGE": 413,
    "ERR_RATE_LIMITED": 429,
    "ERR_LLM_QUOTA": 429,
    "ERR_UPSTREAM_PROVIDER": 502,
    "ERR_INTERNAL": 500,
}


def error_response(
    code: str,
    message: str,
    request: Request,
    retry_after: int | None = None,
    details: dict[str, object] | None = None,
) -> JSONResponse:
    rid = getattr(request.state, "request_id", str(uuid.uuid4()))
    body: dict[str, object] = {"code": code, "message": message, "details": details or {}, "request_id": rid}
    headers = {"X-Request-Id": rid, "Cache-Control": "no-store"}
    if retry_after:
        body["retry_after_sec"] = retry_after
        headers["Retry-After"] = str(retry_after)
    return JSONResponse({"error": body}, status_code=STATUS[code], headers=headers)


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        first = exc.errors()[0] if exc.errors() else {}
        msg = str(first.get("msg", "Invalid request.")).removeprefix("Value error, ")
        return error_response(
            "ERR_VALIDATION_FAILED",
            msg,
            request,
            details={"fields": [".".join(map(str, e["loc"][1:])) for e in exc.errors()]},
        )

    @app.exception_handler(IngestError)
    async def _ingest(request: Request, exc: IngestError) -> JSONResponse:
        log_event(log, logging.WARNING, "ingest.rejected", error_code=exc.code)
        return error_response(exc.code, str(exc), request)

    @app.exception_handler(StarletteHTTPException)
    async def _routing(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        # Unknown paths and wrong methods get the same envelope as every other error.
        if exc.status_code == 405:
            return error_response("ERR_METHOD_NOT_ALLOWED", "Method not allowed.", request)
        return error_response("ERR_NOT_FOUND", "Not found.", request)

    @app.exception_handler(InputError)
    async def _input(request: Request, exc: InputError) -> JSONResponse:
        log_event(log, logging.WARNING, "ingest.rejected", error_code=exc.code)
        return error_response(exc.code, str(exc), request)

    @app.exception_handler(QuotaExceeded)
    async def _quota(request: Request, exc: QuotaExceeded) -> JSONResponse:
        log_event(
            log,
            logging.WARNING,
            "quota.llm_exhausted",
            llm_calls_used=exc.used,
            llm_calls_limit=exc.limit,
            seconds_left=exc.seconds_left,
        )
        return error_response(
            "ERR_LLM_QUOTA",
            str(exc),
            request,
            details={
                "llm_calls_used": exc.used,
                "llm_calls_limit": exc.limit,
                "seconds_left": exc.seconds_left,
            },
        )

    @app.exception_handler(UpstreamError)
    async def _upstream(request: Request, exc: UpstreamError) -> JSONResponse:
        log_event(
            log,
            logging.ERROR,
            "upstream.error",
            provider=exc.provider,
            http_status=exc.status,
            message=str(exc)[:200],
        )
        if exc.provider == "llm" and exc.status == 429:
            return error_response(
                "ERR_RATE_LIMITED", "The language models are busy. Please retry shortly.", request, 15
            )
        return error_response("ERR_UPSTREAM_PROVIDER", "An upstream provider failed. Please retry.", request)

    @app.exception_handler(Exception)
    async def _internal(request: Request, exc: Exception) -> JSONResponse:
        log.exception("request.failed", exc_info=exc)
        return error_response("ERR_INTERNAL", "Unexpected server error.", request)
