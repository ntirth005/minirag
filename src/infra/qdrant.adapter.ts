import { QdrantClient } from "@qdrant/js-client-rest";
import { createHash } from "node:crypto";
import { EMBED_DIM, type ChunkPayload, type TenantContext } from "@/domain/types";
import { UpstreamError } from "./http";

export interface QdrantConfig {
  url: string;
  apiKey: string;
  collection: string;
}

export interface UpsertPoint {
  id: string;
  dense: number[];
  /** Text indexed server-side by `qdrant/bm25`. */
  bm25Text: string;
  payload: ChunkPayload;
}

export interface RetrievedChunk {
  id: string;
  rrfRank: number;
  payload: ChunkPayload;
}

/** Deterministic UUIDv5 (DNS namespace) for idempotent upserts. */
export function pointId(tenantId: string, docId: string, position: number): string {
  const ns = Buffer.from("6ba7b8109dad11d180b400c04fd430c8", "hex");
  const h = createHash("sha1").update(ns).update(`${tenantId}:${docId}:${position}`).digest();
  h[6] = (h[6] & 0x0f) | 0x50;
  h[8] = (h[8] & 0x3f) | 0x80;
  const x = h.subarray(0, 16).toString("hex");
  return `${x.slice(0, 8)}-${x.slice(8, 12)}-${x.slice(12, 16)}-${x.slice(16, 20)}-${x.slice(20)}`;
}

const UPSERT_BATCH = 64;

/**
 * All reads and deletes require a TenantContext; the tenant + TTL filter is applied
 * unconditionally here so no caller can forget it.
 */
export class QdrantAdapter {
  private client: QdrantClient;
  private ready: Promise<void> | null = null;

  constructor(private cfg: QdrantConfig) {
    this.client = new QdrantClient({ url: cfg.url, apiKey: cfg.apiKey, timeout: 15_000, checkCompatibility: false });
  }

  private wrap<T>(p: Promise<T>): Promise<T> {
    return p.catch((e: unknown) => {
      throw new UpstreamError("qdrant", e instanceof Error ? e.message : "request failed");
    });
  }

  /** Idempotent collection + payload index bootstrap (once per process). */
  ensureCollection(): Promise<void> {
    this.ready ??= this.wrap(this.bootstrap()).catch((e) => {
      this.ready = null;
      throw e;
    });
    return this.ready;
  }

  private async bootstrap(): Promise<void> {
    const { collections } = await this.client.getCollections();
    if (collections.some((c) => c.name === this.cfg.collection)) return;
    await this.client.createCollection(this.cfg.collection, {
      vectors: { dense: { size: EMBED_DIM, distance: "Cosine" } },
      sparse_vectors: { bm25: { modifier: "idf" } },
    });
    await this.client.createPayloadIndex(this.cfg.collection, {
      field_name: "tenant_id",
      field_schema: { type: "keyword", is_tenant: true },
    });
    await this.client.createPayloadIndex(this.cfg.collection, { field_name: "expires_at", field_schema: "integer" });
    await this.client.createPayloadIndex(this.cfg.collection, { field_name: "doc_id", field_schema: "keyword" });
  }

  private scope(tenant: TenantContext, extra: object[] = []) {
    return {
      must: [
        { key: "tenant_id", match: { value: tenant.tenantId } },
        { key: "expires_at", range: { gt: Math.floor(Date.now() / 1000) } },
        ...extra,
      ],
    };
  }

  async health(): Promise<boolean> {
    try {
      await this.client.getCollections();
      return true;
    } catch {
      return false;
    }
  }

  async upsert(tenant: TenantContext, points: UpsertPoint[]): Promise<void> {
    await this.ensureCollection();
    for (const p of points) {
      if (p.payload.tenant_id !== tenant.tenantId) throw new Error("tenant mismatch on upsert");
    }
    for (let i = 0; i < points.length; i += UPSERT_BATCH) {
      await this.wrap(
        this.client.upsert(this.cfg.collection, {
          wait: true,
          points: points.slice(i, i + UPSERT_BATCH).map((p) => ({
            id: p.id,
            vector: { dense: p.dense, bm25: { text: p.bm25Text, model: "qdrant/bm25" } },
            payload: p.payload as unknown as Record<string, unknown>,
          })),
        }),
      );
    }
  }

  /** Single-call hybrid search: dense + BM25 prefetch (30 each) fused with RRF to `limit`. */
  async hybridSearch(tenant: TenantContext, dense: number[], queryText: string, docIds: string[] | undefined, limit = 20): Promise<RetrievedChunk[]> {
    await this.ensureCollection();
    const filter = this.scope(tenant, docIds?.length ? [{ key: "doc_id", match: { any: docIds } }] : []);
    const res = await this.wrap(
      this.client.query(this.cfg.collection, {
        prefetch: [
          { query: dense, using: "dense", filter, limit: 30 },
          { query: { text: queryText, model: "qdrant/bm25" }, using: "bm25", filter, limit: 30 },
        ],
        query: { fusion: "rrf" },
        limit,
        with_payload: true,
      }),
    );
    return res.points.map((p, i) => ({ id: String(p.id), rrfRank: i + 1, payload: p.payload as unknown as ChunkPayload }));
  }

  /** All chunk payloads of the tenant (optionally one doc), ordered by doc then position. */
  async listChunks(tenant: TenantContext, docId?: string, withText = false): Promise<{ id: string; payload: ChunkPayload }[]> {
    await this.ensureCollection();
    const filter = this.scope(tenant, docId ? [{ key: "doc_id", match: { value: docId } }] : []);
    const out: { id: string; payload: ChunkPayload }[] = [];
    let offset: string | number | Record<string, unknown> | null | undefined = undefined;
    do {
      const page: Awaited<ReturnType<QdrantClient["scroll"]>> = await this.wrap(
        this.client.scroll(this.cfg.collection, {
          filter,
          limit: 256,
          offset,
          with_payload: withText ? true : { exclude: ["display_text", "contextual_text"] },
          with_vector: false,
        }),
      );
      for (const p of page.points) out.push({ id: String(p.id), payload: p.payload as unknown as ChunkPayload });
      offset = page.next_page_offset ?? undefined;
    } while (offset);
    return out.sort((a, b) => a.payload.doc_id.localeCompare(b.payload.doc_id) || a.payload.position - b.payload.position);
  }

  async deleteDocument(tenant: TenantContext, docId: string): Promise<void> {
    await this.ensureCollection();
    await this.wrap(
      this.client.delete(this.cfg.collection, { wait: true, filter: { must: [{ key: "tenant_id", match: { value: tenant.tenantId } }, { key: "doc_id", match: { value: docId } }] } }),
    );
  }

  async deleteTenant(tenant: TenantContext): Promise<void> {
    await this.ensureCollection();
    await this.wrap(this.client.delete(this.cfg.collection, { wait: true, filter: { must: [{ key: "tenant_id", match: { value: tenant.tenantId } }] } }));
  }

  /** Maintenance sweep across all tenants; callable only from the cron service. */
  async purgeExpired(nowEpochSec: number): Promise<void> {
    await this.ensureCollection();
    await this.wrap(this.client.delete(this.cfg.collection, { wait: true, filter: { must: [{ key: "expires_at", range: { lt: nowEpochSec } }] } }));
  }
}
