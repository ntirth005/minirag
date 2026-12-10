from dataclasses import dataclass

from app.domain.chunking.code_splitter import split_code
from app.domain.chunking.context import context_budget, head_context, tail_context
from app.domain.chunking.normalize import normalize_text
from app.domain.chunking.parser import parse_blocks
from app.domain.chunking.prose_splitter import split_prose
from app.domain.chunking.table_splitter import split_table
from app.domain.chunking.tokenizer import estimate_tokens
from app.domain.types import (
    DEFAULT_LIMITS,
    MERGE_TAIL_MIN_TOKENS,
    Block,
    ChunkDraft,
    ChunkLimits,
    ContentType,
    Piece,
)

_MAX_BREADCRUMB_CHARS = 240


def _crumb(title: str, section: str) -> str:
    """Section path for the header. A chunk covering several sections lists the first path in full and the
    others without the part they share with it, so the document title is not repeated."""
    paths = [p.split(" > ") for p in section.split(" | ")] if section else []
    if not paths:
        return title
    out = [" > ".join(paths[0])]
    for p in paths[1:]:
        shared = 0
        while shared < min(len(p), len(paths[0])) - 1 and p[shared] == paths[0][shared]:
            shared += 1
        out.append(" > ".join(p[shared:]))
    return " | ".join(out)[:_MAX_BREADCRUMB_CHARS]


def _contextualize(title: str, section: str, type_label: str, display: str) -> str:
    crumb = _crumb(title, section)
    return f"[Document: {title} | Section: {crumb} | Type: {type_label}]\n\n{display}"


@dataclass
class _Part:
    """One splitter output. `whole` is true when its block fitted in a single piece (safe to merge)."""

    section: str
    ctype: ContentType
    language: str | None
    text: str  # the splitter's text for this piece (split code/tables carry repaired fences and headers)
    start: int  # absolute offsets into the normalised document
    end: int
    tokens: int
    overlap_tokens: int
    whole: bool
    last_in_section: bool = False


def _merge_limit(cur_whole: bool, part: _Part, limits: ChunkLimits) -> int:
    """Target for ordinary packing; the hard cap when absorbing a small final block (lookahead)."""
    if cur_whole and part.last_in_section and part.tokens < MERGE_TAIL_MIN_TOKENS:
        return limits.hard_cap
    return limits.target


def chunk_document(raw: str, title: str, limits: ChunkLimits = DEFAULT_LIMITS) -> list[ChunkDraft]:
    """Structure-aware, section-bounded chunking.

    1. Each block is split as before (prose packed with ~12% overlap, tables and fenced code atomic
       unless over the ceiling).
    2. Blocks that were not split are then merged with their neighbours inside the same section up to the
       target (900 by default), so a short paragraph and the table or code that belongs to it travel together. A
       section's small final block may stretch a chunk to the hard cap rather than become an orphan.
       Chunks still under `limits.min_tokens` (600) are then merged with a neighbouring small chunk, across
       headings; the chunk's `section` lists every section it covers, separated by " | ".
    3. Every chunk borrows ~6% from the end of the previous chunk and ~6% from the start of the next
       (lookahead), about 12% in total, across section boundaries. That overlap is part of the chunk's full text: embedded,
       BM25-indexed, reranked, sent to the LLM and cited. The UI only draws it dotted.
    """
    text = normalize_text(raw)
    blocks = parse_blocks(text)
    parts: list[_Part] = []

    def add(section: str, ctype: ContentType, lang: str | None, pieces: list[Piece], offset: int) -> None:
        for p in pieces:
            parts.append(
                _Part(
                    section,
                    ctype,
                    lang,
                    p.text,
                    offset + p.char_start,
                    offset + p.char_end,
                    estimate_tokens(p.text),
                    p.overlap_tokens,
                    len(pieces) == 1,
                )
            )

    i = 0
    while i < len(blocks):
        b = blocks[i]
        if b.type == "heading":
            i += 1
            continue
        if b.type == "prose":
            # Coalesce adjacent prose paragraphs of the same section into one run.
            run: list[Block] = [b]
            while (
                i + 1 < len(blocks) and blocks[i + 1].type == "prose" and blocks[i + 1].section == b.section
            ):
                i += 1
                run.append(blocks[i])
            start = run[0].start
            add(b.section, "prose", None, split_prose(text[start : run[-1].end], limits), start)
        elif b.type == "table":
            add(b.section, "table", None, split_table(b.text, limits), b.start)
        else:
            add(b.section, "code", b.language, split_code(b.text, b.language or "plaintext", limits), b.start)
        i += 1

    for k, part in enumerate(parts):
        part.last_in_section = k + 1 == len(parts) or parts[k + 1].section != part.section

    # Pack: runs of parts that become one chunk.
    groups: list[list[_Part]] = []
    for part in parts:
        cur = groups[-1] if groups else None
        if cur and cur[0].section == part.section and all(p.whole for p in cur) and part.whole:
            merged = estimate_tokens(text[cur[0].start : part.end])
            if merged <= _merge_limit(True, part, limits):
                cur.append(part)
                continue
        groups.append([part])

    def group_text(g: list[_Part]) -> str:
        # Merged groups hold only unsplit blocks, so the source slice is exact; a lone piece keeps its own text
        # (a split piece's text is not a slice of the source: it has repaired fences and repeated headers).
        return g[0].text if len(g) == 1 else text[g[0].start : g[-1].end]

    # Small adjacent chunks are merged even across headings, so no chunk is left far below the minimum.
    packed: list[list[_Part]] = []
    for g in groups:
        prev = packed[-1] if packed else None
        if prev and all(p.whole for p in prev) and all(p.whole for p in g):
            small = estimate_tokens(group_text(prev)) < limits.min_tokens or (
                estimate_tokens(group_text(g)) < limits.min_tokens
            )
            if small and estimate_tokens(text[prev[0].start : g[-1].end]) <= limits.target:
                prev.extend(g)
                continue
        packed.append(g)
    groups = packed

    cores: list[tuple[str, ChunkDraft]] = []
    for g in groups:
        first, last = g[0], g[-1]
        display = group_text(g)
        types = tuple(p.ctype for p in g)
        distinct = list(dict.fromkeys(types))
        ctype: ContentType = distinct[0] if len(distinct) == 1 else "mixed"
        langs = {p.language for p in g}
        sections = list(dict.fromkeys(p.section for p in g))
        tokens = estimate_tokens(display)
        overlap = first.overlap_tokens
        cores.append(
            (
                " + ".join(distinct),
                ChunkDraft(
                    position=len(cores),
                    section=" | ".join(sections),
                    content_type=ctype,
                    language=langs.pop() if len(langs) == 1 else None,
                    display_text=display,
                    contextual_text="",
                    token_count=tokens,
                    overlap_tokens=overlap,
                    overlap_percent=round(overlap / tokens * 100) if tokens else 0,
                    char_start=first.start,
                    char_end=last.end,
                    block_types=types,
                ),
            )
        )

    drafts: list[ChunkDraft] = []
    for n, (label, d) in enumerate(cores):
        # Each side gets ~12% of the core, but never so much that core + overlap passes the hard cap.
        budget = min(
            context_budget(d.token_count, limits), max(0, (limits.hard_cap - d.token_count - 4) // 2)
        )
        # A chunk that already carries in-section overlap from its predecessor needs no extra lead-in.
        before = tail_context(cores[n - 1][1].display_text, budget) if n > 0 and d.overlap_tokens == 0 else ""
        nxt = cores[n + 1][1] if n + 1 < len(cores) else None
        after = head_context(nxt.display_text, budget) if nxt and nxt.overlap_tokens == 0 else ""
        full = "\n\n".join(t for t in (before, d.display_text, after) if t)
        tokens = estimate_tokens(full)
        borrowed = d.overlap_tokens + estimate_tokens(before) + estimate_tokens(after)
        drafts.append(
            ChunkDraft(
                **{
                    **d.__dict__,
                    "display_text": full,
                    "contextual_text": _contextualize(title, d.section, label, full),
                    "token_count": tokens,
                    "overlap_tokens": borrowed,
                    "overlap_percent": round(borrowed / tokens * 100) if tokens else 0,
                    "overlap_before": before,
                    "overlap_after": after,
                }
            )
        )
    return drafts
