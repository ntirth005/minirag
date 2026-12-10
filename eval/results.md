# Gold-set evaluation

Model: `deepseek-flash` (primary LLM). Target: https://minirag-sand.vercel.app · cases: 5 · generated 2026-12-11

| Case | Type | Grounded | Top score | Sections | Cites ok | Facts | Model | Latency | Result |
| :-- | :-- | :-- | --: | :-- | :-- | :-- | :-- | --: | :-- |
| Q1 | direct_prose | yes | 0.729 | 1/1 | 2/2 | 2/2 | deepseek-flash | 1339 ms | PASS |
| Q2 | markdown_table | yes | 0.567 | 1/1 | 3/3 | 3/3 | deepseek-flash | 1599 ms | PASS |
| Q3 | fenced_code | yes | 0.582 | 1/1 | 1/1 | 2/2 | deepseek-flash | 1563 ms | PASS |
| Q4 | multi_chunk | yes | 0.611 | 2/2 | 3/3 | 2/2 | deepseek-flash | 1429 ms | PASS |
| Q5 | unanswerable | no | 0.022 | 0/0 | 0/0 | 0/0 | - | 550 ms | PASS |

| Metric | Value | Definition |
| :-- | --: | :-- |
| Recall@5 | 100% | Target sections present in the top-5 reranked sources (answerable cases) |
| Retrieval precision@5 | 50% | Top-5 sources that come from a target section |
| Citation precision | 100% | Inline `[n]` markers that point at a target section |
| No-answer accuracy | 100% | Unanswerable case returns `grounded: false` |
| Overall pass rate | 100% | Grounded and every expected fact pattern present (or correct refusal) |

Retrieval precision is bounded by corpus size: the sample has only 2 chunks and each question has one or two relevant sections, so the 5 reranked slots always include some off-target chunks.
