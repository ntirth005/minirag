from fastapi import HTTPException, Request, Response

from app.config import get_settings
from app.domain.types import TenantContext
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
