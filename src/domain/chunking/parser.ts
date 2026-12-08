import type { Block } from "../types";

const HEADING = /^ {0,3}(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$/;
const FENCE_OPEN = /^ {0,3}(`{3,}|~{3,})[ \t]*([^\s`]*)/;
const TABLE_SEP = /^\s*\|?(\s*:?-+:?\s*\|)+\s*:?-+:?\s*\|?\s*$/;

/**
 * Single-pass O(N) line scanner that classifies a normalized document into ordered
 * heading | prose | table | code blocks. Headings and pipes inside fences are never parsed.
 */
export function parseBlocks(text: string): Block[] {
  const lines: { s: string; start: number; end: number }[] = [];
  let off = 0;
  for (const s of text.split("\n")) {
    lines.push({ s, start: off, end: off + s.length });
    off += s.length + 1;
  }

  const blocks: Block[] = [];
  const stack: string[] = [];
  const section = () => stack.join(" > ");

  let para: number[] = []; // line indexes of the open paragraph
  const flushPara = () => {
    if (!para.length) return;
    const start = lines[para[0]].start;
    const end = lines[para[para.length - 1]].end;
    blocks.push({ type: "prose", text: text.slice(start, end), section: section(), language: null, start, end });
    para = [];
  };

  let i = 0;
  while (i < lines.length) {
    const line = lines[i].s;

    const fence = FENCE_OPEN.exec(line);
    if (fence) {
      flushPara();
      const marker = fence[1];
      const lang = fence[2] ? fence[2].toLowerCase() : "plaintext";
      let j = i + 1;
      while (j < lines.length) {
        const t = lines[j].s.trim();
        if (t.length >= marker.length && t[0] === marker[0] && t === t[0].repeat(t.length)) break;
        j++;
      }
      const last = Math.min(j, lines.length - 1); // unclosed fences close at EOF
      const start = lines[i].start;
      const end = lines[last].end;
      blocks.push({ type: "code", text: text.slice(start, end), section: section(), language: lang, start, end });
      i = last + 1;
      continue;
    }

    const heading = HEADING.exec(line);
    if (heading) {
      flushPara();
      stack.length = Math.min(stack.length, heading[1].length - 1);
      stack.push(heading[2].trim());
      blocks.push({
        type: "heading",
        text: line,
        section: section(),
        language: null,
        start: lines[i].start,
        end: lines[i].end,
      });
      i++;
      continue;
    }

    if (line.includes("|") && i + 1 < lines.length && TABLE_SEP.test(lines[i + 1].s)) {
      flushPara();
      let j = i + 2;
      while (j < lines.length && lines[j].s.trim() !== "" && lines[j].s.includes("|")) j++;
      const start = lines[i].start;
      const end = lines[j - 1].end;
      blocks.push({ type: "table", text: text.slice(start, end), section: section(), language: null, start, end });
      i = j;
      continue;
    }

    if (line.trim() === "") flushPara();
    else para.push(i);
    i++;
  }
  flushPara();
  return blocks;
}
