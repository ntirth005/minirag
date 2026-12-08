import type { ChunkPayload } from "@/domain/types";

export interface SourceView {
  citation_index: number;
  cited: boolean;
  chunk_id: string;
  doc_id: string;
  title: string;
  source: string;
  section: string;
  position: number;
  content_type: ChunkPayload["content_type"];
  language: string | null;
  token_count: number;
  overlap_percent: number;
  rrf_rank: number;
  rerank_score: number;
  snippet: string;
}

export type ConfidenceBand = "high" | "low" | "none";

export interface QueryResponse {
  request_id: string;
  grounded: boolean;
  no_answer_reason: "low_retrieval_confidence" | "llm_insufficient_evidence" | null;
  answer: string;
  cited_indices: number[];
  sources: SourceView[];
  telemetry: {
    model_used: string | null;
    fallback_triggered: boolean;
    top_confidence_pct: number;
    confidence_band: ConfidenceBand;
    retrieved_count: number;
    reranked_count: number;
    citations_repaired: number;
    timing_ms: Record<"embed_ms" | "retrieve_ms" | "rerank_ms" | "llm_ms" | "audit_ms" | "total_ms", number>;
    tokens: Record<"embed_tokens" | "rerank_tokens" | "llm_prompt_tokens" | "llm_completion_tokens", number>;
    estimated_cost_usd: Record<"embedding" | "rerank" | "llm" | "total", number>;
  };
}
