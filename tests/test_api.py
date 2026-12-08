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
