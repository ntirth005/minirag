"""Shared immutable domain types and chunking constants. Pure Python, no I/O."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

# Dense vector size (Jina v5 Matryoshka truncation). Shared with the Qdrant collection bootstrap.
EMBED_DIM = 512

CHUNK_TARGET_TOKENS = 900  # default merge/split target; override with CHUNK_TARGET_TOKENS in the environment
CHUNK_HARD_CAP_TOKENS = 1200  # default ceiling for any chunk including its overlap (CHUNK_HARD_CAP_TOKENS)
OVERLAP_RATIO = 0.12
# Small neighbouring blocks of one section are merged up to the target; a section's final small block may
# stretch a chunk up to the hard cap so it is not left as an orphan (the lookahead).
MERGE_TAIL_MIN_TOKENS = 150
# Dotted context shown and embedded around a chunk: ~12% of the chunk, never below this many tokens.
CONTEXT_MIN_TOKENS = 16


@dataclass(frozen=True)
class ChunkLimits:
    """Token bounds for chunking. Passed in by the caller so this package never reads the environment."""

    target: int = CHUNK_TARGET_TOKENS
    hard_cap: int = CHUNK_HARD_CAP_TOKENS


DEFAULT_LIMITS = ChunkLimits()

ContentType = Literal["prose", "table", "code", "mixed"]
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
    block_types: tuple[str, ...] = ()  # the blocks merged into this chunk, in order
    # Overlap borrowed from the neighbours. It is part of `display_text` (so it is embedded, reranked, sent to
    # the LLM and cited like the rest); these two strings only let the UI draw it dotted.
    overlap_before: str = ""  # end of the previous chunk
    overlap_after: str = ""  # start of the next chunk (the lookahead)


@dataclass(frozen=True)
class TenantContext:
    """Identifies the caller whose data a storage operation may touch."""

    tenant_id: str
    expires_at: int  # unix epoch seconds
