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

/** Identifies the caller whose data a storage operation may touch. */
export interface TenantContext {
  tenantId: string;
  /** Unix epoch seconds at which this tenant's documents expire. */
  expiresAt: number;
}

export interface ChunkPayload {
  tenant_id: string;
  expires_at: number;
  doc_id: string;
  source: string;
  title: string;
  section: string;
  position: number;
  content_type: ContentType;
  language: string | null;
  chunk_count: number;
  prev_chunk_id: string | null;
  next_chunk_id: string | null;
  char_start: number;
  char_end: number;
  token_count: number;
  overlap_tokens: number;
  overlap_percent: number;
  display_text: string;
  contextual_text: string;
}
