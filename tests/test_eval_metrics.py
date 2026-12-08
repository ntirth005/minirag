from app.eval.metrics import score_case, suggest_threshold, summarize

CASE = {
    "id": "Q1",
    "type": "direct_prose",
    "expect_grounded": True,
    "expected_section_keywords": ["Durability"],
    "expected_fact_patterns": ["RF\\s*=\\s*3", "W\\s*=\\s*2"],
}
UNANSWERABLE = {
    "id": "Q5",
    "type": "unanswerable",
    "expect_grounded": False,
    "expected_section_keywords": [],
    "expected_fact_patterns": [],
}


def src(i: int, section: str, score: float = 0.8) -> dict:
    return {"citation_index": i, "section": section, "rerank_score": score}


def test_perfect_answer_scores_fully():
    resp = {
        "grounded": True,
        "answer": "RF = 3 [1] and W = 2 [1].",
        "sources": [src(1, "Doc > Architecture & Cross-AZ Durability"), src(2, "Doc > Other")],
    }
    r = score_case(CASE, resp)
    assert (r.sections_found, r.markers_correct, r.markers_total, r.patterns_matched, r.passed) == (
        1,
        2,
        2,
        2,
        True,
    )
    assert (r.relevant_sources, r.total_sources) == (1, 2)


def test_wrong_citation_and_missing_fact_fail():
    resp = {
        "grounded": True,
        "answer": "RF = 3 [2].",
        "sources": [src(1, "Doc > Durability"), src(2, "Doc > Other")],
    }
    r = score_case(CASE, resp)
    assert r.markers_correct == 0 and r.patterns_matched == 1 and not r.passed


def test_unanswerable_passes_only_when_ungrounded():
    ok = score_case(
        UNANSWERABLE, {"grounded": False, "answer": "no evidence", "sources": [src(1, "x", -0.1)]}
    )
    bad = score_case(UNANSWERABLE, {"grounded": True, "answer": "It costs $5 [1].", "sources": [src(1, "x")]})
    assert ok.passed and not bad.passed


def test_summary_and_threshold():
    good = score_case(
        CASE, {"grounded": True, "answer": "RF = 3 [1] W = 2", "sources": [src(1, "Durability")]}
    )
    no = score_case(UNANSWERABLE, {"grounded": False, "answer": "", "sources": []})
    s = summarize([good, no])
    assert (s["recall_at_k"], s["citation_precision"], s["no_answer_accuracy"], s["pass_rate"]) == (
        1.0,
        1.0,
        1.0,
        1.0,
    )
    t = suggest_threshold([0.56, 0.8], [-0.01, 0.1])
    assert t["suggested"] == 0.33 and round(t["gap"], 2) == 0.46
