import { CHUNK_HARD_CAP_TOKENS, CHUNK_TARGET_TOKENS, OVERLAP_RATIO } from "../types";
import { estimateTokens } from "./tokenizer";

export interface Piece {
  text: string;
  overlapTokens: number;
  /** Offsets relative to the start of the run's source text. */
  charStart: number;
  charEnd: number;
}

interface Unit {
  text: string;
  tokens: number;
  start: number;
  end: number;
}

const SENTENCE_END = /(?<=[.!?])\s+/g;

/** Splits text into sentence-ish units with exact source offsets. */
function toUnits(text: string, base: number, maxTokens: number): Unit[] {
  const out: Unit[] = [];
  const push = (start: number, end: number) => {
    const t = text.slice(start, end);
    if (!t.trim()) return;
    const tokens = estimateTokens(t);
    if (tokens <= maxTokens) {
      out.push({ text: t, tokens, start: base + start, end: base + end });
      return;
    }
    // Oversized sentence: fall back to whitespace-token splitting.
    const words = /\S+\s*/g;
    let from = start;
    let acc = 0;
    let m: RegExpExecArray | null;
    const slice = t;
    while ((m = words.exec(slice))) {
      const wt = estimateTokens(m[0]);
      if (acc + wt > maxTokens && acc > 0) {
        out.push({ text: text.slice(from, start + m.index), tokens: acc, start: base + from, end: base + start + m.index });
        from = start + m.index;
        acc = 0;
      }
      acc += wt;
    }
    if (from < end) {
      const tail = text.slice(from, end);
      out.push({ text: tail, tokens: estimateTokens(tail), start: base + from, end: base + end });
    }
  };

  let last = 0;
  let m: RegExpExecArray | null;
  SENTENCE_END.lastIndex = 0;
  while ((m = SENTENCE_END.exec(text))) {
    push(last, m.index);
    last = m.index + m[0].length;
  }
  push(last, text.length);
  return out;
}

/**
 * Packs a run of contiguous prose (one section, paragraphs joined by their original
 * separators) into chunks of ≤ 900 tokens, carrying ~12% trailing sentences forward.
 * Every piece is a contiguous slice of the source, so offsets are exact.
 */
export function splitProse(text: string): Piece[] {
  const overlapTarget = Math.floor(CHUNK_TARGET_TOKENS * OVERLAP_RATIO);
  const units = toUnits(text, 0, CHUNK_TARGET_TOKENS - overlapTarget);
  if (!units.length) return [];

  const pieces: Piece[] = [];
  let from = 0; // first unit index in the current chunk (including carried overlap)
  let newFrom = 0; // first non-overlap unit index
  while (newFrom < units.length) {
    let tokens = 0;
    for (let k = from; k < newFrom; k++) tokens += units[k].tokens;
    let end = newFrom;
    while (end < units.length && (end === newFrom || tokens + units[end].tokens <= CHUNK_TARGET_TOKENS)) {
      tokens += units[end].tokens;
      end++;
    }
    const start = units[from].start;
    const stop = units[end - 1].end;
    const body = text.slice(start, stop);
    const overlapText = from < newFrom ? text.slice(start, units[newFrom - 1].end) : "";
    pieces.push({
      text: body,
      overlapTokens: overlapText ? estimateTokens(overlapText) : 0,
      charStart: start,
      charEnd: stop,
    });
    if (end >= units.length) break;

    // Choose carried units: trailing sentences totalling ≤ overlapTarget.
    let carry = end;
    let carried = 0;
    while (carry - 1 > newFrom && carried + units[carry - 1].tokens <= overlapTarget) {
      carry--;
      carried += units[carry].tokens;
    }
    // Guard the hard cap: overlap + next unit must fit.
    while (carry < end && carried + units[end].tokens > CHUNK_HARD_CAP_TOKENS) {
      carried -= units[carry].tokens;
      carry++;
    }
    from = carry;
    newFrom = end;
  }
  return pieces;
}

export { CHUNK_HARD_CAP_TOKENS };
