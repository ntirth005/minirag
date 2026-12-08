import { CHUNK_HARD_CAP_TOKENS, CHUNK_TARGET_TOKENS, OVERLAP_RATIO } from "../types";
import { estimateTokens } from "./tokenizer";

export interface TablePiece {
  text: string;
  overlapTokens: number;
  charStart: number;
  charEnd: number;
}

/**
 * Tables ≤ 1,000 tokens stay whole. Larger tables are split on row boundaries and every
 * continuation chunk re-injects the header + separator rows so each piece is a valid table.
 */
export function splitTable(text: string): TablePiece[] {
  if (estimateTokens(text) <= CHUNK_HARD_CAP_TOKENS) {
    return [{ text, overlapTokens: 0, charStart: 0, charEnd: text.length }];
  }

  const lines = text.split("\n");
  const offsets: number[] = [];
  let off = 0;
  for (const l of lines) {
    offsets.push(off);
    off += l.length + 1;
  }
  const preamble = `${lines[0]}\n${lines[1]}`;
  const budget = Math.max(100, CHUNK_TARGET_TOKENS - estimateTokens(preamble));
  const overlapTarget = Math.floor(budget * OVERLAP_RATIO);

  const rows = lines.slice(2).map((t, i) => ({ t, tokens: estimateTokens(t), at: offsets[i + 2] }));
  const pieces: TablePiece[] = [];
  let carry: typeof rows = [];
  let idx = 0;

  while (idx < rows.length) {
    // Drop carried rows that would leave no room for at least one new row.
    while (carry.length && carry.reduce((a, r) => a + r.tokens, 0) + rows[idx].tokens > budget) carry.shift();

    const packed = [...carry];
    let tokens = packed.reduce((a, r) => a + r.tokens, 0);
    const firstNew = packed.length;
    while (idx < rows.length && (packed.length === firstNew || tokens + rows[idx].tokens <= budget)) {
      packed.push(rows[idx]);
      tokens += rows[idx].tokens;
      idx++;
    }

    const body = packed.map((r) => r.t).join("\n");
    const overlapText = carry.map((r) => r.t).join("\n");
    pieces.push({
      text: `${preamble}\n${body}`,
      overlapTokens: carry.length ? estimateTokens(overlapText) : 0,
      charStart: packed[0].at,
      charEnd: packed[packed.length - 1].at + packed[packed.length - 1].t.length,
    });

    if (idx >= rows.length) break;
    const maxCarry = Math.max(1, Math.floor(packed.length * 0.3));
    carry = [];
    let sum = 0;
    for (let k = packed.length - 1; k >= firstNew - 0 && carry.length < maxCarry; k--) {
      carry.unshift(packed[k]);
      sum += packed[k].tokens;
      if (sum >= overlapTarget) break;
    }
  }
  return pieces;
}
