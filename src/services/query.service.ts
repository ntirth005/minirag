import { randomUUID } from "node:crypto";
import { trace } from "@opentelemetry/api";
import { auditAnswer } from "@/domain/citations/auditor";
import { buildPrompt } from "@/domain/citations/prompt-builder";
import { dropNearDuplicates } from "@/domain/retrieval/diversity";
import { estimateTokens } from "@/domain/chunking/tokenizer";
import { embedCostUsd, llmCostUsd, rerankCostUsd, roundUsd } from "@/domain/telemetry/cost-estimator";
import type { TenantContext } from "@/domain/types";
import type { Container } from "@/infra/container";
import { logger } from "@/infra/logger";
import type { RetrievedChunk } from "@/infra/qdrant.adapter";
import type { ConfidenceBand, QueryResponse, SourceView } from "./pipeline-types";

export interface QueryThresholds {
  minScore: number;
  keepScore: number;
  warnScore: number;
}

export interface QueryInput {
  query: string;
  topK: number;
  docIds?: string[];
}

export const NO_ANSWER_TEXT = "I could not find sufficient evidence in your uploaded documents to answer this question.";

const tracer = trace.getTracer("minirag");
const ms = (t0: number) => Math.round(performance.now() - t0);

function view(c: RetrievedChunk, index: number, score: number, cited: boolean): SourceView {
  const p = c.payload;
  return {
    citation_index: index,
    cited,
    chunk_id: c.id,
    doc_id: p.doc_id,
    title: p.title,
    source: p.source,
    section: p.section,
    position: p.position,
    content_type: p.content_type,
    language: p.language,
    token_count: p.token_count,
    overlap_percent: p.overlap_percent,
    rrf_rank: c.rrfRank,
    rerank_score: Math.round(score * 1000) / 1000,
    snippet: p.display_text.slice(0, 280),
  };
}

export class QueryService {
  constructor(
    private c: Container,
    private th: QueryThresholds,
  ) {}

  query(tenant: TenantContext, input: QueryInput, signal?: AbortSignal): Promise<QueryResponse> {
    return tracer.startActiveSpan("query", async (span) => {
      try {
        return await this.run(tenant, input, signal);
      } finally {
        span.end();
      }
    });
  }

  private async run(tenant: TenantContext, input: QueryInput, signal?: AbortSignal): Promise<QueryResponse> {
    const t0 = performance.now();
    const requestId = randomUUID();

    let t = performance.now();
    const emb = await this.c.jina.embed([input.query], "retrieval.query", signal);
    const embed_ms = ms(t);

    t = performance.now();
    const fused = await this.c.qdrant.hybridSearch(tenant, emb.vectors[0], input.query, input.docIds, 20);
    const candidates = dropNearDuplicates(fused, (r) => r.payload.doc_id, (r) => r.payload.display_text);
    const retrieve_ms = ms(t);

    t = performance.now();
    const rr = await this.c.jina.rerank(input.query, candidates.map((r) => r.payload.contextual_text), input.topK, signal);
    const rerank_ms = ms(t);
    const rerankTokens = rr.tokens || candidates.reduce((a, r) => a + estimateTokens(r.payload.contextual_text), 0);
    const ranked = rr.hits.map((h) => ({ chunk: candidates[h.index], score: h.score }));
    const top = ranked[0]?.score ?? 0;

    const base = {
      request_id: requestId,
      sources: ranked.map((r, i) => view(r.chunk, i + 1, r.score, false)),
    };
    const baseTelemetry = {
      top_confidence_pct: Math.round(top * 100),
      retrieved_count: fused.length,
      reranked_count: ranked.length,
    };
    const embedCost = roundUsd(embedCostUsd(emb.tokens));
    const rerankCost = roundUsd(rerankCostUsd(rerankTokens));
    const finish = (r: Omit<QueryResponse, "request_id" | "sources" | "telemetry"> & { sources?: SourceView[]; tel: Partial<QueryResponse["telemetry"]> & Pick<QueryResponse["telemetry"], "model_used" | "confidence_band" | "timing_ms" | "tokens" | "estimated_cost_usd"> }): QueryResponse => {
      const { tel, sources, ...rest } = r;
      return {
        ...rest,
        request_id: requestId,
        sources: sources ?? base.sources,
        telemetry: { fallback_triggered: false, citations_repaired: 0, ...baseTelemetry, ...tel },
      };
    };
    const timing = (llm_ms: number, audit_ms: number) => ({ embed_ms, retrieve_ms, rerank_ms, llm_ms, audit_ms, total_ms: ms(t0) });

    // Layer 1 — pre-LLM confidence gate.
    if (ranked.length === 0 || top < this.th.minScore) {
      logger.info({ request_id: requestId, top_rerank_score: top, threshold: this.th.minScore }, "query.short_circuited");
      return finish({
        grounded: false,
        no_answer_reason: "low_retrieval_confidence",
        answer: NO_ANSWER_TEXT,
        cited_indices: [],
        tel: {
          model_used: null,
          confidence_band: "none",
          timing_ms: timing(0, 0),
          tokens: { embed_tokens: emb.tokens, rerank_tokens: rerankTokens, llm_prompt_tokens: 0, llm_completion_tokens: 0 },
          estimated_cost_usd: { embedding: embedCost, rerank: rerankCost, llm: 0, total: roundUsd(embedCost + rerankCost) },
        },
      });
    }

    const kept = ranked.filter((r) => r.score >= this.th.keepScore);
    const prompt = buildPrompt(
      input.query,
      kept.map((r) => ({ title: r.chunk.payload.title, section: r.chunk.payload.section, contentType: r.chunk.payload.content_type, text: r.chunk.payload.display_text })),
    );
    t = performance.now();
    const llm = await this.c.groq.complete(prompt.system, prompt.user, signal);
    const llm_ms = ms(t);

    t = performance.now();
    const audit = auditAnswer(llm.content, kept.length);
    const audit_ms = ms(t);

    const llmCost = llmCostUsd(llm.model, llm.promptTokens, llm.completionTokens);
    const band: ConfidenceBand = audit.grounded ? (top < this.th.warnScore ? "low" : "high") : "none";
    const cited = new Set(audit.citedIndices);
    logger.info({ request_id: requestId, grounded: audit.grounded, model_used: llm.model, top_rerank_score: top, citations_repaired: audit.citationsRepaired }, "query.completed");

    return finish({
      grounded: audit.grounded,
      no_answer_reason: audit.noAnswerReason,
      answer: audit.grounded ? audit.answer : NO_ANSWER_TEXT,
      cited_indices: audit.citedIndices,
      sources: ranked.map((r, i) => view(r.chunk, i + 1, r.score, cited.has(i + 1))),
      tel: {
        model_used: llm.model,
        fallback_triggered: llm.fallbackTriggered,
        confidence_band: band,
        citations_repaired: audit.citationsRepaired,
        timing_ms: timing(llm_ms, audit_ms),
        tokens: { embed_tokens: emb.tokens, rerank_tokens: rerankTokens, llm_prompt_tokens: llm.promptTokens, llm_completion_tokens: llm.completionTokens },
        estimated_cost_usd: {
          embedding: embedCost,
          rerank: rerankCost,
          llm: roundUsd(llmCost.usd),
          total: roundUsd(embedCost + rerankCost + llmCost.usd),
        },
      },
    });
  }
}
