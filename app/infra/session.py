import base64
import hashlib
import hmac
import re
import secrets
import time
from dataclasses import dataclass

SESSION_COOKIE = "mr_session"


@dataclass(frozen=True)
class Session:
    sid: str
    iat: int  # issued-at, epoch seconds


def _mac(secret: str, payload: str) -> bytes:
    return hmac.new(secret.encode(), payload.encode(), hashlib.sha256).digest()


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def mint_session(secret: str, now: int | None = None) -> tuple[Session, str]:
    """Create a session and its signed cookie value ``sid.iat.signature``."""
    session = Session(secrets.token_hex(16), now if now is not None else int(time.time()))
    payload = f"{session.sid}.{session.iat}"
    return session, f"{payload}.{_b64(_mac(secret, payload))}"


def verify_session(
    cookie: str | None, secret: str, ttl_seconds: int, now: int | None = None
) -> Session | None:
    """Return the session if the signature is valid (constant-time compare) and not expired."""
    if not cookie:
        return None
    parts = cookie.split(".")
    if len(parts) != 3:
        return None
    sid, iat_str, sig = parts
    if not re.fullmatch(r"[a-f0-9]{32}", sid) or not re.fullmatch(r"\d+", iat_str):
        return None
    if not hmac.compare_digest(_b64(_mac(secret, f"{sid}.{iat_str}")), sig):
        return None
    iat = int(iat_str)
    if (now if now is not None else int(time.time())) >= iat + ttl_seconds:
        return None
    return Session(sid, iat)
