const FENCE_LINE = /^\s{0,3}(`{3,}|~{3,})/;

/**
 * Strips NUL bytes and BOM, normalizes line endings, and trims trailing whitespace
 * on every line outside fenced code (code whitespace is significant).
 */
export function normalizeText(input: string): string {
  const text = input.replace(/\u0000/g, "").replace(/^﻿/, "").replace(/\r\n?/g, "\n");
  let fence: { char: string; len: number } | null = null;
  return text
    .split("\n")
    .map((line) => {
      const m = FENCE_LINE.exec(line);
      if (fence) {
        if (m && m[1][0] === fence.char && m[1].length >= fence.len && line.trim() === m[1]) fence = null;
        return line;
      }
      if (m) fence = { char: m[1][0], len: m[1].length };
      return line.replace(/[ \t]+$/, "");
    })
    .join("\n");
}
