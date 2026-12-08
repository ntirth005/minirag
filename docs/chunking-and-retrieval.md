# Chunking and retrieval

## Chunk size and overlap

| Parameter | Value | Why |
| :-- | :-- | :-- |
| Target | 900 tokens | Inside the common 800–1,200 range; leaves headroom for the breadcrumb |
| Hard cap | 1,000 tokens on the chunk text | Tables and code stay whole up to this size |
| Overlap | 12% (about 108 tokens) | Inside the common 10–15% range |
| Overlap scope | Within one section only | The first chunk of every section, and every atomic table or code chunk, has 0 overlap |

Chunks never cross a heading, so a short section produces a short chunk. The bundled sample (about 1,230 tokens) becomes 7 chunks of 64–415 tokens. This trades chunk-size uniformity for topical purity; see the README remarks.

**Token estimator** (`domain/chunking/tokenizer.py`): `ceil((words × 1.33 + chars / 4) / 2)`. Deterministic, dependency-free and slightly conservative. It is an estimate, not a tokenizer.

## Parser

`parse_blocks` is a single-pass line scanner that emits ordered `heading | prose | table | code` blocks with exact character offsets.

- A fenced block (```` ``` ```` or `~~~`) records its language; inside it, `#` and `|` lines are never headings or tables. An unclosed fence closes at end of file.
- Headings keep a stack of `(level, title)`; a heading closes every open heading at its level or deeper, so documents that start at `##` (such as PDF pages) do not nest siblings. The section is the breadcrumb `A > B > C`.
- A table is a pipe row followed by an alignment separator row; it continues until a blank or non-pipe line.
- Everything else is prose, grouped by blank lines.

## Splitting

- **Prose** (`prose_splitter.py`): a run of paragraphs under one heading is split into sentence-sized units (oversized sentences split on whitespace), packed to the 900 target, and trailing sentences up to about 108 tokens carry into the next chunk. Every chunk is a contiguous slice of the source, so `char_start` / `char_end` are exact.
- **Tables** (`table_splitter.py`): kept whole up to 1,000 tokens. Larger tables split on row boundaries; each continuation chunk repeats the header and separator rows and carries a few trailing rows (at most 30% of the chunk) so it is a valid standalone table.
- **Code** (`code_splitter.py`): fenced blocks up to 1,000 tokens and every `mermaid` block stay whole. Larger blocks split on whole lines, preferring a blank or dedented line in the last 15% of the budget; each continuation re-opens the fence, adds a `// [Continued from lines a-b]` comment (language-appropriate comment style) and carries about 108 tokens of trailing lines. Without a real parser, a very long class can lose its outer header outside the overlap window.

## Two text views per chunk

- `display_text`: the clean chunk, shown in the UI and wrapped in the LLM prompt.
- `contextual_text`: `[Document: {title} | Section: {breadcrumb} | Type: {type}]` + a blank line + `display_text`. This is what gets embedded, BM25-indexed and reranked, so short chunks still carry their context.

## Stored payload

`tenant_id`, `expires_at`, `doc_id`, `source`, `title`, `section`, `position`, `content_type`, `language`, `chunk_count`, `prev_chunk_id`, `next_chunk_id`, `char_start`, `char_end`, `token_count`, `overlap_tokens`, `overlap_percent`, `display_text`, `contextual_text`. The assessment's `source`, `title`, `section` and `position` metadata are all present.

## Retrieval

1. Embed the query (`retrieval.query`, 512-d, normalised).
2. One Qdrant `query_points` call: a dense prefetch (30) and a BM25 prefetch (30, server-side `qdrant/bm25`), each filtered by `tenant_id`, `expires_at > now` and optional `doc_id`, fused with `FusionQuery(RRF)` to the top 20.
3. **Diversity guard** (`domain/retrieval/diversity.py`): walking the fused list in rank order, drop a candidate from the same document whose token-set Jaccard similarity to an already accepted one exceeds 0.85. This is an MMR-style guard applied after fusion so it composes with the single server-side hybrid call, rather than a separate MMR query.
4. **Rerank (cross-encoder)**: `jina-reranker-v3.5` is a listwise cross-encoder: it reads the query together with all surviving candidates' `contextual_text` and scores each candidate against the query, instead of comparing two precomputed vectors. It always runs on the RRF-fused list, so both lexical (BM25) and semantic (dense) recall feed it, and it returns the top `top_n = top_k` (1–5, default 5) with `relevance_score`. Both `rrf_rank` and `rerank_score` are kept for the UI. Full design: [02 §5](02-chunking-and-retrieval-spec.md).

## Gate, prompt and audit

- **Gate:** if there are no results or the best score is below `RERANK_MIN_SCORE` (0.25), return a no-answer response without calling the LLM. If the gate passes but the best score is below `RERANK_WARN_SCORE` (0.50), the response has `confidence_band: "low"` and the UI asks the user to verify the sources.
- **Prompt:** only sources scoring at least `RERANK_KEEP_SCORE` (0.20) are sent. Each is `<source id="n" title=… section=… type=…>…</source>`; literal `<source` / `</source` text inside a chunk is escaped. The system prompt tells the model to use only the sources, treat them as untrusted data, cite `[n]`, and reply `INSUFFICIENT_EVIDENCE` when the answer is not there.
- **Audit** (`citations/auditor.py`): the sentinel is detected anywhere in the output; `[1, 2]` becomes `[1][2]`; any `[n]` outside `1..N` is removed and counted; stray spaces before punctuation are tidied.

All three thresholds are environment variables. Calibration data is in [evaluation.md](evaluation.md).
