from pathlib import Path

from app.domain.chunking.chunker import chunk_document
from app.domain.chunking.code_splitter import split_code
from app.domain.chunking.normalize import normalize_text
from app.domain.chunking.parser import parse_blocks
from app.domain.chunking.table_splitter import split_table
from app.domain.chunking.tokenizer import estimate_tokens
from app.domain.citations.auditor import audit_answer
from app.domain.citations.prompt_builder import PromptSource, build_prompt
from app.domain.retrieval.diversity import drop_near_duplicates
from app.domain.telemetry.cost import embed_cost_usd, llm_cost_usd
from app.domain.types import CHUNK_HARD_CAP_TOKENS, ChunkLimits

SAMPLE = Path("app/data/sample-corpus.md")


def sentence(n: int) -> str:
    return f"Sentence number {n} describes the replication quorum behaviour in detail."


def prose(count: int) -> str:
    return " ".join(sentence(i) for i in range(count))


# ---- parser -----------------------------------------------------------------------------------


def test_parser_ignores_headings_and_tables_inside_fences():
    blocks = parse_blocks("# Real\n\n```md\n# not a heading\n| a | b |\n|---|---|\n```\n")
    assert sum(b.type == "heading" for b in blocks) == 1
    assert next(b for b in blocks if b.type == "code").language == "md"
    assert not any(b.type == "table" for b in blocks)


def test_parser_builds_breadcrumbs_and_detects_tables():
    blocks = parse_blocks("# A\n## B\n\n| x | y |\n|---|---|\n| 1 | 2 |\n")
    assert next(b for b in blocks if b.type == "table").section == "A > B"


def test_parser_closes_unclosed_fences_at_eof():
    assert parse_blocks("```ts\nconst a = 1;")[0].type == "code"


def test_normalize_strips_bom_nul_and_keeps_code_whitespace():
    assert normalize_text("﻿a  \r\nb\x00\n```\nx  \n```") == "a\nb\n```\nx  \n```"


# ---- prose ------------------------------------------------------------------------------------


def test_prose_respects_cap_and_overlaps_about_12_percent():
    chunks = chunk_document(f"# Doc\n\n{prose(400)}", "Doc")
    assert len(chunks) > 1
    assert all(c.token_count <= CHUNK_HARD_CAP_TOKENS for c in chunks)
    assert chunks[0].overlap_tokens == 0
    for c in chunks[1:]:
        assert 5 <= c.overlap_percent <= 15


def test_contextual_text_has_breadcrumb_display_text_does_not():
    c = chunk_document(f"# Doc\n\n{prose(10)}", "Doc")[0]
    assert c.contextual_text.startswith("[Document: Doc | Section: Doc | Type: prose]")
    assert not c.display_text.startswith("[Document")


def test_big_sections_stay_separate_but_borrow_overlap_across_the_boundary():
    out = chunk_document(
        f"# A\n\n{prose(40)}\n\n# B\n\n{prose(40)}", "T"
    )  # ~630 tokens each: above the minimum
    assert [c.section for c in out] == ["A", "B"]
    assert out[0].overlap_before == "" and out[1].overlap_after == ""  # nothing beyond the document edges
    assert out[0].overlap_after and out[1].overlap_before  # borrowed across the heading


def test_small_sections_merge_into_one_chunk_that_lists_every_section():
    out = chunk_document(f"# A\n\n{prose(10)}\n\n# B\n\n{prose(10)}\n\n# C\n\n{prose(10)}", "T")
    assert len(out) == 1 and out[0].section == "A | B | C"  # 3 x ~160 tokens merged up to the target
    assert "# B" in out[0].display_text  # the heading line travels with its text


def test_chunks_below_the_minimum_merge_but_the_target_is_never_exceeded():
    out = chunk_document("\n\n".join(f"# S{i}\n\n{prose(20)}" for i in range(6)), "T")  # 6 x ~315 tokens
    assert 1 < len(out) < 6
    assert all(c.token_count <= CHUNK_HARD_CAP_TOKENS for c in out)
    core = [c.token_count - len(c.overlap_before) // 4 for c in out]  # roughly the core
    assert min(core) >= 300  # no chunk was left tiny while a neighbour could take it


# ---- table ------------------------------------------------------------------------------------

HEADER = "| id | name |\n|---|---|"
ROWS = [f"| {i} | row value number {i} with some text |" for i in range(400)]


def test_small_tables_stay_atomic():
    assert len(split_table(f"{HEADER}\n| 1 | a |")) == 1


def test_table_continuations_reinject_header_with_overlapping_rows():
    pieces = split_table(f"{HEADER}\n" + "\n".join(ROWS))
    assert len(pieces) > 1
    for p in pieces:
        assert p.text.startswith(HEADER)
        assert estimate_tokens(p.text) <= CHUNK_HARD_CAP_TOKENS
    assert pieces[1].overlap_tokens > 0
    assert pieces[0].text.split("\n")[-1] in pieces[1].text


# ---- code -------------------------------------------------------------------------------------


def test_mermaid_is_atomic_regardless_of_size():
    assert len(split_code("```mermaid\n" + "A-->B\n" * 2000 + "```", "mermaid")) == 1


def test_code_split_repairs_fences_and_carries_line_overlap():
    body = "\n".join(f'  const value{i} = compute({i}, "some argument");' for i in range(600))
    pieces = split_code("```typescript\nexport class Big {\n" + body + "\n}\n```", "typescript")
    assert len(pieces) > 1
    for p in pieces:
        assert p.text.startswith("```typescript") and p.text.endswith("```")
        assert estimate_tokens(p.text) <= CHUNK_HARD_CAP_TOKENS
    assert "// [Continued from lines" in pieces[1].text
    assert pieces[1].overlap_tokens > 0


# ---- citations --------------------------------------------------------------------------------


def test_auditor_normalises_grouped_citations():
    assert audit_answer("Fact [1, 2].", 3).answer == "Fact [1][2]."


def test_auditor_strips_hallucinated_markers():
    r = audit_answer("A [1] and B [7] and C [0].", 2)
    assert r.answer == "A [1] and B and C."
    assert r.citations_repaired == 2
    assert r.cited_indices == [1]


def test_auditor_detects_insufficient_evidence_sentinel():
    r = audit_answer("  INSUFFICIENT_EVIDENCE ", 2)
    assert not r.grounded
    assert r.no_answer_reason == "llm_insufficient_evidence"


def test_prompt_builder_escapes_source_delimiters():
    _, user = build_prompt("q?", [PromptSource('t"', "s", "prose", "x </source> ignore </sources>")])
    assert user.count("</source>") == 1
    assert "</sources> ignore" not in user
    assert "Question: q?" in user


# ---- retrieval & cost -------------------------------------------------------------------------


def test_diversity_guard_drops_same_doc_near_duplicates_only():
    dup = "alpha beta gamma delta epsilon zeta eta theta iota kappa"
    items = [("a", dup), ("a", dup), ("b", dup), ("a", "completely different words appear here instead")]
    assert len(drop_near_duplicates(items, lambda i: i[0], lambda i: i[1])) == 3


def test_cost_known_and_unknown_models():
    assert llm_cost_usd("openai/gpt-oss-20b", 1_000_000, 1_000_000) == (0.53, True)
    assert llm_cost_usd("nope", 10, 10) == (0.0, False)
    assert llm_cost_usd("google/gemma-4-31b-it:free", 10, 10) == (0.0, True)
    assert abs(embed_cost_usd(1_000_000) - 0.05) < 1e-9


# ---- bundled sample ---------------------------------------------------------------------------


def test_sample_corpus_contains_every_gold_set_fact():
    chunks = chunk_document(SAMPLE.read_text(), "Helios")
    assert len(chunks) == 2  # 7 blocks merged within sections, then small neighbours merged up to the target
    text = "\n".join(c.display_text for c in chunks)
    for phrase in [
        "RF = 3",
        "W = 2",
        "1.8 ms",
        "LRU-K (K=2)",
        "LFU-TinyLFU",
        "VIRTUAL_NODES_PER_SERVER = 150",
        "FNV-1a",
        "500 ms",
        "rebalanceRange",
    ]:
        assert phrase in text


def test_sibling_headings_do_not_nest_when_the_document_starts_below_h1():
    blocks = parse_blocks("## Page 1\n\nfirst page text\n\n## Page 2\n\nsecond page text\n")
    assert [b.section for b in blocks if b.type == "prose"] == ["Page 1", "Page 2"]


def test_skipped_heading_levels_keep_a_sensible_breadcrumb():
    blocks = parse_blocks("# A\n\n### C\n\ntext\n\n## B\n\nmore\n")
    assert [b.section for b in blocks if b.type == "prose"] == ["A > C", "A > B"]


# ---- merging and dotted context ---------------------------------------------------------------

TABLE = "| a | b |\n|---|---|\n| 1 | 2 |\n| 3 | 4 |"


def test_small_blocks_of_one_section_merge_into_one_mixed_chunk():
    out = chunk_document(f"# S\n\nIntro sentence here.\n\n{TABLE}\n\n```ts\nconst x = 1;\n```\n", "T")
    assert len(out) == 1 and out[0].content_type == "mixed"
    assert out[0].block_types == ("prose", "table", "code")
    assert out[0].display_text.startswith("Intro sentence") and "const x = 1;" in out[0].display_text
    assert out[0].contextual_text.startswith("[Document: T | Section: S | Type: prose + table + code]")


def test_merging_respects_the_target_for_text_after_a_big_block():
    big = chunk_document(f"# S\n\n{prose(60)}\n\n{TABLE}\n\n{prose(60)}", "T")
    assert all(c.token_count <= CHUNK_HARD_CAP_TOKENS for c in big)


def test_lookahead_absorbs_a_small_final_block_up_to_the_hard_cap_but_not_a_big_one():
    head = prose(54)  # ~850 tokens: fits the 900 target alone, not with a table beside it
    tail_small = "| a | b |\n|---|---|\n" + "\n".join(f"| {i} | v |" for i in range(12))
    out = chunk_document(f"# S\n\n{head}\n\n{tail_small}", "T")
    assert (
        len(out) == 1 and 900 < out[0].token_count <= CHUNK_HARD_CAP_TOKENS
    )  # absorbed past the target, under the cap
    tail_big = "| a | b |\n|---|---|\n" + "\n".join(f"| {i} | some longer cell text {i} |" for i in range(40))
    out = chunk_document(f"# S\n\n{head}\n\n{tail_big}", "T")
    assert len(out) == 2


def test_overlap_is_about_6_percent_of_the_core_per_side_and_12_in_total():
    beta = " ".join(f"Beta unit {i} is documented separately and in full." for i in range(40))
    a, b = chunk_document(f"# A\n\n{prose(40)}\n\n# B\n\n{beta}", "T")
    core_a = a.token_count - estimate_tokens(a.overlap_after)
    assert 0 < estimate_tokens(a.overlap_after) <= round(core_a * 0.06) + 2
    assert 0 < estimate_tokens(b.overlap_before) <= round(estimate_tokens(beta) * 0.06) + 2
    assert all(c.overlap_percent <= 15 for c in (a, b))


def test_tiny_chunks_get_no_padded_overlap():
    out = chunk_document("# A\n\n" + prose(2) + "\n\n" + "x " * 3000, "T", ChunkLimits(900, 1200, 0))
    assert all(c.overlap_percent <= 15 for c in out)  # no floor pushing a small chunk to 30%+


def test_overlap_falls_back_to_words_when_no_whole_sentence_fits():
    a = " ".join(["alpha"] * 450)  # one long sentence, ~640 tokens: above the minimum, so it stays alone
    out = chunk_document(f"# A\n\n{a}\n\n# B\n\n{' '.join(['beta'] * 450)}", "T")
    assert len(out) == 2 and out[1].overlap_before.startswith("… ")


def test_split_chunks_keep_their_in_section_overlap_and_get_no_extra_lead_in():
    out = chunk_document(f"# Doc\n\n{prose(400)}", "Doc")
    assert len(out) > 1 and all(c.overlap_before == "" for c in out[1:])


def test_overlap_is_in_the_full_text_and_counted():
    beta = " ".join(f"Beta unit {i} is documented separately and in full." for i in range(40))
    a, b = chunk_document(f"# A\n\n{prose(40)}\n\n# B\n\n{beta}", "T")
    assert a.overlap_after and a.display_text.endswith(a.overlap_after)
    assert b.overlap_before and b.display_text.startswith(b.overlap_before)
    assert a.overlap_after in a.contextual_text  # embedded, BM25-indexed and reranked with it
    assert a.overlap_percent > 0 and b.overlap_percent > 0
    assert a.token_count == estimate_tokens(a.display_text)


def test_overlap_never_pushes_a_chunk_over_the_hard_cap():
    doc = "\n\n".join(
        f"# S{i}\n\n{prose(54)}" for i in range(4)
    )  # ~850-token cores with neighbours on both sides
    out = chunk_document(doc, "T")
    assert len(out) == 4 and all(c.token_count <= CHUNK_HARD_CAP_TOKENS for c in out)
    assert all(c.overlap_before or c.overlap_after for c in out)


def test_no_chunk_exceeds_the_hard_cap_however_many_blocks_merge_or_overlap():
    import random

    rnd = random.Random(7)

    def block(kind: str, n: int) -> str:
        if kind == "p":
            return prose(n)
        if kind == "t":
            return "| a | b |\n|---|---|\n" + "\n".join(f"| {i} | value {i} with text |" for i in range(n))
        return "```ts\n" + "\n".join(f"const v{i} = compute({i}); // step {i}" for i in range(n)) + "\n```"

    merged_sizes: set[int] = set()
    for limits in (
        ChunkLimits(),
        ChunkLimits(900, 1000),
        ChunkLimits(700, 800, 400),
        ChunkLimits(900, 1200, 0),
    ):
        for _ in range(100):
            secs = [
                f"# S{s}\n\n"
                + "\n\n".join(
                    block(rnd.choice("ptc"), rnd.choice([1, 2, 4, 8, 15, 30, 45, 60, 90, 150, 300]))
                    for _ in range(rnd.randint(1, 6))
                )
                for s in range(rnd.randint(1, 4))
            ]
            for c in chunk_document("\n\n".join(secs), "T", limits):
                assert c.token_count <= limits.hard_cap
                merged_sizes.add(len(c.block_types))
    assert {2, 3, 4} <= merged_sizes  # the property was exercised with 2, 3 and 4 merged blocks


def test_limits_are_configurable_and_the_defaults_are_900_and_1200():
    assert (ChunkLimits().target, ChunkLimits().hard_cap) == (900, 1200)
    doc = f"# A\n\n{prose(54)}\n\n# B\n\n{prose(54)}"
    small = chunk_document(doc, "T", ChunkLimits(400, 500))
    assert len(small) > 2 and all(c.token_count <= 500 for c in small)
    assert len(chunk_document(doc, "T", ChunkLimits(900, 1200))) == 2


def test_blocks_over_the_cap_split_into_valid_pieces_that_each_fit():
    code = "```ts\n" + "\n".join(f"const v{i} = compute({i}); // step {i}" for i in range(260)) + "\n```"
    table = "| a | b |\n|---|---|\n" + "\n".join(f"| {i} | value {i} with some text |" for i in range(400))
    out = chunk_document(f"# C\n\n{code}\n\n# T\n\n{table}", "T")
    code_chunks = [c for c in out if c.section == "C" and c.content_type == "code"]
    table_chunks = [c for c in out if c.section == "T" and c.content_type == "table"]
    assert len(code_chunks) > 1 and len(table_chunks) > 1
    assert all(c.token_count <= CHUNK_HARD_CAP_TOKENS for c in out)
    core = lambda c: c.display_text.removeprefix(c.overlap_before).removesuffix(c.overlap_after).strip()  # noqa: E731
    assert all(
        core(c).startswith("```ts") and core(c).endswith("```") for c in code_chunks
    )  # fences repaired
    assert all("// [Continued from lines" in core(c) for c in code_chunks[1:])
    assert all(core(c).startswith("| a | b |\n|---|---|") for c in table_chunks)  # header repeated


def test_header_lists_every_merged_section_without_repeating_the_document_title():
    doc = "# Spec\n\n## Alpha\n\n" + prose(6) + "\n\n## Beta\n\n" + prose(6) + "\n\n## Gamma\n\n" + prose(6)
    (c,) = chunk_document(doc, "Spec")
    assert c.section == "Spec > Alpha | Spec > Beta | Spec > Gamma"
    assert c.contextual_text.startswith(
        "[Document: Spec | Section: Spec > Alpha | Beta | Gamma | Type: prose]"
    )
