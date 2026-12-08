import json

import httpx
import pytest

from app.infra.errors import UpstreamError
from app.infra.llm import LlmClient

OPENROUTER = "https://openrouter.ai/api/v1"


def client(handler, base: str = OPENROUTER, chain: list[str] | None = None) -> LlmClient:
    http = httpx.Client(transport=httpx.MockTransport(handler))
    return LlmClient(base, "key", chain or ["m1", "m2", "m3"], http=http)


def ok(content: str) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": content}}],
            "usage": {"prompt_tokens": 7, "completion_tokens": 3},
        },
    )


def test_falls_back_on_429_and_empty_completion():
    seen: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        model = json.loads(req.content)["model"]
        seen.append(model)
        return {"m1": httpx.Response(429), "m2": ok("  ")}.get(model, ok("Final [1]."))

    r = client(handler).complete("s", "u")
    assert seen == ["m1", "m2", "m3"]
    assert (r.model, r.content, r.fallback_triggered, r.prompt_tokens) == ("m3", "Final [1].", True, 7)


def test_first_model_success_is_not_a_fallback():
    r = client(lambda req: ok("Hi")).complete("s", "u")
    assert r.model == "m1" and not r.fallback_triggered


def test_raises_429_when_every_model_is_exhausted():
    with pytest.raises(UpstreamError) as e:
        client(lambda req: httpx.Response(503)).complete("s", "u")
    assert e.value.provider == "llm"


def test_openrouter_disables_reasoning_and_retries_without_it_on_400():
    bodies: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        bodies.append(body)
        return httpx.Response(400) if "reasoning" in body else ok("plain")

    r = client(handler, chain=["m1"]).complete("s", "u")
    assert r.content == "plain"
    assert bodies[0]["reasoning"] == {"enabled": False} and "reasoning" not in bodies[1]


def test_unknown_provider_gets_no_extra_parameters():
    bodies: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(req.content))
        return ok("x")

    client(handler, base="https://example.com/v1", chain=["m1"]).complete("s", "u")
    assert "reasoning" not in bodies[0] and "reasoning_effort" not in bodies[0]
