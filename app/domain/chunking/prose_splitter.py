import re
from dataclasses import dataclass

from app.domain.chunking.tokenizer import estimate_tokens
from app.domain.types import DEFAULT_LIMITS, OVERLAP_RATIO, ChunkLimits, Piece

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
_WORD = re.compile(r"\S+\s*")


@dataclass(frozen=True)
class _Unit:
    tokens: int
    start: int
    end: int


def _to_units(text: str, max_tokens: int) -> list[_Unit]:
    """Split text into sentence-sized units with exact offsets; oversized sentences split on words."""
    out: list[_Unit] = []

    def push(start: int, end: int) -> None:
        t = text[start:end]
        if not t.strip():
            return
        tokens = estimate_tokens(t)
        if tokens <= max_tokens:
            out.append(_Unit(tokens, start, end))
            return
        frm, acc = start, 0
        for m in _WORD.finditer(t):
            wt = estimate_tokens(m.group())
            if acc + wt > max_tokens and acc > 0:
                out.append(_Unit(acc, frm, start + m.start()))
                frm, acc = start + m.start(), 0
            acc += wt
        if frm < end:
            out.append(_Unit(estimate_tokens(text[frm:end]), frm, end))

    last = 0
    for m in _SENTENCE_END.finditer(text):
        push(last, m.start())
        last = m.end()
    push(last, len(text))
    return out


def split_prose(text: str, limits: ChunkLimits = DEFAULT_LIMITS) -> list[Piece]:
    """Pack one run of prose into chunks of at most `limits.target` tokens, carrying ~12% trailing sentences forward.

    Every piece is a contiguous slice of the source, so character offsets are exact.
    """
    overlap_target = int(limits.target * OVERLAP_RATIO)
    units = _to_units(text, limits.target - overlap_target)
    if not units:
        return []

    pieces: list[Piece] = []
    frm = 0  # first unit of the chunk, including carried overlap
    new_from = 0  # first non-overlap unit
    while new_from < len(units):
        tokens = sum(u.tokens for u in units[frm:new_from])
        end = new_from
        while end < len(units) and (end == new_from or tokens + units[end].tokens <= limits.target):
            tokens += units[end].tokens
            end += 1
        start, stop = units[frm].start, units[end - 1].end
        overlap_text = text[start : units[new_from - 1].end] if frm < new_from else ""
        pieces.append(
            Piece(text[start:stop], estimate_tokens(overlap_text) if overlap_text else 0, start, stop)
        )
        if end >= len(units):
            break

        # Carry trailing sentences totalling <= overlap_target into the next chunk.
        carry, carried = end, 0
        while carry - 1 > new_from and carried + units[carry - 1].tokens <= overlap_target:
            carry -= 1
            carried += units[carry].tokens
        # Hard-cap guard: overlap + next unit must fit.
        while carry < end and carried + units[end].tokens > limits.hard_cap:
            carried -= units[carry].tokens
            carry += 1
        frm, new_from = carry, end
    return pieces
