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
    assert first["stats"]["chunk_count"] == len(stored) == 7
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


def test_answer_is_audited_and_cited_sources_flagged():
    c, _ = indexed(0.9)
    r = QueryService(c, TH).query(TENANT, "replication?", top_k=3)
    assert r["grounded"] and r["answer"] == "Answer [1]."
    assert r["telemetry"]["citations_repaired"] == 1
    assert r["telemetry"]["confidence_band"] == "high"
    assert [s["citation_index"] for s in r["sources"] if s["cited"]] == [1]
    assert len(r["sources"]) == 3


def test_low_band_and_insufficient_evidence_sentinel():
    c, _ = indexed(0.3)
    assert QueryService(c, TH).query(TENANT, "q?", top_k=2)["telemetry"]["confidence_band"] == "low"
    c2, _ = indexed(0.9, "INSUFFICIENT_EVIDENCE")
    r = QueryService(c2, TH).query(TENANT, "q?", top_k=2)
    assert (r["grounded"], r["no_answer_reason"]) == (False, "llm_insufficient_evidence")


def test_rerank_off_skips_the_reranker_and_the_confidence_gate():
    # A score of 0.1 would short-circuit with the reranker on; off, the LLM runs on RRF order.
    c, llm = indexed(0.1)
    r = QueryService(c, TH).query(TENANT, "replication?", top_k=3, rerank=False)
    assert r["grounded"] and llm.calls == 1
    t = r["telemetry"]
    assert t["reranker_enabled"] is False and t["top_confidence_pct"] is None
    assert t["confidence_band"] == "none" and t["timing_ms"]["rerank_ms"] == 0
    assert t["tokens"]["rerank_tokens"] == 0 and t["estimated_cost_usd"]["rerank"] == 0
    assert len(r["sources"]) == 3 and all(s["rerank_score"] is None for s in r["sources"])
    # Dense cosine stands in for the missing rerank score (uncalibrated, so it does not gate).
    assert [s["cosine_score"] for s in r["sources"]] == [0.8, 0.75, 0.7] and t["top_cosine"] == 0.8
    on = QueryService(c, TH).query(TENANT, "replication?", top_k=3)
    assert on["telemetry"]["top_cosine"] == 0.8 and all(s["cosine_score"] is not None for s in on["sources"])
