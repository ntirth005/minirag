import { INSUFFICIENT_EVIDENCE } from "./prompt-builder";

export interface AuditResult {
  answer: string;
  grounded: boolean;
  noAnswerReason: "llm_insufficient_evidence" | null;
  citedIndices: number[];
  citationsRepaired: number;
}

/**
 * Deterministic post-generation audit: honours the INSUFFICIENT_EVIDENCE sentinel,
 * normalises `[1, 2]` to `[1][2]`, and strips markers that point at non-existent sources.
 */
export function auditAnswer(output: string, passedSources: number): AuditResult {
  const trimmed = output.trim();
  if (trimmed.includes(INSUFFICIENT_EVIDENCE)) {
    return { answer: "", grounded: false, noAnswerReason: "llm_insufficient_evidence", citedIndices: [], citationsRepaired: 0 };
  }

  const grouped = trimmed.replace(/\[(\d+(?:\s*,\s*\d+)+)\]/g, (_m, g: string) =>
    g.split(",").map((n) => `[${n.trim()}]`).join(""),
  );

  const cited = new Set<number>();
  let repaired = 0;
  const cleaned = grouped
    .replace(/\[(\d+)\]/g, (_m, n: string) => {
      const k = Number(n);
      if (k >= 1 && k <= passedSources) {
        cited.add(k);
        return `[${k}]`;
      }
      repaired++;
      return "";
    })
    .replace(/[ \t]{2,}/g, " ")
    .replace(/ +([.,;:!?])/g, "$1");

  return {
    answer: cleaned,
    grounded: true,
    noAnswerReason: null,
    citedIndices: [...cited].sort((a, b) => a - b),
    citationsRepaired: repaired,
  };
}
