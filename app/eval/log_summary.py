"""Summarise saved NDJSON logs: where the time goes, how often the fallback model ran, what failed.

    <export of the app's logs> | uv run python -m app.eval.log_summary
    uv run python -m app.eval.log_summary saved-logs.ndjson

Lines that are not JSON objects (platform banners, stray text) are skipped.
"""

import argparse
import json
import sys
from collections import Counter
from collections.abc import Iterable
from typing import Any

STAGES = ("embed", "retrieve", "rerank", "llm", "total")


def parse(lines: Iterable[str]) -> list[dict[str, Any]]:
    events = []
    for line in lines:
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict) and "event" in obj:
            events.append(obj)
    return events


def percentile(values: list[float], p: float) -> float:
    s = sorted(values)
    return s[min(len(s) - 1, round(p / 100 * (len(s) - 1)))]


def summarize(events: list[dict[str, Any]]) -> str:
    counts = Counter(e["event"] for e in events)
    queries = [e for e in events if e["event"] in ("query.completed", "query.short_circuited")]
    lines = [f"Events: {len(events)} · queries: {len(queries)}", ""]
    if queries:
        done = [e for e in queries if e["event"] == "query.completed"]
        grounded = sum(1 for e in queries if e.get("grounded"))
        lines.append(
            f"Answered: {grounded} · refused: {len(queries) - grounded} "
            f"(of which {counts['query.short_circuited']} before the LLM)"
        )
        lines += ["", "| Stage | p50 ms | p90 ms | max ms |", "| :-- | --: | --: | --: |"]
        for stage in STAGES:
            vals = [e["timing_ms"][stage] for e in queries if stage in (e.get("timing_ms") or {})]
            if vals:
                lines.append(f"| {stage} | {percentile(vals, 50)} | {percentile(vals, 90)} | {max(vals)} |")
        models = Counter(e.get("model_used") for e in done)
        fell_back = sum(1 for e in done if e.get("fallback_triggered"))
        lines += [
            "",
            f"Fallback model used: {fell_back} of {len(done)} LLM answers",
            "Models: " + ", ".join(f"{m} ×{n}" for m, n in models.most_common()),
            f"Estimated cost: ${sum(e.get('est_cost_usd', 0) for e in queries):.5f}",
        ]
    problems = {
        k: counts[k]
        for k in ("llm.fallback", "upstream.error", "security.rate_limit_exceeded", "ingest.rejected")
        if counts[k]
    }
    lines += ["", "Problems: " + (", ".join(f"{k} ×{v}" for k, v in problems.items()) or "none")]
    slow = sorted(
        (e for e in events if e["event"] == "request.completed"), key=lambda e: -e.get("duration_ms", 0)
    )[:3]
    if slow:
        lines += ["", "Slowest requests:"] + [
            f"- {e['duration_ms']} ms {e.get('method')} {e.get('route')} ({e.get('status')}) {e.get('request_id', '')}"
            for e in slow
        ]
    return "\n".join(lines)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("file", nargs="?", help="NDJSON file (default: stdin)")
    a = p.parse_args()
    src = open(a.file, encoding="utf-8") if a.file else sys.stdin
    print(summarize(parse(src)))


if __name__ == "__main__":
    main()
