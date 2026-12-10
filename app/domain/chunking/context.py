"""Neighbour context: a few whole sentences or lines from the edge of the adjacent chunk."""

import re

from app.domain.chunking.tokenizer import estimate_tokens
from app.domain.types import CONTEXT_MIN_TOKENS, DEFAULT_LIMITS, OVERLAP_RATIO, ChunkLimits

_UNIT_END = re.compile(r"(?<=[.!?])[ \t]+|\n+")


def context_budget(core_tokens: int, limits: ChunkLimits = DEFAULT_LIMITS) -> int:
    """About 12% of the chunk it surrounds, bounded by [CONTEXT_MIN_TOKENS, 12% of the chunk target]."""
    return max(
        CONTEXT_MIN_TOKENS,
        min(round(core_tokens * OVERLAP_RATIO), round(limits.target * OVERLAP_RATIO)),
    )


def _units(text: str) -> list[tuple[int, int]]:
    spans, last = [], 0
    for m in _UNIT_END.finditer(text):
        if m.start() > last:
            spans.append((last, m.start()))
        last = m.end()
    if last < len(text):
        spans.append((last, len(text)))
    return [(a, b) for a, b in spans if text[a:b].strip()]


def _words_within(words: list[str], budget: int) -> list[str]:
    out: list[str] = []
    for w in words:
        if estimate_tokens(" ".join([*out, w])) > budget:
            break
        out.append(w)
    return out


def tail_context(text: str, budget: int) -> str:
    """The last whole sentences / lines of `text` that fit `budget` tokens.

    If not even one whole sentence fits, the last whole words that do, marked with a leading ellipsis.
    """
    taken: tuple[int, int] | None = None
    for a, b in reversed(_units(text)):
        end = taken[1] if taken else b
        if estimate_tokens(text[a:end]) > budget:
            break
        taken = (a, end)
    if taken:
        return text[taken[0] : taken[1]].strip()
    words = _words_within(text.split()[::-1], budget)[::-1]
    return "… " + " ".join(words) if words else ""


def head_context(text: str, budget: int) -> str:
    """The first whole sentences / lines of `text` that fit `budget` tokens (else leading words, with a trailing ellipsis)."""
    taken: tuple[int, int] | None = None
    for a, b in _units(text):
        start = taken[0] if taken else a
        if estimate_tokens(text[start:b]) > budget:
            break
        taken = (start, b)
    if taken:
        return text[taken[0] : taken[1]].strip()
    words = _words_within(text.split(), budget)
    return " ".join(words) + " …" if words else ""
