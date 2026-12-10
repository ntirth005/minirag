"""Structured logging: one JSON object per line, a named event and a request id on every record.

Events are the canonical catalogue in docs/05-observability.md. Logs never carry cookies, API keys, query
text or document text; tenants appear only as `tenant_hash`.
"""

import hashlib
import json
import logging
import time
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


def render(level: str, event: str, fields: dict[str, Any], exc: str | None = None) -> str:
    """The one-line JSON object for an event."""
    out: dict[str, Any] = {
        "time": int(time.time() * 1000),
        "level": level,
        "service": SERVICE,
        "event": event,
    }
    rid = request_id_var.get()
    if rid:
        out["request_id"] = rid
    out.update(_redact(fields))
    if exc:
        out["exc"] = exc
    return json.dumps(out, default=str, ensure_ascii=False)


class JsonFormatter(logging.Formatter):
    """Events from `log_event` already carry their JSON as the message; other records (for example an
    unhandled exception) are wrapped so every line is JSON."""

    def format(self, record: logging.LogRecord) -> str:
        if getattr(record, "event", None):
            return record.getMessage()
        exc = self.formatException(record.exc_info) if record.exc_info else None
        return render(record.levelname.lower(), record.getMessage(), {}, exc)


def configure_logging() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    logging.getLogger("httpx").setLevel(logging.WARNING)  # request logs would expose provider URLs


def log_event(logger: logging.Logger, level: int, event: str, **fields: Any) -> None:
    """Emit one catalogue event.

    The full JSON object is the log message, not only a formatter output: hosting platforms such as
    Vercel attach their own handler that prints just the message, so the fields would be lost otherwise.
    `event` and `fields` are also kept on the record for tests and custom handlers.
    """
    line = render(logging.getLevelName(level).lower(), event, fields)
    logger.log(level, line, extra={"event": event, "fields": fields})
