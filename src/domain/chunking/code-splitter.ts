import { CHUNK_HARD_CAP_TOKENS, CHUNK_TARGET_TOKENS, OVERLAP_RATIO } from "../types";
import { estimateTokens } from "./tokenizer";

export interface CodePiece {
  text: string;
  overlapTokens: number;
  charStart: number;
  charEnd: number;
}

const RESERVED = 30; // fence markers + continuation comment
const SIGNATURE = /^\s*(export\s+)?(default\s+)?(async\s+)?(class|interface|function|def|module|struct|impl|fn|type)\b/;

function commentPrefix(lang: string): string | null {
  if (lang === "json") return null;
  if (["python", "py", "yaml", "yml", "bash", "sh", "shell", "ruby", "rb", "toml"].includes(lang)) return "#";
  if (lang === "sql") return "--";
  return "//";
}

/**
 * Fenced code ≤ 1,000 tokens (and every mermaid block) stays atomic. Larger blocks are split on
 * whole lines, preferring blank/dedented cut points, with line-aligned overlap and repaired fences.
 */
export function splitCode(text: string, language: string): CodePiece[] {
  const atomic = (): CodePiece[] => [{ text, overlapTokens: 0, charStart: 0, charEnd: text.length }];
  if (language === "mermaid" || estimateTokens(text) <= CHUNK_HARD_CAP_TOKENS) return atomic();

  const all = text.split("\n");
  const open = all[0];
  const closed = all.length > 1 && /^\s*(`{3,}|~{3,})\s*$/.test(all[all.length - 1]);
  const body = all.slice(1, closed ? all.length - 1 : all.length);
  const fenceOpen = "```" + (language === "plaintext" ? "" : language);
  void open;

  // Hard-split pathological single lines so every line fits a chunk.
  const maxLineTokens = Math.floor((CHUNK_TARGET_TOKENS - RESERVED) / 2);
  const lines: string[] = [];
  for (const l of body) {
    if (estimateTokens(l) <= maxLineTokens) lines.push(l);
    else for (let p = 0; p < l.length; p += maxLineTokens * 3) lines.push(l.slice(p, p + maxLineTokens * 3));
  }
  const toks = lines.map((l) => estimateTokens(l));

  const budget = CHUNK_TARGET_TOKENS - RESERVED;
  const overlapTarget = Math.floor(CHUNK_TARGET_TOKENS * OVERLAP_RATIO);
  const comment = commentPrefix(language);
  const anchor = lines.slice(0, 2).find((l) => SIGNATURE.test(l));

  const pieces: CodePiece[] = [];
  let newFrom = 0;
  let from = 0;
  while (newFrom < lines.length) {
    let tokens = 0;
    for (let k = from; k < newFrom; k++) tokens += toks[k];
    let end = newFrom;
    let cut = -1; // preferred cut within the last 15% of the budget
    while (end < lines.length && (end === newFrom || tokens + toks[end] <= budget)) {
      tokens += toks[end];
      end++;
      if (tokens >= budget * 0.85 && end < lines.length) {
        const next = lines[end];
        if (next.trim() === "" || !/^( {3,}|\t)/.test(next)) cut = end;
      }
    }
    if (end < lines.length && cut > newFrom) end = cut;

    const head: string[] = [fenceOpen];
    if (comment && from > 0) {
      head.push(`${comment} [Continued from lines ${from + 1}-${newFrom}]`);
      if (anchor && !lines.slice(from, end).includes(anchor)) head.push(`${comment} in: ${anchor.trim().slice(0, 100)}`);
    }
    const slice = lines.slice(from, end);
    const piece = [...head, ...slice, "```"].join("\n");
    pieces.push({
      text: piece,
      overlapTokens: from < newFrom ? estimateTokens(lines.slice(from, newFrom).join("\n")) : 0,
      charStart: 0,
      charEnd: text.length,
    });
    if (end >= lines.length) break;

    let carry = end;
    let carried = 0;
    while (carry - 1 > newFrom && carried + toks[carry - 1] <= overlapTarget) {
      carry--;
      carried += toks[carry];
    }
    from = carry;
    newFrom = end;
  }
  return pieces;
}
