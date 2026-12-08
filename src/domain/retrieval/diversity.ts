export const JACCARD_THRESHOLD = 0.85;

const tokenSet = (text: string): Set<string> => new Set(text.toLowerCase().match(/[\p{L}\p{N}_]+/gu) ?? []);

export function jaccard(a: Set<string>, b: Set<string>): number {
  if (a.size === 0 && b.size === 0) return 1;
  let inter = 0;
  for (const t of a) if (b.has(t)) inter++;
  return inter / (a.size + b.size - inter);
}

/**
 * MMR-style diversity guard applied to rank-ordered fused candidates: drops a candidate from the
 * same document whose token-set Jaccard similarity to an already accepted candidate exceeds 0.85.
 */
export function dropNearDuplicates<T>(items: T[], docOf: (t: T) => string, textOf: (t: T) => string): T[] {
  const kept: { item: T; doc: string; set: Set<string> }[] = [];
  for (const item of items) {
    const doc = docOf(item);
    const set = tokenSet(textOf(item));
    if (kept.some((k) => k.doc === doc && jaccard(k.set, set) > JACCARD_THRESHOLD)) continue;
    kept.push({ item, doc, set });
  }
  return kept.map((k) => k.item);
}
