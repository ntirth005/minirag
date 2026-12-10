import re

from app.domain.chunking.tokenizer import estimate_tokens
from app.domain.types import DEFAULT_LIMITS, OVERLAP_RATIO, ChunkLimits, Piece

_RESERVED = 30  # tokens kept free for fence markers and the continuation comment
_SIGNATURE = re.compile(
    r"^\s*(export\s+)?(default\s+)?(async\s+)?(class|interface|function|def|module|struct|impl|fn|type)\b"
)
_CLOSING_FENCE = re.compile(r"^\s*(`{3,}|~{3,})\s*$")
_HASH_LANGS = {"python", "py", "yaml", "yml", "bash", "sh", "shell", "ruby", "rb", "toml"}


def _comment_prefix(lang: str) -> str | None:
    if lang == "json":
        return None
    if lang in _HASH_LANGS:
        return "#"
    return "--" if lang == "sql" else "//"


def split_code(text: str, language: str, limits: ChunkLimits = DEFAULT_LIMITS) -> list[Piece]:
    """Fenced code up to the hard cap (and every mermaid block) stays atomic.

    Larger blocks split on whole lines, preferring blank or dedented cut points, with line-aligned
    overlap and repaired fences so each piece is a valid standalone fenced block.
    """
    if language == "mermaid" or estimate_tokens(text) <= limits.hard_cap:
        return [Piece(text, 0, 0, len(text))]

    all_lines = text.split("\n")
    closed = len(all_lines) > 1 and bool(_CLOSING_FENCE.match(all_lines[-1]))
    body = all_lines[1 : len(all_lines) - 1 if closed else len(all_lines)]
    fence_open = "```" + ("" if language == "plaintext" else language)

    # Hard-split pathological single lines so every line fits in a chunk.
    max_line = (limits.target - _RESERVED) // 2
    lines: list[str] = []
    for line in body:
        if estimate_tokens(line) <= max_line:
            lines.append(line)
        else:
            step = max_line * 3
            lines.extend(line[p : p + step] for p in range(0, len(line), step))
    toks = [estimate_tokens(line) for line in lines]

    budget = limits.target - _RESERVED
    overlap_target = int(limits.target * OVERLAP_RATIO)
    comment = _comment_prefix(language)
    anchor = next((line for line in lines[:2] if _SIGNATURE.match(line)), None)

    pieces: list[Piece] = []
    frm = new_from = 0
    while new_from < len(lines):
        tokens = sum(toks[frm:new_from])
        end = new_from
        cut = -1  # preferred cut point inside the last 15% of the budget
        while end < len(lines) and (end == new_from or tokens + toks[end] <= budget):
            tokens += toks[end]
            end += 1
            if tokens >= budget * 0.85 and end < len(lines):
                nxt = lines[end]
                if nxt.strip() == "" or not re.match(r"^( {3,}|\t)", nxt):
                    cut = end
        if end < len(lines) and cut > new_from:
            end = cut

        head = [fence_open]
        if comment and frm > 0:
            head.append(f"{comment} [Continued from lines {frm + 1}-{new_from}]")
            if anchor and anchor not in lines[frm:end]:
                head.append(f"{comment} in: {anchor.strip()[:100]}")
        piece = "\n".join([*head, *lines[frm:end], "```"])
        overlap = estimate_tokens("\n".join(lines[frm:new_from])) if frm < new_from else 0
        pieces.append(Piece(piece, overlap, 0, len(text)))
        if end >= len(lines):
            break

        carry, carried = end, 0
        while carry - 1 > new_from and carried + toks[carry - 1] <= overlap_target:
            carry -= 1
            carried += toks[carry]
        frm, new_from = carry, end
    return pieces
