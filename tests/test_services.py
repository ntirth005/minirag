from pathlib import Path

from app.domain.types import TenantContext
from app.services.ingestion import IngestInput, IngestionService
from app.services.query import QueryService, Thresholds
from tests.fakes import make_container

TENANT = TenantContext("t1", 9_999_999_999)
TH = Thresholds(0.25, 0.20, 0.50)
SAMPLE = Path("app/data/sample-corpus.md").read_text()


def indexed(score: float, llm: str = "Answer [1][9]."):
    c, fake_llm = make_container(score, llm)
    IngestionService(c).ingest(TENANT, IngestInput("s.md", SAMPLE))
    return c, fake_llm


def test_ingest_links_chunks_scopes_tenant_and_deduplicates():
    c, _ = make_container(0.9)
    svc = IngestionService(c)
    first = svc.ingest(TENANT, IngestInput("s.md", SAMPLE))
    stored = c.qdrant.stored  # type: ignore[attr-defined]
    assert first["stats"]["chunk_count"] == len(stored) == 2
    assert stored[0].payload["prev_chunk_id"] is None
    assert stored[1].payload["prev_chunk_id"] == stored[0].id
    assert all(p.payload["tenant_id"] == "t1" for p in stored)
    again = svc.ingest(TENANT, IngestInput("s.md", SAMPLE))
    assert again["stats"]["deduplicated"] is True and again["doc_id"] == first["doc_id"]


def test_low_confidence_short_circuits_without_calling_llm():
    c, llm = indexed(0.1)
    r = QueryService(c, TH).query(TENANT, "pricing?")
    assert (r["grounded"], r["no_answer_reason"]) == (False, "low_retrieval_confidence")
    assert r["telemetry"]["timing_ms"]["llm_ms"] == 0
    assert r["telemetry"]["estimated_cost_usd"]["llm"] == 0
    assert llm.calls == 0


def test_empty_index_says_no_document_instead_of_insufficient_evidence():
    c, llm = make_container(0.9)  # nothing ingested
    r = QueryService(c, TH).query(TENANT, "replication?")
    assert (r["grounded"], r["no_answer_reason"]) == (False, "no_documents")
    assert "No document is attached" in r["answer"] and llm.calls == 0


def test_answer_is_audited_and_cited_sources_flagged():
    c, _ = indexed(0.9)
    r = QueryService(c, TH).query(TENANT, "replication?", top_k=2)
    assert r["grounded"] and r["answer"] == "Answer [1]."
    assert r["telemetry"]["citations_repaired"] == 1
    assert r["telemetry"]["confidence_band"] == "high"
    assert [s["citation_index"] for s in r["sources"] if s["cited"]] == [1]
    assert len(r["sources"]) == 2


def test_low_band_and_insufficient_evidence_sentinel():
    c, _ = indexed(0.3)
    assert QueryService(c, TH).query(TENANT, "q?", top_k=2)["telemetry"]["confidence_band"] == "low"
    c2, _ = indexed(0.9, "INSUFFICIENT_EVIDENCE")
    r = QueryService(c2, TH).query(TENANT, "q?", top_k=2)
    assert (r["grounded"], r["no_answer_reason"]) == (False, "llm_insufficient_evidence")


def test_rerank_off_skips_the_reranker_and_the_confidence_gate():
    # A score of 0.1 would short-circuit with the reranker on; off, the LLM runs on RRF order.
    c, llm = indexed(0.1)
    r = QueryService(c, TH).query(TENANT, "replication?", top_k=2, rerank=False)
    assert r["grounded"] and llm.calls == 1
    t = r["telemetry"]
    assert t["reranker_enabled"] is False and t["top_confidence_pct"] is None
    assert t["confidence_band"] == "none" and t["timing_ms"]["rerank_ms"] == 0
    assert t["tokens"]["rerank_tokens"] == 0 and t["estimated_cost_usd"]["rerank"] == 0
    assert len(r["sources"]) == 2 and all(s["rerank_score"] is None for s in r["sources"])
    # Dense cosine stands in for the missing rerank score (uncalibrated, so it does not gate).
    assert [s["cosine_score"] for s in r["sources"]] == [0.8, 0.75] and t["top_cosine"] == 0.8
    on = QueryService(c, TH).query(TENANT, "replication?", top_k=2)
    assert on["telemetry"]["top_cosine"] == 0.8 and all(s["cosine_score"] is not None for s in on["sources"])


def test_overlap_is_part_of_the_full_text_that_is_reranked_and_cited():
    c, _ = indexed(0.9)
    stored = c.qdrant.stored  # type: ignore[attr-defined]
    assert any(p.payload["overlap_before"] or p.payload["overlap_after"] for p in stored)
    QueryService(c, TH).query(TENANT, "replication?", top_k=3)
    by_text = {p.payload["contextual_text"]: p.payload for p in stored}
    for d in c.jina.last_docs:  # type: ignore[attr-defined]
        p = by_text[d]
        assert p["overlap_before"] in p["display_text"] and p["overlap_after"] in p["display_text"]
        assert p["display_text"] in d  # reranked and embedded with the overlap, not without it


def test_chunk_limits_come_from_settings_and_are_validated(monkeypatch):
    import pytest
    from pydantic import ValidationError

    from app.config import Settings

    base = {
        "qdrant_url": "http://q",
        "qdrant_api_key": "k",
        "jina_api_key": "k",
        "llm_api_key": "k",
        "session_secret": "s" * 32,
        "cron_secret": "c" * 16,
    }
    s = Settings(**base, _env_file=None)
    assert (s.chunk_limits.target, s.chunk_limits.hard_cap) == (900, 1200)
    tuned = Settings(**base, chunk_target_tokens=700, chunk_hard_cap_tokens=900, _env_file=None)
    assert (tuned.chunk_limits.target, tuned.chunk_limits.hard_cap) == (700, 900)
    with pytest.raises(ValidationError):
        Settings(**base, chunk_target_tokens=900, chunk_hard_cap_tokens=950, _env_file=None)


# ---- per-session LLM budget

import pytest  # noqa: E402

from app.infra.errors import QuotaExceeded  # noqa: E402


def test_only_answers_that_reach_the_llm_are_counted():
    c, llm = indexed(0.9)
    svc = QueryService(c, TH, llm_call_limit=3)
    first = svc.query(TENANT, "replication?")
    assert first["usage"] == {"llm_calls_used": 1, "llm_calls_limit": 3}
    svc.query(TENANT, "replication again?")
    assert c.qdrant.llm_used == 2 and llm.calls == 2  # type: ignore[attr-defined]


def test_the_call_after_the_limit_is_refused_and_does_not_call_the_model():
    c, llm = indexed(0.9)
    svc = QueryService(c, TH, llm_call_limit=2)
    svc.query(TENANT, "one?")
    svc.query(TENANT, "two?")
    with pytest.raises(QuotaExceeded) as e:
        svc.query(TENANT, "three?")
    assert (e.value.used, e.value.limit) == (2, 2) and llm.calls == 2


def test_out_of_document_questions_are_free_even_when_the_budget_is_spent():
    c, llm = indexed(0.05)  # best rerank score below the 0.25 gate: the model is never called
    c.qdrant.llm_used = 99  # type: ignore[attr-defined]
    out = QueryService(c, TH, llm_call_limit=15).query(TENANT, "capital of France?")
    assert out["grounded"] is False and out["no_answer_reason"] == "low_retrieval_confidence"
    assert llm.calls == 0 and c.qdrant.llm_used == 99  # type: ignore[attr-defined]
    assert "usage" not in out


def test_no_limit_means_no_counting():
    c, _ = indexed(0.9)
    out = QueryService(c, TH).query(TENANT, "replication?")
    assert "usage" not in out and c.qdrant.llm_used == 0  # type: ignore[attr-defined]
