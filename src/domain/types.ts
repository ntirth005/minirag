/** Shared immutable domain types and chunking constants. Pure TypeScript, no I/O. */

/** Dense vector size (Jina v5 Matryoshka truncation). Shared with the Qdrant collection bootstrap. */
export const EMBED_DIM = 512;

export const CHUNK_TARGET_TOKENS = 900;
export const CHUNK_HARD_CAP_TOKENS = 1000;
export const OVERLAP_RATIO = 0.12;

export type ContentType = "prose" | "table" | "code";
export type BlockType = "heading" | ContentType;

export interface Block {
  type: BlockType;
  /** Exact source slice `[start, end)`. */
  text: string;
  /** Heading breadcrumb active for this block (`A > B > C`); empty before the first heading. */
  section: string;
  /** Fence language for code blocks, otherwise null. */
  language: string | null;
  start: number;
  end: number;
}

/** A chunk before ids/provenance are attached by the ingestion service. */
export interface ChunkDraft {
  position: number;
  section: string;
  contentType: ContentType;
  language: string | null;
  displayText: string;
  contextualText: string;
  tokenCount: number;
  overlapTokens: number;
  overlapPercent: number;
  charStart: number;
  charEnd: number;
}

export interface ChunkDocumentOptions {
  /** Title used in the contextual breadcrumb. */
  title: string;
}
