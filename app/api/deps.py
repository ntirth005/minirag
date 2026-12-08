from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, HTTPException, Request, Response

from app.config import get_settings
from app.domain.types import TenantContext
from app.infra.rate_limiter import SlidingWindowLimiter
from app.infra.session import SESSION_COOKIE, mint_session, verify_session


def require_same_origin(request: Request) -> None:
    """Reject cross-origin mutations: the Origin host must equal the Host header."""
    origin = request.headers.get("origin")
    if not origin:
        return  # non-browser clients (curl, eval harness) send none
    from urllib.parse import urlparse

    if urlparse(origin).netloc != request.headers.get("host"):
        raise ForbiddenOrigin()


class NotFound(HTTPException):
    def __init__(self) -> None:
        super().__init__(status_code=404, detail="Document not found or expired.")


class Unauthorized(HTTPException):
    def __init__(self) -> None:
        super().__init__(status_code=401, detail="Missing or invalid credentials.")


class ForbiddenOrigin(HTTPException):
    def __init__(self) -> None:
        super().__init__(status_code=403, detail="Cross-origin requests are not allowed.")


def resolve_tenant(request: Request, response: Response) -> TenantContext:
    """Verify the signed session cookie, or mint a new one and attach it to the response."""
    s = get_settings()
    existing = verify_session(request.cookies.get(SESSION_COOKIE), s.session_secret, s.session_ttl_seconds)
    if existing:
        return TenantContext(existing.sid, existing.iat + s.session_ttl_seconds)
    session, cookie = mint_session(s.session_secret)
    response.set_cookie(
        SESSION_COOKIE,
        cookie,
        max_age=s.session_ttl_seconds,
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
        path="/",
    )
    return TenantContext(session.sid, session.iat + s.session_ttl_seconds)


class RateLimited(Exception):
    def __init__(self, retry_after: int):
        super().__init__("Rate limit exceeded. Please wait before retrying.")
        self.retry_after = retry_after


# (per-session limit, per-IP limit) per minute. Query is the expensive path (rerank + LLM).
LIMITS = {"query": (6, 12), "ingest": (5, 10)}
_session_limiters = {name: SlidingWindowLimiter(sess, 60) for name, (sess, _) in LIMITS.items()}
_ip_limiters = {name: SlidingWindowLimiter(ip, 60) for name, (_, ip) in LIMITS.items()}


def reset_rate_limits() -> None:
    for lim in (*_session_limiters.values(), *_ip_limiters.values()):
        lim.reset()


def client_ip(request: Request) -> str:
    """Vercel overwrites X-Forwarded-For with the real client IP; the first entry is the client."""
    xff = request.headers.get("x-forwarded-for", "")
    return xff.split(",")[0].strip() or (request.client.host if request.client else "unknown")


def rate_limit(bucket: str) -> Callable[..., None]:
    """Build a dependency enforcing both the per-session and the per-IP window for `bucket`."""

    def dependency(request: Request, tenant: Annotated[TenantContext, Depends(resolve_tenant)]) -> None:
        for limiter, key in (
            (_session_limiters[bucket], tenant.tenant_id),
            (_ip_limiters[bucket], client_ip(request)),
        ):
            allowed, retry_after = limiter.check(key)
            if not allowed:
                raise RateLimited(retry_after)

    return dependency
