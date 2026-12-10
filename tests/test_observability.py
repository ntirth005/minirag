import json
import logging

from fastapi.testclient import TestClient

import app.main as main
from app.eval.log_summary import parse, summarize
from app.infra.obs import JsonFormatter, render, request_id_var, tenant_hash
from app.main import app
from app.services.query import QueryService, Thresholds
from tests.fakes import make_container
from tests.test_services import SAMPLE, TENANT, indexed  # noqa: F401

client = TestClient(app)


def _format(**fields: object) -> dict[str, object]:
    return json.loads(render("info", "query.completed", fields))


def test_record_is_valid_json_with_event_request_id_and_redaction():
    token = request_id_var.set("rid-1")
    try:
        out = _format(note='has "quotes"', cookie="secret-value", nested={"api_key": "k", "ok": 1})
    finally:
        request_id_var.reset(token)
    assert out["event"] == "query.completed" and out["request_id"] == "rid-1" and out["service"] == "minirag"
    assert out["note"] == 'has "quotes"'
    assert out["cookie"] == "[redacted]" and out["nested"] == {"api_key": "[redacted]", "ok": 1}


def test_redaction_masks_secrets_but_keeps_token_usage_counts():
    out = _format(
        tokens={"llm_prompt_tokens": 120, "embed_tokens": 8},
        access_token="t",
        token="t",
        session_secret="s",
        authorization="Bearer x",
    )
    assert out["tokens"] == {"llm_prompt_tokens": 120, "embed_tokens": 8}
    assert all(out[k] == "[redacted]" for k in ("access_token", "token", "session_secret", "authorization"))


def test_tenant_hash_is_short_stable_and_not_the_id():
    assert tenant_hash("abc") == tenant_hash("abc") and len(tenant_hash("abc")) == 12
    assert "abc" not in tenant_hash("abc")


def test_query_completed_carries_the_catalogue_fields_and_no_text(caplog):
    c, _ = indexed(0.9)
    with caplog.at_level(logging.INFO, logger="minirag.query"):
        QueryService(c, Thresholds(0.25, 0.20, 0.50)).query(TENANT, "secret question text?", top_k=3)
    rec = next(r for r in caplog.records if getattr(r, "event", None) == "query.completed")
    f = rec.fields
    assert {
        "tenant_hash",
        "grounded",
        "model_used",
        "fallback_triggered",
        "retrieved_count",
        "reranked_count",
        "top_rerank_score",
        "citations_repaired",
        "timing_ms",
        "tokens",
        "est_cost_usd",
    } <= f.keys()
    assert f["tenant_hash"] == tenant_hash(TENANT.tenant_id) and f["top_rerank_score"] == 0.9
    assert {"embed", "retrieve", "rerank", "llm", "total"} <= f["timing_ms"].keys()
    assert "secret question text" not in json.dumps(f) and TENANT.tenant_id not in json.dumps(f)


def test_short_circuit_logs_threshold(caplog):
    c, _ = indexed(0.1)
    with caplog.at_level(logging.INFO, logger="minirag.query"):
        QueryService(c, Thresholds(0.25, 0.20, 0.50)).query(TENANT, "pricing?")
    rec = next(r for r in caplog.records if getattr(r, "event", None) == "query.short_circuited")
    assert rec.fields["threshold"] == 0.25 and rec.fields["grounded"] is False


def test_ingest_completed_event(caplog):
    c, _ = make_container(0.9)
    from app.services.ingestion import IngestInput, IngestionService

    with caplog.at_level(logging.INFO, logger="minirag.ingest"):
        IngestionService(c).ingest(TENANT, IngestInput("s.md", SAMPLE))
        IngestionService(c).ingest(TENANT, IngestInput("s.md", SAMPLE))
    recs = [r.fields for r in caplog.records if getattr(r, "event", None) == "ingest.completed"]
    assert [r["deduplicated"] for r in recs] == [False, True]
    assert recs[0]["chunk_count"] == 7 and "embed" in recs[0]["timing_ms"]


def test_request_id_matches_header_body_and_log(caplog):
    container, _ = make_container(0.9)
    original = main.get_container
    main.get_container = lambda: container  # type: ignore[assignment]
    try:
        with caplog.at_level(logging.INFO):
            client.post(
                "/api/ingest", json={"text": "# D\n\n" + "Helios keeps three copies. " * 6, "source": "d.md"}
            )
            r = client.post("/api/query", json={"query": "How many copies?"})
    finally:
        main.get_container = original
    rid = r.headers["x-request-id"]
    assert r.json()["request_id"] == rid
    done = next(
        x
        for x in caplog.records
        if getattr(x, "event", None) == "request.completed" and x.fields["route"] == "/api/query"
    )
    assert done.fields["status"] == 200 and done.fields["method"] == "POST"


def test_rate_limit_and_rejection_events(caplog):
    from app.api.deps import reset_rate_limits

    reset_rate_limits()
    container, _ = make_container(0.9)
    original = main.get_container
    main.get_container = lambda: container  # type: ignore[assignment]
    try:
        with caplog.at_level(logging.WARNING):
            bad = client.post("/api/ingest", files={"file": ("x.exe", b"MZ", "application/octet-stream")})
            codes = [
                client.post("/api/query", json={"query": "How many copies?"}).status_code for _ in range(8)
            ]
    finally:
        main.get_container = original
        reset_rate_limits()
    assert bad.status_code >= 400 and 429 in codes
    rejected = next(x for x in caplog.records if getattr(x, "event", None) == "ingest.rejected")
    assert rejected.fields["error_code"].startswith("ERR_")
    limited = next(x for x in caplog.records if getattr(x, "event", None) == "security.rate_limit_exceeded")
    assert limited.fields["route"] == "/api/query" and limited.fields["retry_after_sec"] > 0


def test_log_summary_reads_ndjson_and_skips_noise():
    lines = [
        "Vercel banner line",
        json.dumps(
            {
                "event": "query.completed",
                "grounded": True,
                "model_used": "m1",
                "fallback_triggered": True,
                "timing_ms": {"embed": 100, "retrieve": 500, "rerank": 400, "llm": 3000, "total": 4100},
                "est_cost_usd": 0.0001,
            }
        ),
        json.dumps({"event": "query.short_circuited", "grounded": False, "timing_ms": {"total": 900}}),
        json.dumps({"event": "llm.fallback", "failed_model": "m0"}),
        "{broken json",
    ]
    text = summarize(parse(lines))
    assert "queries: 2" in text and "Answered: 1 · refused: 1" in text
    assert "Fallback model used: 1 of 1" in text and "llm.fallback ×1" in text


def test_smoke_check_passes_in_process_and_reports_failures(monkeypatch):
    import app.eval.run_eval as ev
    from app.api.deps import reset_rate_limits

    reset_rate_limits()
    container, _ = make_container(0.9)
    monkeypatch.setattr(main, "get_container", lambda: container)
    monkeypatch.setattr(ev.time, "sleep", lambda _s: None)
    problems = ev.smoke(None)
    # The fake container always answers, so the unanswerable probe is flagged and the answerable one is not.
    assert problems == ["unanswerable question failed: grounded=True"]
    reset_rate_limits()


def test_event_message_is_the_full_json_so_platform_handlers_show_the_fields(caplog):
    from app.infra.obs import log_event

    with caplog.at_level(logging.INFO, logger="minirag.x"):
        log_event(
            logging.getLogger("minirag.x"), logging.WARNING, "llm.fallback", failed_model="m", http_status=429
        )
    rec = caplog.records[0]
    line = json.loads(rec.getMessage())  # what a handler that prints only the message would show
    assert line["event"] == "llm.fallback" and line["failed_model"] == "m" and line["level"] == "warning"
    assert JsonFormatter().format(rec) == rec.getMessage()  # our own formatter does not wrap it twice


def test_plain_records_are_still_wrapped_as_json():
    rec = logging.LogRecord("minirag.x", logging.ERROR, "f", 1, "request.failed", None, None)
    assert json.loads(JsonFormatter().format(rec))["event"] == "request.failed"
