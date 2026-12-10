# 02 — Chunking and retrieval

## Chunk size and overlap

| Parameter | Value | Why |
| :-- | :-- | :-- |
| Minimum | 600 tokens (`CHUNK_MIN_TOKENS`) | Chunks below this are merged with a neighbouring small chunk, across headings, while the result stays within the target. `0` turns it off |
| Target | 900 tokens (`CHUNK_TARGET_TOKENS`) | Blocks (and small sections) are merged up to this size and long prose is packed to it |
| Hard cap | 1,200 tokens (`CHUNK_HARD_CAP_TOKENS`) | The ceiling for any chunk **including its overlap**; tables and code stay whole up to it. Must be at least target + 100 |
| In-section overlap | 12% (about 108 tokens) | Sentences, rows or lines carried between the pieces of a section that had to be split |
| Neighbour overlap | up to about 6% of the chunk per side, as whole sentences or lines (so usually 4–6%, and only on a side that has a neighbour; the first chunk has none before it, the last none after) | Taken from the end of the previous chunk and the start of the next one, **across section boundaries**; shrunk so the chunk still fits the hard cap. Skipped on a side that already has in-section overlap, and on a side whose share would be under 8 tokens (no padded floor, so a tiny chunk never reaches 30%+) |

Inside a section, blocks that were not split (a paragraph, the table and the code that follow it) are **merged** into one chunk while the total stays within the target. Then chunks still under the minimum are merged with a neighbour **across headings** (only unsplit chunks, never beyond the target); the chunk's `section` lists every section it covers, joined with ` | `, and the heading lines stay inside the text. A section that is already large is never merged. A small chunk can still remain at the end of a document or next to a large section that cannot take it. A section's small final block (under 150 tokens) may stretch a chunk up to the hard cap instead of becoming an orphan (the lookahead). A merged chunk of mixed blocks has `content_type: "mixed"` and keeps its `block_types`.

The bundled sample (about 1,230 tokens) becomes 2 chunks of 618 and 687 tokens with 4–5% overlap (it was 7 chunks of 64–415 tokens before merging). On a synthetic 35-section document with many tiny sections the result was 12 chunks of 685–993 tokens with 4–11% overlap.

**What the encoders see.** `contextual_text` is `[Document: title | Section: path | Type: kinds]` followed by the full chunk text (overlap included). It is what the bi-encoder embeds, BM25 indexes and the cross-encoder reranks. The inspector preview shows the body only and does not display the header, because it is not text from the document: for a Markdown file it is built from the `#` headings, and for a PDF or pasted text, which have no headings, it falls back to the file name. The LLM prompt is built from `display_text` plus each chunk's title, section and type in its own format, so the header text itself is not repeated there. For a chunk that covers several sections the path lists the first in full and the rest without their shared prefix, capped at 240 characters.

**Overlap is real chunk text.** The borrowed sentences (or whole words with a `…` when no whole sentence fits, or lines for code and tables) are part of `display_text`, so they are embedded, BM25-indexed, reranked, sent to the LLM and cited like the rest. `overlap_before` and `overlap_after` store them separately only so the chunk inspector can draw them dotted; `overlap_tokens` and `overlap_percent` count everything borrowed. Because a neighbour's sentence can appear in two chunks, the same text can occasionally reach the prompt twice.

**Token estimator** (`domain/chunking/tokenizer.py`): `ceil((words × 1.33 + chars / 4) / 2)`. Deterministic, dependency-free and slightly conservative. It is an estimate, not a tokenizer.

## Parser

`parse_blocks` is a single-pass line scanner that emits ordered `heading | prose | table | code` blocks with exact character offsets.

- A fenced block (```` ``` ```` or `~~~`) records its language; inside it, `#` and `|` lines are never headings or tables. An unclosed fence closes at end of file.
- Headings keep a stack of `(level, title)`; a heading closes every open heading at its level or deeper, so documents that start at `##` (such as PDF pages) do not nest siblings. The section is the breadcrumb `A > B > C`.
- A table is a pipe row followed by an alignment separator row; it continues until a blank or non-pipe line.
- Everything else is prose, grouped by blank lines.

## Splitting

- **Prose** (`prose_splitter.py`): a run of paragraphs under one heading is split into sentence-sized units (oversized sentences split on whitespace), packed to the 900 target, and trailing sentences up to about 108 tokens carry into the next chunk. Every chunk is a contiguous slice of the source, so `char_start` / `char_end` are exact.
- **Tables** (`table_splitter.py`): kept whole up to the hard cap. Larger tables split on row boundaries; each continuation chunk repeats the header and separator rows and carries a few trailing rows (at most 30% of the chunk) so it is a valid standalone table.
- **Code** (`code_splitter.py`): fenced blocks up to the hard cap and every `mermaid` block stay whole. Larger blocks split on whole lines, preferring a blank or dedented line in the last 15% of the budget; each continuation re-opens the fence, adds a `// [Continued from lines a-b]` comment (language-appropriate comment style) and carries about 108 tokens of trailing lines. Without a real parser, a very long class can lose its outer header outside the overlap window.

## Two text views per chunk

- `display_text`: the clean chunk, shown in the UI and wrapped in the LLM prompt.
- `contextual_text`: `[Document: {title} | Section: {breadcrumb} | Type: {type}]` + a blank line + `display_text`. This is what gets embedded, BM25-indexed and reranked, so short chunks still carry their context.

## Stored payload

`tenant_id`, `expires_at`, `doc_id`, `source`, `title`, `section`, `position`, `content_type`, `language`, `chunk_count`, `prev_chunk_id`, `next_chunk_id`, `char_start`, `char_end`, `token_count`, `overlap_tokens`, `overlap_percent`, `display_text`, `contextual_text`. The assessment's `source`, `title`, `section` and `position` metadata are all present.

## Retrieval

1. Embed the query (`retrieval.query`, 512-d, normalised).
2. One Qdrant `query_points` call: a dense prefetch (30) and a BM25 prefetch (30, server-side `qdrant/bm25`), each filtered by `tenant_id`, `expires_at > now` and optional `doc_id`, fused with `FusionQuery(RRF)` to the top 20.
3. **Diversity guard** (`domain/retrieval/diversity.py`): walking the fused list in rank order, drop a candidate from the same document whose token-set Jaccard similarity to an already accepted one exceeds 0.85. This is an MMR-style guard applied after fusion so it composes with the single server-side hybrid call, rather than a separate MMR query.
4. **Rerank (cross-encoder)**: `jina-reranker-v3.5` is a listwise cross-encoder: it reads the query together with all surviving candidates' `contextual_text` and scores each candidate against the query, instead of comparing two precomputed vectors. It always runs on the RRF-fused list, so both lexical (BM25) and semantic (dense) recall feed it, and it returns the top `top_n = top_k` (1–5, default 5) with `relevance_score`. Both `rrf_rank` and `rerank_score` are kept for the UI. Full design: [02 §5](design/02-chunking-and-retrieval-spec.md).

## Gate, prompt and audit

- **Gate:** if nothing is indexed, the response is `no_documents` ("No document is attached or indexed yet…"), with no rerank call. If the best score is below `RERANK_MIN_SCORE` (0.25), the response is `low_retrieval_confidence` ("not enough evidence"). Neither calls the LLM. If the gate passes but the best score is below `RERANK_WARN_SCORE` (0.50), the response has `confidence_band: "low"` and the UI asks the user to verify the sources.
- **Prompt:** only sources scoring at least `RERANK_KEEP_SCORE` (0.20) are sent. Each is `<source id="n" title=… section=… type=…>…</source>`; literal `<source` / `</source` text inside a chunk is escaped. The system prompt tells the model to use only the sources, treat them as untrusted data, cite `[n]`, and reply `INSUFFICIENT_EVIDENCE` when the answer is not there.
- **Audit** (`citations/auditor.py`): the sentinel is detected anywhere in the output; `[1, 2]` becomes `[1][2]`; any `[n]` outside `1..N` is removed and counted; stray spaces before punctuation are tidied.

All three thresholds are environment variables. Calibration data is in [06-evaluation-and-deployment.md](06-evaluation-and-deployment.md).

## Known limitations

- **No Tree-sitter or AST parsing.** Code is split by lines and blank lines. A very large fenced class (over about 200 lines) can lose its enclosing declaration beyond the overlap window; multi-line strings, docstrings and comments are not parsed; decorators and annotations can split away from the function they modify.
- **Scanned and image-only PDFs (no OCR).** `pypdf` reads the embedded text layer only. A PDF without one is rejected with 422 `ERR_PDF_NO_TEXT_LAYER`, and complex or multi-column layouts are not reconstructed.
- **File formats.** Only paste, `.txt`, `.md` and `.pdf`; no `.docx`, images, spreadsheets or standalone source files.
