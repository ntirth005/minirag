# Gold-set evaluation

> **Stale after the chunking change:** the numbers below were measured on the earlier chunking (7 chunks, no merging, overlap only inside split sections). Merging and neighbour overlap came later and the live eval has not been re-run yet, so treat these as the previous baseline until `uv run python -m app.eval.run_eval --url <live>` is repeated.

Target: https://minirag-sand.vercel.app · cases: 5 · generated 2026-12-08

| Case | Type | Grounded | Top score | Sections | Cites ok | Facts | Model | Latency | Result |
| :-- | :-- | :-- | --: | :-- | :-- | :-- | :-- | --: | :-- |
| Q1 | direct_prose | yes | 0.800 | 1/1 | 1/1 | 2/2 | nvidia/nemotron-3-ultra-550b-a55b:free | 2191 ms | PASS |
| Q2 | markdown_table | yes | 0.677 | 1/1 | 1/1 | 3/3 | nvidia/nemotron-3-ultra-550b-a55b:free | 5788 ms | PASS |
| Q3 | fenced_code | yes | 0.671 | 1/1 | 1/1 | 2/2 | nvidia/nemotron-3-ultra-550b-a55b:free | 2826 ms | PASS |
| Q4 | multi_chunk | yes | 0.562 | 2/2 | 5/5 | 2/2 | nvidia/nemotron-3-ultra-550b-a55b:free | 7449 ms | PASS |
| Q5 | unanswerable | no | -0.009 | 0/0 | 0/0 | 0/0 | - | 545 ms | PASS |

| Metric | Value | Definition |
| :-- | --: | :-- |
| Recall@5 | 100% | Target sections present in the top-5 reranked sources (answerable cases) |
| Retrieval precision@5 | 45% | Top-5 sources that come from a target section |
| Citation precision | 100% | Inline `[n]` markers that point at a target section |
| No-answer accuracy | 100% | Unanswerable case returns `grounded: false` |
| Overall pass rate | 100% | Grounded and every expected fact pattern present (or correct refusal) |

Retrieval precision is bounded by corpus size: the sample has only 7 chunks and each question has one or two relevant sections, so the 5 reranked slots always include some off-target chunks.
