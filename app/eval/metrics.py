"""Pure scoring functions for the gold-set evaluation (no I/O, unit-tested)."""

import re
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class CaseResult:
    id: str
    type: str
    grounded: bool
    expect_grounded: bool
    top_score: float
    sections_found: int  # expected section keywords present in the top-k sources
    sections_expected: int
    relevant_sources: int  # top-k sources whose section matches an expected keyword
    total_sources: int
    markers_total: int  # inline [n] markers emitted in the answer
    markers_correct: int  # markers whose source section matches an expected keyword
    patterns_matched: int
    patterns_expected: int
    passed: bool


def _matches(section: str, keywords: list[str]) -> bool:
    return any(k.lower() in section.lower() for k in keywords)


def score_case(case: dict[str, Any], response: dict[str, Any]) -> CaseResult:
    keywords: list[str] = case["expected_section_keywords"]
    patterns: list[str] = case["expected_fact_patterns"]
    sources: list[dict[str, Any]] = response["sources"]
    answer: str = response["answer"]
    grounded: bool = response["grounded"]

    sections_found = sum(any(k.lower() in s["section"].lower() for s in sources) for k in keywords)
    relevant = sum(_matches(s["section"], keywords) for s in sources) if keywords else 0

    markers = [int(m) for m in re.findall(r"\[(\d+)\]", answer)] if grounded else []
    by_index = {s["citation_index"]: s for s in sources}
    correct = sum(1 for m in markers if m in by_index and _matches(by_index[m]["section"], keywords))

    matched = sum(bool(re.search(p, answer, re.IGNORECASE)) for p in patterns)
    if case["expect_grounded"]:
        passed = grounded and matched == len(patterns)
    else:
        passed = not grounded

    return CaseResult(
        id=case["id"],
        type=case["type"],
        grounded=grounded,
        expect_grounded=case["expect_grounded"],
        top_score=max((s["rerank_score"] for s in sources), default=0.0),
        sections_found=sections_found,
        sections_expected=len(keywords),
        relevant_sources=relevant,
        total_sources=len(sources),
        markers_total=len(markers),
        markers_correct=correct,
        patterns_matched=matched,
        patterns_expected=len(patterns),
        passed=passed,
    )


def _ratio(num: int, den: int) -> float | None:
    return num / den if den else None


def summarize(results: list[CaseResult]) -> dict[str, float | None]:
    answerable = [r for r in results if r.expect_grounded]
    unanswerable = [r for r in results if not r.expect_grounded]
    return {
        # Share of target sections that appear in the top-k reranked sources.
        "recall_at_k": _ratio(
            sum(r.sections_found for r in answerable), sum(r.sections_expected for r in answerable)
        ),
        # Share of top-k sources that are from a target section.
        "retrieval_precision_at_k": _ratio(
            sum(r.relevant_sources for r in answerable), sum(r.total_sources for r in answerable)
        ),
        # Share of emitted inline [n] markers that point at a target section.
        "citation_precision": _ratio(
            sum(r.markers_correct for r in answerable), sum(r.markers_total for r in answerable)
        ),
        "no_answer_accuracy": _ratio(sum(not r.grounded for r in unanswerable), len(unanswerable)),
        "pass_rate": _ratio(sum(r.passed for r in results), len(results)),
    }


def suggest_threshold(
    answerable_scores: list[float], unanswerable_scores: list[float]
) -> dict[str, float | None]:
    """Midpoint between the weakest answerable and strongest unanswerable top score (indicative only)."""
    lo, hi = min(answerable_scores, default=None), max(unanswerable_scores, default=None)
    if lo is None or hi is None:
        return {"min_answerable": lo, "max_unanswerable": hi, "gap": None, "suggested": None}
    return {
        "min_answerable": lo,
        "max_unanswerable": hi,
        "gap": lo - hi,
        "suggested": round((lo + hi) / 2, 3),
    }
