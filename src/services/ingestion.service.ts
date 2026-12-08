import { createHash } from "node:crypto";
import { trace } from "@opentelemetry/api";
import { chunkDocument } from "@/domain/chunking/chunker";
import { normalizeText } from "@/domain/chunking/normalize";
import { embedCostUsd, roundUsd } from "@/domain/telemetry/cost-estimator";
import type { ChunkPayload, ContentType, TenantContext } from "@/domain/types";
import type { Container } from "@/infra/container";
import { logger } from "@/infra/logger";
import { pointId } from "@/infra/qdrant.adapter";

export const MAX_ACTIVE_DOCS = 5;
export const MAX_CHUNKS_PER_DOC = 150;

export class IngestError extends Error {
  constructor(
    public code: "ERR_VALIDATION_FAILED" | "ERR_PAYLOAD_TOO_LARGE",
    message: string,
  ) {
    super(message);
  }
}

export interface IngestInput {
  title?: string;
  source: string;
  text: string;
}

export interface IngestResult {
  doc_id: string;
  title: string;
  source: string;
  expires_at: string;
  stats: {
    char_count: number;
    chunk_count: number;
    block_breakdown: Record<ContentType, number>;
    total_tokens: number;
    deduplicated: boolean;
  };
  telemetry: { extract_ms: number; chunk_ms: number; embed_ms: number; upsert_ms: number; total_ms: number; estimated_cost_usd: number };
}

const tracer = trace.getTracer("minirag");
const ms = (t0: number) => Math.round(performance.now() - t0);

export function titleFrom(text: string, fallback: string): string {
  const h1 = /^#\s+(.+?)\s*#*\s*$/m.exec(text);
  return (h1?.[1] ?? fallback).slice(0, 160);
}

export class IngestionService {
  constructor(private c: Container) {}

  ingest(tenant: TenantContext, input: IngestInput, signal?: AbortSignal): Promise<IngestResult> {
    return tracer.startActiveSpan("ingest", async (span) => {
      try {
        return await this.run(tenant, input, signal);
      } finally {
        span.end();
      }
    });
  }

  private async run(tenant: TenantContext, input: IngestInput, signal?: AbortSignal): Promise<IngestResult> {
    const t0 = performance.now();
    const text = normalizeText(input.text);
    const title = input.title?.trim() || titleFrom(text, input.source);
    const docId = createHash("sha256").update(`${tenant.tenantId}:${input.source}:${text}`).digest("hex").slice(0, 24);
    const extract_ms = ms(t0);

    const tc = performance.now();
    const drafts = chunkDocument(text, { title });
    const chunk_ms = ms(tc);
    if (drafts.length === 0) throw new IngestError("ERR_VALIDATION_FAILED", "The document contains no indexable text.");
    if (drafts.length > MAX_CHUNKS_PER_DOC) {
      throw new IngestError("ERR_PAYLOAD_TOO_LARGE", `Document produces ${drafts.length} chunks; the limit is ${MAX_CHUNKS_PER_DOC}.`);
    }

    const breakdown: Record<ContentType, number> = { prose: 0, table: 0, code: 0 };
    for (const d of drafts) breakdown[d.contentType]++;
    const totalTokens = drafts.reduce((a, d) => a + d.tokenCount, 0);

    const existing = await this.c.qdrant.listChunks(tenant);
    const docs = new Set(existing.map((e) => e.payload.doc_id));
    const base = { doc_id: docId, title, source: input.source, expires_at: new Date(tenant.expiresAt * 1000).toISOString() };
    const stats = { char_count: text.length, chunk_count: drafts.length, block_breakdown: breakdown, total_tokens: totalTokens };

    if (docs.has(docId)) {
      return { ...base, stats: { ...stats, deduplicated: true }, telemetry: { extract_ms, chunk_ms, embed_ms: 0, upsert_ms: 0, total_ms: ms(t0), estimated_cost_usd: 0 } };
    }
    if (docs.size >= MAX_ACTIVE_DOCS) {
      throw new IngestError("ERR_VALIDATION_FAILED", `Session limit reached: at most ${MAX_ACTIVE_DOCS} documents. Delete one first.`);
    }

    const te = performance.now();
    const { vectors, tokens } = await this.c.jina.embed(drafts.map((d) => d.contextualText), "retrieval.passage", signal);
    const embed_ms = ms(te);

    const ids = drafts.map((d) => pointId(tenant.tenantId, docId, d.position));
    const tu = performance.now();
    await this.c.qdrant.upsert(
      tenant,
      drafts.map((d, i): { id: string; dense: number[]; bm25Text: string; payload: ChunkPayload } => ({
        id: ids[i],
        dense: vectors[i],
        bm25Text: d.contextualText,
        payload: {
          tenant_id: tenant.tenantId,
          expires_at: tenant.expiresAt,
          doc_id: docId,
          source: input.source,
          title,
          section: d.section,
          position: d.position,
          content_type: d.contentType,
          language: d.language,
          chunk_count: drafts.length,
          prev_chunk_id: i > 0 ? ids[i - 1] : null,
          next_chunk_id: i < drafts.length - 1 ? ids[i + 1] : null,
          char_start: d.charStart,
          char_end: d.charEnd,
          token_count: d.tokenCount,
          overlap_tokens: d.overlapTokens,
          overlap_percent: d.overlapPercent,
          display_text: d.displayText,
          contextual_text: d.contextualText,
        },
      })),
    );
    const upsert_ms = ms(tu);

    const cost = roundUsd(embedCostUsd(tokens));
    const result: IngestResult = {
      ...base,
      stats: { ...stats, deduplicated: false },
      telemetry: { extract_ms, chunk_ms, embed_ms, upsert_ms, total_ms: ms(t0), estimated_cost_usd: cost },
    };
    logger.info({ doc_id: docId, source: input.source, chunk_count: drafts.length, block_breakdown: breakdown, timing_ms: result.telemetry }, "ingest.completed");
    return result;
  }
}
