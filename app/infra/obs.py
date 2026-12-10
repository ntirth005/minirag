"""Structured logging: one JSON object per line, a named event and a request id on every record.

Events are the canonical catalogue in docs/observability.md. Logs never carry cookies, API keys, query
text or document text; tenants appear only as `tenant_hash`.
"""

import hashlib
import json
import logging
from contextvars import ContextVar
from typing import Any

SERVICE = "minirag"
request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)

_SECRET_SUBSTRINGS = ("secret", "password", "authorization", "cookie", "api_key", "apikey")
_SECRET_SUFFIXES = ("_token", "_key")  # access_token, refresh_token ... but not `tokens` (usage counts)


def _is_secret_key(key: str) -> bool:
    k = key.lower()
    return k == "token" or k.endswith(_SECRET_SUFFIXES) or any(h in k for h in _SECRET_SUBSTRINGS)


def tenant_hash(tenant_id: str) -> str:
    """Stable, non-reversible id for correlating one session's requests without logging the session id."""
    return hashlib.sha256(tenant_id.encode()).hexdigest()[:12]


def _redact(value: Any, key: str = "") -> Any:
    if _is_secret_key(key):
        return "[redacted]"
    if isinstance(value, dict):
        return {k: _redact(v, str(k)) for k, v in value.items()}
    return value


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out: dict[str, Any] = {
            "time": int(record.created * 1000),
            "level": record.levelname.lower(),
            "service": SERVICE,
            "event": record.getMessage(),
        }
        rid = request_id_var.get()
        if rid:
            out["request_id"] = rid
        fields = getattr(record, "fields", None)
        if fields:
            out.update(_redact(fields))
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        return json.dumps(out, default=str, ensure_ascii=False)


def configure_logging() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    logging.getLogger("httpx").setLevel(logging.WARNING)  # request logs would expose provider URLs


def log_event(logger: logging.Logger, level: int, event: str, **fields: Any) -> None:
    """Emit one catalogue event. `event` is the record message; `fields` become top-level JSON keys."""
    logger.log(level, event, extra={"fields": fields})
