import { EMBED_DIM } from "@/domain/types";
import { fetchWithTimeout, UpstreamError } from "./http";

export interface EmbedResult {
  vectors: number[][];
  tokens: number;
}
export interface RerankHit {
  index: number;
  score: number;
}
export interface RerankResult {
  hits: RerankHit[];
  tokens: number;
}

export interface JinaConfig {
  apiKey: string;
  embedModel: string;
  rerankModel: string;
}

const BASE = "https://api.jina.ai/v1";
const EMBED_BATCH = 64;

export class JinaAdapter {
  constructor(private cfg: JinaConfig) {}

  private async post<T>(path: string, body: unknown, timeoutMs: number, signal?: AbortSignal): Promise<T> {
    let res: Response;
    try {
      res = await fetchWithTimeout(`${BASE}${path}`, {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${this.cfg.apiKey}` },
        body: JSON.stringify(body),
        timeoutMs,
        signal,
      });
    } catch (e) {
      throw new UpstreamError("jina", e instanceof Error ? e.message : "network error");
    }
    if (!res.ok) throw new UpstreamError("jina", `HTTP ${res.status} ${(await res.text()).slice(0, 200)}`, res.status);
    return (await res.json()) as T;
  }

  async embed(texts: string[], task: "retrieval.passage" | "retrieval.query", signal?: AbortSignal): Promise<EmbedResult> {
    const vectors: number[][] = [];
    let tokens = 0;
    for (let i = 0; i < texts.length; i += EMBED_BATCH) {
      const data = await this.post<{ data: { index: number; embedding: number[] }[]; usage?: { total_tokens?: number } }>(
        "/embeddings",
        {
          model: this.cfg.embedModel,
          task,
          dimensions: EMBED_DIM,
          normalized: true,
          input: texts.slice(i, i + EMBED_BATCH),
        },
        task === "retrieval.query" ? 10_000 : 20_000,
        signal,
      );
      for (const d of [...data.data].sort((a, b) => a.index - b.index)) vectors.push(d.embedding);
      tokens += data.usage?.total_tokens ?? 0;
    }
    if (vectors.length !== texts.length) throw new UpstreamError("jina", "embedding count mismatch");
    return { vectors, tokens };
  }

  async rerank(query: string, documents: string[], topN: number, signal?: AbortSignal): Promise<RerankResult> {
    if (documents.length === 0) return { hits: [], tokens: 0 };
    const data = await this.post<{ results: { index: number; relevance_score: number }[]; usage?: { total_tokens?: number } }>(
      "/rerank",
      { model: this.cfg.rerankModel, query, documents, top_n: topN, return_documents: false },
      15_000,
      signal,
    );
    return {
      hits: data.results.map((r) => ({ index: r.index, score: r.relevance_score })).sort((a, b) => b.score - a.score),
      tokens: data.usage?.total_tokens ?? 0,
    };
  }
}
