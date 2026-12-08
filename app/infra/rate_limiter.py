import math
import threading
import time
from collections import deque


class SlidingWindowLimiter:
    """In-memory sliding-window limiter keyed by an arbitrary string (session id or client IP).

    State lives in the process, so on serverless hosting each warm instance counts separately.
    That makes this a best-effort guard against bursts and runaway clients, not a global quota.
    """

    def __init__(self, limit: int, window_seconds: float, max_keys: int = 10_000):
        self._limit, self._window, self._max_keys = limit, window_seconds, max_keys
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def check(self, key: str, now: float | None = None) -> tuple[bool, int]:
        """Record a hit. Returns (allowed, retry_after_seconds); a rejected hit is not recorded."""
        now = time.monotonic() if now is None else now
        with self._lock:
            hits = self._hits.setdefault(key, deque())
            while hits and now - hits[0] >= self._window:
                hits.popleft()
            if len(hits) >= self._limit:
                return False, max(1, math.ceil(self._window - (now - hits[0])))
            hits.append(now)
            if len(self._hits) > self._max_keys:
                self._evict(now)
            return True, 0

    def _evict(self, now: float) -> None:
        for k in [k for k, h in self._hits.items() if not h or now - h[-1] >= self._window]:
            del self._hits[k]

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()
