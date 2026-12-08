from app.domain.chunking.code_splitter import split_code
from app.domain.chunking.normalize import normalize_text
from app.domain.chunking.parser import parse_blocks
from app.domain.chunking.prose_splitter import split_prose
from app.domain.chunking.table_splitter import split_table
from app.domain.chunking.tokenizer import estimate_tokens
from app.domain.types import Block, ChunkDraft, ContentType, Piece

_MAX_BREADCRUMB_CHARS = 160


def _contextualize(title: str, section: str, content_type: str, display: str) -> str:
    crumb = (section or title)[:_MAX_BREADCRUMB_CHARS]
    return f"[Document: {title} | Section: {crumb} | Type: {content_type}]\n\n{display}"


def chunk_document(raw: str, title: str) -> list[ChunkDraft]:
    """Structure-aware, section-bounded chunking.

    Prose under one heading is packed with ~12% overlap; tables and fenced code are emitted
    atomically unless they exceed the hard ceiling.
    """
    text = normalize_text(raw)
    blocks = parse_blocks(text)
    drafts: list[ChunkDraft] = []

    def emit(section: str, ctype: ContentType, lang: str | None, piece: Piece, offset: int) -> None:
        tokens = estimate_tokens(piece.text)
        drafts.append(
            ChunkDraft(
                position=len(drafts),
                section=section,
                content_type=ctype,
                language=lang,
                display_text=piece.text,
                contextual_text=_contextualize(title, section, ctype, piece.text),
                token_count=tokens,
                overlap_tokens=piece.overlap_tokens,
                overlap_percent=round(piece.overlap_tokens / tokens * 100) if tokens else 0,
                char_start=offset + piece.char_start,
                char_end=offset + piece.char_end,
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
            for p in split_prose(text[start : run[-1].end]):
                emit(b.section, "prose", None, p, start)
        elif b.type == "table":
            for p in split_table(b.text):
                emit(b.section, "table", None, p, b.start)
        else:
            for p in split_code(b.text, b.language or "plaintext"):
                emit(b.section, "code", b.language, p, b.start)
        i += 1
    return drafts
