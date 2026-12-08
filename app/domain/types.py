"""Shared immutable domain types and chunking constants. Pure Python, no I/O."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

# Dense vector size (Jina v5 Matryoshka truncation). Shared with the Qdrant collection bootstrap.
EMBED_DIM = 512

CHUNK_TARGET_TOKENS = 900
CHUNK_HARD_CAP_TOKENS = 1000
OVERLAP_RATIO = 0.12

ContentType = Literal["prose", "table", "code"]
BlockType = Literal["heading", "prose", "table", "code"]


@dataclass(frozen=True)
class Block:
    type: BlockType
    text: str  # exact source slice [start, end)
    section: str  # heading breadcrumb "A > B > C"; empty before the first heading
    language: str | None
    start: int
    end: int


@dataclass(frozen=True)
class Piece:
    """One output of a splitter. Offsets are relative to the text that was split."""

    text: str
    overlap_tokens: int
    char_start: int
    char_end: int


@dataclass(frozen=True)
class ChunkDraft:
    """A chunk before ids and provenance are attached by the ingestion service."""

    position: int
    section: str
    content_type: ContentType
    language: str | None
    display_text: str
    contextual_text: str
    token_count: int
    overlap_tokens: int
    overlap_percent: int
    char_start: int
    char_end: int


@dataclass(frozen=True)
class TenantContext:
    """Identifies the caller whose data a storage operation may touch."""

    tenant_id: str
    expires_at: int  # unix epoch seconds
