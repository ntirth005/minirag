import type { Block, ChunkDocumentOptions, ChunkDraft, ContentType } from "../types";
import { normalizeText } from "./normalize";
import { parseBlocks } from "./parser";
import { splitCode } from "./code-splitter";
import { splitProse } from "./prose-splitter";
import { splitTable } from "./table-splitter";
import { estimateTokens } from "./tokenizer";

const MAX_BREADCRUMB_CHARS = 160;

function contextualize(title: string, section: string, type: ContentType, display: string): string {
  const crumb = (section || title).slice(0, MAX_BREADCRUMB_CHARS);
  return `[Document: ${title} | Section: ${crumb} | Type: ${type}]\n\n${display}`;
}

/**
 * Structure-aware, section-bounded chunking. Prose runs under one heading are packed with 12%
 * overlap; tables and fenced code are emitted atomically unless they exceed the hard ceiling.
 */
export function chunkDocument(raw: string, opts: ChunkDocumentOptions): ChunkDraft[] {
  const text = normalizeText(raw);
  const blocks = parseBlocks(text);
  const drafts: Omit<ChunkDraft, "position">[] = [];

  const emit = (
    section: string,
    contentType: ContentType,
    language: string | null,
    display: string,
    overlapTokens: number,
    charStart: number,
    charEnd: number,
  ) => {
    const tokenCount = estimateTokens(display);
    drafts.push({
      section,
      contentType,
      language,
      displayText: display,
      contextualText: contextualize(opts.title, section, contentType, display),
      tokenCount,
      overlapTokens,
      overlapPercent: tokenCount ? Math.round((overlapTokens / tokenCount) * 100) : 0,
      charStart,
      charEnd,
    });
  };

  let i = 0;
  while (i < blocks.length) {
    const b = blocks[i];
    if (b.type === "heading") {
      i++;
      continue;
    }
    if (b.type === "prose") {
      // Coalesce adjacent prose paragraphs of the same section (headings or other blocks break the run).
      const run: Block[] = [b];
      while (i + 1 < blocks.length && blocks[i + 1].type === "prose" && blocks[i + 1].section === b.section) {
        run.push(blocks[++i]);
      }
      const start = run[0].start;
      const runText = text.slice(start, run[run.length - 1].end);
      for (const p of splitProse(runText)) emit(b.section, "prose", null, p.text, p.overlapTokens, start + p.charStart, start + p.charEnd);
    } else if (b.type === "table") {
      for (const p of splitTable(b.text)) emit(b.section, "table", null, p.text, p.overlapTokens, b.start + p.charStart, b.start + p.charEnd);
    } else {
      for (const p of splitCode(b.text, b.language ?? "plaintext")) {
        emit(b.section, "code", b.language, p.text, p.overlapTokens, b.start + p.charStart, b.start + p.charEnd);
      }
    }
    i++;
  }
  return drafts.map((d, position) => ({ position, ...d }));
}
