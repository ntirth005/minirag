/** Rates in USD per 1M tokens. Re-verify against provider pricing pages before release. */
export const PRICING_VERIFIED_ON = "2026-12-08";

export const JINA_USD_PER_M = 0.05;

export const GROQ_USD_PER_M: Record<string, { input: number; output: number }> = {
  "openai/gpt-oss-20b": { input: 0.17, output: 0.36 },
  "openai/gpt-oss-120b": { input: 0.33, output: 0.71 },
  "qwen/qwen3.8-27b": { input: 0.8, output: 4.0 },
};

const perToken = (usdPerM: number, tokens: number) => (usdPerM * tokens) / 1_000_000;

export function embedCostUsd(tokens: number): number {
  return perToken(JINA_USD_PER_M, tokens);
}

export function rerankCostUsd(tokens: number): number {
  return perToken(JINA_USD_PER_M, tokens);
}

/** Unknown models cost 0 and are flagged by `known: false` so the UI never invents a price. */
export function llmCostUsd(model: string, tokensIn: number, tokensOut: number): { usd: number; known: boolean } {
  const r = GROQ_USD_PER_M[model];
  if (!r) return { usd: 0, known: false };
  return { usd: perToken(r.input, tokensIn) + perToken(r.output, tokensOut), known: true };
}

/** Rounds to micro-dollars for display and logs. */
export function roundUsd(usd: number): number {
  return Math.round(usd * 1e6) / 1e6;
}
