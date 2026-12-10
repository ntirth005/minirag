from fastapi.testclient import TestClient

import app.main as main
from app.main import app
from tests.fakes import make_container

client = TestClient(app)


def test_sample_endpoint_lists_five_suggested_queries():
    r = client.get("/api/sample")
    assert r.status_code == 200 and len(r.json()["suggested_queries"]) == 5


def test_validation_error_uses_canonical_envelope():
    r = client.post("/api/query", json={"query": "x"})
    assert r.status_code == 400
    err = r.json()["error"]
    assert err["code"] == "ERR_VALIDATION_FAILED" and err["request_id"] == r.headers["x-request-id"]
    assert r.headers["cache-control"] == "no-store"


def test_cross_origin_mutation_is_forbidden():
    r = client.post("/api/query", json={"query": "hello there"}, headers={"origin": "https://evil.example"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "ERR_FORBIDDEN_ORIGIN"


def test_ingest_then_query_sets_httponly_session_cookie_and_isolates_tenants():
    container, _ = make_container(0.9)
    original = main.get_container
    main.get_container = lambda: container  # type: ignore[assignment]
    try:
        text = "# Doc\n\n" + "Helios replicates every key to three nodes. " * 5
        r = client.post("/api/ingest", json={"text": text, "source": "d.md"})
        assert r.status_code == 201 and r.json()["stats"]["chunk_count"] >= 1
        assert "httponly" in r.headers["set-cookie"].lower()
        q = client.post("/api/query", json={"query": "How many nodes?"})  # same cookie jar
        assert q.status_code == 200 and q.json()["grounded"] is True
    finally:
        main.get_container = original


def _with_container(container):
    original = main.get_container
    main.get_container = lambda: container
    return original


def test_documents_chunks_delete_and_cleanup_flow():
    container, _ = make_container(0.9)
    original = _with_container(container)
    try:
        text = "# Doc\n\n" + "Helios replicates every key to three nodes. " * 5
        doc = client.post("/api/ingest", json={"text": text, "source": "d.md"}).json()
        listed = client.get("/api/documents").json()
        assert [d["doc_id"] for d in listed["documents"]] == [doc["doc_id"]]
        assert listed["documents"][0]["block_breakdown"]["prose"] >= 1
        assert listed["max_documents"] == 5

        chunks = client.get(f"/api/documents/{doc['doc_id']}/chunks")
        assert chunks.status_code == 200 and chunks.json()["chunks"][0]["short_id"]
        assert client.get("/api/documents/" + "a" * 24 + "/chunks").json()["error"]["code"] == "ERR_NOT_FOUND"
        assert client.get("/api/documents/not-an-id/chunks").status_code == 400

        assert client.delete(f"/api/documents?doc_id={doc['doc_id']}").json()["scope"] == "single"
        assert client.get("/api/documents").json()["documents"] == []

        bad = client.get("/api/cron/cleanup", headers={"authorization": "Bearer wrong"})
        assert bad.status_code == 401 and bad.json()["error"]["code"] == "ERR_UNAUTHORIZED"
        good = client.post("/api/cron/cleanup", headers={"authorization": "Bearer " + "c" * 16})
        assert good.status_code == 200 and good.json()["purged"] is True
        assert container.qdrant.purged_at > 0  # type: ignore[attr-defined]
    finally:
        main.get_container = original


def _events(body: str) -> list[tuple[str, dict]]:
    import json

    out = []
    for block in body.strip().split("\n\n"):
        name, data = block.split("\n", 1)
        out.append((name.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return out


def _call_with_container(container, fn):
    original = main.get_container
    main.get_container = lambda: container  # type: ignore[assignment]
    try:
        return fn()
    finally:
        main.get_container = original


def test_sse_stream_emits_sources_tokens_then_audited_done():
    container, _ = make_container(0.9)

    def run():
        text = "# Doc\n\n" + "Helios replicates every key to three nodes. " * 5
        assert client.post("/api/ingest", json={"text": text, "source": "d.md"}).status_code == 201
        return client.post(
            "/api/query", json={"query": "How many nodes?"}, headers={"accept": "text/event-stream"}
        )

    r = _call_with_container(container, run)
    assert r.headers["content-type"].startswith("text/event-stream")
    assert r.headers["cache-control"] == "no-store, no-transform"
    ev = _events(r.text)
    names = [n for n, _ in ev]
    assert names[0] == "sources" and names[-1] == "done" and "token" in names
    done = ev[-1][1]
    assert done["answer"] == "Answer [1]."  # the invalid [9] is stripped from the authoritative text
    assert done["telemetry"]["timing_ms"]["ttft_ms"] >= 0


def test_sse_no_answer_short_circuit_has_no_tokens():
    container, llm = make_container(0.05)

    def run():
        text = "# Doc\n\n" + "Helios replicates every key to three nodes. " * 5
        client.post("/api/ingest", json={"text": text, "source": "d.md"})
        return client.post(
            "/api/query", json={"query": "What is the CEO salary?"}, headers={"accept": "text/event-stream"}
        )

    ev = _events(_call_with_container(container, run).text)
    assert [n for n, _ in ev] == ["sources", "done"] and ev[-1][1]["grounded"] is False and llm.calls == 0


# ---- session countdown, LLM budget and housekeeping


def test_session_endpoint_reports_the_countdown_and_budget():
    container, _ = make_container(0.9)

    def run():
        return TestClient(main.app).get("/api/session")  # a fresh browser: no cookie yet

    r = _call_with_container(container, run)
    body = r.json()
    assert r.status_code == 200 and "httponly" in r.headers["set-cookie"].lower()
    assert 3590 <= body["seconds_left"] <= 3600 and body["ttl_seconds"] == 3600
    assert body["llm_calls_used"] == 0 and body["llm_calls_limit"] == 15
    assert body["expires_at"].endswith("Z")


def test_the_quota_error_is_a_clear_429_in_json_and_in_the_stream():
    container, llm = make_container(0.9)
    container.qdrant.llm_used = 15  # type: ignore[attr-defined]

    def run():
        text = "# Doc\n\n" + "Helios replicates every key to three nodes. " * 5
        client.post("/api/ingest", json={"text": text, "source": "d.md"})
        plain = client.post("/api/query", json={"query": "How many nodes?"})
        sse = client.post(
            "/api/query", json={"query": "How many nodes?"}, headers={"accept": "text/event-stream"}
        )
        return plain, sse

    plain, sse = _call_with_container(container, run)
    assert plain.status_code == 429 and plain.json()["error"]["code"] == "ERR_LLM_QUOTA"
    assert plain.json()["error"]["details"]["llm_calls_limit"] == 15
    last_event, payload = _events(sse.text)[-1]
    assert last_event == "error" and payload["error"]["code"] == "ERR_LLM_QUOTA"
    assert llm.calls == 0


def test_ingest_purges_expired_data_at_most_every_ten_minutes():
    container, _ = make_container(0.9)
    main._last_purge = 0.0

    def run():
        text = "# Doc\n\n" + "Helios replicates every key to three nodes. " * 5
        client.post("/api/ingest", json={"text": text, "source": "a.md"})
        first = container.qdrant.purged_at  # type: ignore[attr-defined]
        container.qdrant.purged_at = 0  # type: ignore[attr-defined]
        client.post("/api/ingest", json={"text": text + " more", "source": "b.md"})
        return first, container.qdrant.purged_at  # type: ignore[attr-defined]

    first, second = _call_with_container(container, run)
    assert first > 0 and second == 0  # the second ingest, seconds later, did not sweep again
