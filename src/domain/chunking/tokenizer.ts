/**
 * Deterministic token estimator with zero native dependencies.
 * Blends a word-based estimate (prose) with a char-based one (code, punctuation, URLs).
 * Estimates are intentionally slightly conservative; they gate chunk size, not billing.
 */
export function estimateTokens(text: string): number {
  if (text.length === 0) return 0;
  const words = text.trim().split(/\s+/).filter(Boolean).length;
  const byWords = words * 1.33;
  const byChars = text.length / 4;
  return Math.max(1, Math.ceil((byWords + byChars) / 2));
}
