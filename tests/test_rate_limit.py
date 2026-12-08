from fastapi.testclient import TestClient

import app.main as main
from app.infra.rate_limiter import SlidingWindowLimiter
from tests.fakes import make_container


def test_window_blocks_then_recovers_and_reports_retry_after():
    lim = SlidingWindowLimiter(2, 60)
    assert lim.check("a", 0) == (True, 0)
    assert lim.check("a", 10) == (True, 0)
    allowed, retry = lim.check("a", 20)
    assert not allowed and retry == 40  # oldest hit leaves the window at t=60
    assert lim.check("b", 20) == (True, 0)  # other keys are independent
    assert lim.check("a", 60) == (True, 0)  # window slid past the first hit


def test_rejected_hits_are_not_counted():
    lim = SlidingWindowLimiter(1, 10)
    lim.check("a", 0)
    for t in (1, 2, 3):
        assert not lim.check("a", t)[0]
    assert lim.check("a", 10) == (True, 0)


def test_query_endpoint_returns_429_envelope_with_retry_after():
    container, _ = make_container(0.9)
    original, main.get_container = main.get_container, lambda: container
    try:
        client = TestClient(main.app)
        codes = [client.post("/api/query", json={"query": "hello there"}).status_code for _ in range(7)]
        assert codes[:6] == [200] * 6 and codes[6] == 429
        r = client.post("/api/query", json={"query": "hello there"})
        assert r.json()["error"]["code"] == "ERR_RATE_LIMITED"
        assert int(r.headers["retry-after"]) >= 1 and r.json()["error"]["retry_after_sec"] >= 1
    finally:
        main.get_container = original


def test_new_sessions_from_one_ip_still_hit_the_ip_limit():
    container, _ = make_container(0.9)
    original, main.get_container = main.get_container, lambda: container
    try:
        codes = [
            TestClient(main.app).post("/api/query", json={"query": "hello there"}).status_code
            for _ in range(13)
        ]
        assert codes.count(200) == 12 and codes[-1] == 429
    finally:
        main.get_container = original
