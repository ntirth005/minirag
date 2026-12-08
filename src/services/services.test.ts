import { describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import type { Container } from "@/infra/container";
import type { ChunkPayload, TenantContext } from "@/domain/types";
import { IngestionService } from "./ingestion.service";
import { QueryService } from "./query.service";

vi.mock("@/infra/logger", () => ({ logger: { info: vi.fn(), warn: vi.fn(), error: vi.fn() } }));

const tenant: TenantContext = { tenantId: "t1", expiresAt: 9_999_999_999 };

function fakeContainer(opts: { score: number; llm?: string }) {
  const stored: { id: string; payload: ChunkPayload }[] = [];
  const llm = vi.fn(async () => ({ content: opts.llm ?? "Answer [1][9].", model: "openai/gpt-oss-20b", fallbackTriggered: false, promptTokens: 100, completionTokens: 10 }));
  const c = {
    jina: {
      embed: vi.fn(async (t: string[]) => ({ vectors: t.map(() => [0]), tokens: t.length })),
      rerank: vi.fn(async (_q: string, docs: string[], n: number) => ({
        hits: docs.slice(0, n).map((_, i) => ({ index: i, score: opts.score - i * 0.01 })),
        tokens: 100,
      })),
    },
    qdrant: {
      listChunks: vi.fn(async () => stored),
      upsert: vi.fn(async (_t: TenantContext, pts: { id: string; payload: ChunkPayload }[]) => void stored.push(...pts)),
      hybridSearch: vi.fn(async () => stored.map((s, i) => ({ id: s.id, rrfRank: i + 1, payload: s.payload }))),
    },
    groq: { complete: llm },
  } as unknown as Container;
  return { c, llm, stored };
}

const th = { minScore: 0.25, keepScore: 0.2, warnScore: 0.5 };
const sample = readFileSync("src/data/sample-corpus.md", "utf8");

describe("ingestion service", () => {
  it("chunks, embeds and upserts with linked ids, then deduplicates", async () => {
    const { c, stored } = fakeContainer({ score: 0.9 });
    const svc = new IngestionService(c);
    const r = await svc.ingest(tenant, { source: "s.md", text: sample });
    expect(r.stats.chunk_count).toBe(stored.length);
    expect(stored[0].payload.prev_chunk_id).toBeNull();
    expect(stored[1].payload.prev_chunk_id).toBe(stored[0].id);
    expect(stored.every((s) => s.payload.tenant_id === "t1")).toBe(true);
    const again = await svc.ingest(tenant, { source: "s.md", text: sample });
    expect(again.stats.deduplicated).toBe(true);
    expect(again.doc_id).toBe(r.doc_id);
  });
});

describe("query service", () => {
  it("short-circuits below the confidence gate without calling the LLM", async () => {
    const { c, llm } = fakeContainer({ score: 0.1 });
    await new IngestionService(c).ingest(tenant, { source: "s.md", text: sample });
    const r = await new QueryService(c, th).query(tenant, { query: "pricing?", topK: 5 });
    expect(r.grounded).toBe(false);
    expect(r.no_answer_reason).toBe("low_retrieval_confidence");
    expect(r.telemetry.timing_ms.llm_ms).toBe(0);
    expect(r.telemetry.estimated_cost_usd.llm).toBe(0);
    expect(llm).not.toHaveBeenCalled();
  });

  it("answers, audits hallucinated citations and flags cited sources", async () => {
    const { c } = fakeContainer({ score: 0.9 });
    await new IngestionService(c).ingest(tenant, { source: "s.md", text: sample });
    const r = await new QueryService(c, th).query(tenant, { query: "replication?", topK: 3 });
    expect(r.grounded).toBe(true);
    expect(r.answer).toBe("Answer [1].");
    expect(r.telemetry.citations_repaired).toBe(1);
    expect(r.telemetry.confidence_band).toBe("high");
    expect(r.sources.filter((s) => s.cited).map((s) => s.citation_index)).toEqual([1]);
    expect(r.sources).toHaveLength(3);
  });

  it("marks low-confidence answers and honours the model's no-answer sentinel", async () => {
    const low = fakeContainer({ score: 0.3 });
    await new IngestionService(low.c).ingest(tenant, { source: "s.md", text: sample });
    expect((await new QueryService(low.c, th).query(tenant, { query: "q?", topK: 2 })).telemetry.confidence_band).toBe("low");

    const none = fakeContainer({ score: 0.9, llm: "INSUFFICIENT_EVIDENCE" });
    await new IngestionService(none.c).ingest(tenant, { source: "s.md", text: sample });
    const r = await new QueryService(none.c, th).query(tenant, { query: "q?", topK: 2 });
    expect(r.grounded).toBe(false);
    expect(r.no_answer_reason).toBe("llm_insufficient_evidence");
  });
});
