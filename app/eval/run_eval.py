"""Gold-set evaluation.

    uv run python -m app.eval.run_eval                    # in-process app, real providers
    uv run python -m app.eval.run_eval --url https://...  # a deployed instance over HTTP
    uv run python -m app.eval.run_eval --calibrate        # retrieval-only threshold calibration
    uv run python -m app.eval.run_eval --smoke --url ...  # 2-question health check, exits 1 on failure

The harness drives the real HTTP API in JSON mode with a fresh session cookie.
"""

import argparse
import json
import logging
import sys
import time
from pathlib import Path
from typing import Any

import httpx

from app.eval.metrics import CaseResult, score_case, suggest_threshold, summarize

ROOT = Path(__file__).parent.parent
GOLD = json.loads((Path(__file__).parent / "gold_set.json").read_text())

# Off-topic and near-topic probes that must NOT be answerable from the sample (calibration only).
UNANSWERABLE_PROBES = [
    "What is the capital of France?",
    "How do I configure a Kubernetes ingress controller?",
    "Who founded Helios and when was the company incorporated?",
    "What is the price of the Helios mobile app on the App Store?",
    "How does Helios compare to Redis in terms of license cost?",
]


def make_client(url: str | None) -> httpx.Client:
    if url:
        return httpx.Client(base_url=url.rstrip("/"), timeout=90)
    from fastapi.testclient import TestClient

    from app.main import app

    return TestClient(app)


def pct(v: float | None) -> str:
    return "n/a" if v is None else f"{v * 100:.0f}%"


def run(url: str | None) -> tuple[list[CaseResult], list[dict[str, Any]]]:
    client = make_client(url)
    sample = client.get("/api/sample").json()
    ing = client.post("/api/ingest", json={"source": sample["source"], "text": sample["content"]})
    ing.raise_for_status()
    print(f"Indexed sample: {ing.json()['stats']['chunk_count']} chunks")
    results, responses = [], []
    for case in GOLD:
        r = client.post("/api/query", json={"query": case["query"]})
        if r.status_code == 429:
            wait = int(r.headers.get("retry-after", "30"))
            print(f"  rate limited, waiting {wait}s")
            time.sleep(wait + 1)
            r = client.post("/api/query", json={"query": case["query"]})
        r.raise_for_status()
        data = r.json()
        responses.append(data)
        results.append(score_case(case, data))
    return results, responses


def smoke(url: str | None) -> list[str]:
    """Index the sample, ask one answerable and one unanswerable question; return the problems found.

    Each question gets up to three tries with a pause between them, because free-tier models fail transiently.
    """
    client = make_client(url)
    sample = client.get("/api/sample").json()
    problems: list[str] = []
    checks = [
        (GOLD[0]["query"], True),
        (UNANSWERABLE_PROBES[0], False),
    ]
    try:
        ing = client.post("/api/ingest", json={"source": sample["source"], "text": sample["content"]})
        if ing.status_code >= 400:
            return [f"ingest failed: HTTP {ing.status_code}"]
        for query, expect_grounded in checks:
            last = "no response"
            for attempt in (1, 2, 3):
                r = client.post("/api/query", json={"query": query})
                if r.status_code == 200 and r.json()["grounded"] is expect_grounded:
                    last = ""
                    break
                last = f"HTTP {r.status_code}" if r.status_code != 200 else f"grounded={r.json()['grounded']}"
                if attempt < 3:
                    time.sleep(int(r.headers.get("retry-after", "10")) + 1)
            if last:
                problems.append(
                    f"{'answerable' if expect_grounded else 'unanswerable'} question failed: {last}"
                )
    finally:
        client.request("DELETE", "/api/documents")
    return problems


def report(results: list[CaseResult], responses: list[dict[str, Any]], url: str | None) -> str:
    s = summarize(results)
    lines = [
        "# Gold-set evaluation",
        "",
        f"Target: {url or 'in-process app'} · cases: {len(results)} · generated {time.strftime('%Y-%m-%d')}",
        "",
        "| Case | Type | Grounded | Top score | Sections | Cites ok | Facts | Model | Latency | Result |",
        "| :-- | :-- | :-- | --: | :-- | :-- | :-- | :-- | --: | :-- |",
    ]
    for r, d in zip(results, responses, strict=True):
        t = d["telemetry"]
        lines.append(
            f"| {r.id} | {r.type} | {'yes' if r.grounded else 'no'} | {r.top_score:.3f} | {r.sections_found}/{r.sections_expected} "
            f"| {r.markers_correct}/{r.markers_total} | {r.patterns_matched}/{r.patterns_expected} "
            f"| {t['model_used'] or '-'} | {t['timing_ms']['total_ms']} ms | {'PASS' if r.passed else 'FAIL'} |"
        )
    lines += [
        "",
        "| Metric | Value | Definition |",
        "| :-- | --: | :-- |",
        f"| Recall@5 | {pct(s['recall_at_k'])} | Target sections present in the top-5 reranked sources (answerable cases) |",
        f"| Retrieval precision@5 | {pct(s['retrieval_precision_at_k'])} | Top-5 sources that come from a target section |",
        f"| Citation precision | {pct(s['citation_precision'])} | Inline `[n]` markers that point at a target section |",
        f"| No-answer accuracy | {pct(s['no_answer_accuracy'])} | Unanswerable case returns `grounded: false` |",
        f"| Overall pass rate | {pct(s['pass_rate'])} | Grounded and every expected fact pattern present (or correct refusal) |",
        "",
        "Retrieval precision is bounded by corpus size: the sample has only 7 chunks and each question has one or two "
        "relevant sections, so the 5 reranked slots always include some off-target chunks.",
    ]
    return "\n".join(lines)


def calibrate() -> str:
    from app.config import get_settings
    from app.container import get_container
    from app.domain.types import TenantContext
    from app.services.ingestion import IngestInput, IngestionService
    from app.services.query import QueryService, Thresholds

    s, c = get_settings(), get_container()
    tenant = TenantContext("c" * 32, int(time.time()) + 900)
    svc = QueryService(c, Thresholds(s.rerank_min_score, s.rerank_keep_score, s.rerank_warn_score))
    text = (ROOT / "data" / "sample-corpus.md").read_text(encoding="utf-8")
    try:
        IngestionService(c, s.chunk_limits).ingest(tenant, IngestInput("helios-cache-spec.md", text))
        rows: list[tuple[str, bool, float]] = []
        for case in GOLD:
            top = svc.retrieve(tenant, case["query"]).ranked
            rows.append((case["id"], case["expect_grounded"], (top[0][1] or 0.0) if top else 0.0))
        for i, q in enumerate(UNANSWERABLE_PROBES, 1):
            top = svc.retrieve(tenant, q).ranked
            rows.append((f"P{i}", False, (top[0][1] or 0.0) if top else 0.0))
    finally:
        c.qdrant.delete_tenant(tenant)
    out = [
        "# Threshold calibration (retrieval only, no LLM)",
        "",
        "| Query | Should answer | Top rerank score |",
        "| :-- | :-- | --: |",
    ]
    out += [f"| {i} | {'yes' if a else 'no'} | {sc:.3f} |" for i, a, sc in rows]
    g = suggest_threshold([sc for _, a, sc in rows if a], [sc for _, a, sc in rows if not a])
    out += [
        "",
        f"Weakest answerable: {g['min_answerable']:.3f} · strongest unanswerable: {g['max_unanswerable']:.3f} "
        f"· gap: {g['gap']:.3f} · midpoint: {g['suggested']}",
        f"Configured `RERANK_MIN_SCORE`: {s.rerank_min_score}",
    ]
    return "\n".join(out)


def main() -> None:
    logging.disable(logging.CRITICAL)
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--url", help="base URL of a deployed instance (default: in-process app)")
    p.add_argument(
        "--calibrate", action="store_true", help="print top rerank scores and a suggested threshold"
    )
    p.add_argument("--smoke", action="store_true", help="quick health check; exit code 1 on failure")
    p.add_argument("--out", type=Path, help="also write the Markdown report to this file")
    a = p.parse_args()
    if a.smoke:
        problems = smoke(a.url)
        print("SMOKE FAIL: " + "; ".join(problems) if problems else "SMOKE OK")
        sys.exit(1 if problems else 0)
    if a.calibrate:
        text = calibrate()
    else:
        results, responses = run(a.url)
        text = report(results, responses, a.url)
    print(text)
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
