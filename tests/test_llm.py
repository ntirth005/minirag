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


def sse(*chunks: dict, done: bool = True) -> httpx.Response:
    body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + ("data: [DONE]\n\n" if done else "")
    return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})


def delta(text: str) -> dict:
    return {"choices": [{"delta": {"content": text}}]}


def test_stream_yields_deltas_then_result_and_falls_back_before_first_token():
    seen: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        model = json.loads(req.content)["model"]
        seen.append(model)
        if model == "m1":
            return httpx.Response(429)
        return sse(
            delta("Hel"),
            delta("lo [1]."),
            {"choices": [], "usage": {"prompt_tokens": 5, "completion_tokens": 2}},
        )

    items = list(client(handler).stream("s", "u"))
    assert seen == ["m1", "m2"]
    assert items[:2] == ["Hel", "lo [1]."]
    final = items[-1]
    assert (final.model, final.content, final.fallback_triggered, final.prompt_tokens) == (
        "m2",
        "Hello [1].",
        True,
        5,
    )


def test_stream_all_models_busy_raises():
    with pytest.raises(UpstreamError):
        list(client(lambda req: httpx.Response(429)).stream("s", "u"))


# ---- DeepSeek first, free chain as the fallback

from app.infra.llm import FallbackLlm  # noqa: E402

DEEPSEEK = "https://api.deepseek.com"


def test_deepseek_requests_switch_thinking_off():
    bodies: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(req.content))
        return ok("fine")

    client(handler, DEEPSEEK, ["deepseek-flash"]).complete("s", "u")
    assert bodies[0]["thinking"] == {"type": "disabled"}


def test_primary_answers_and_the_free_chain_is_not_called():
    calls: list[str] = []

    def free(req: httpx.Request) -> httpx.Response:
        calls.append("free")
        return ok("free")

    llm = FallbackLlm(client(lambda r: ok("deepseek"), DEEPSEEK, ["deepseek-flash"]), client(free))
    result = llm.complete("s", "u")
    assert (result.content, result.fallback_triggered, calls) == ("deepseek", False, [])


def test_free_chain_answers_when_the_primary_fails_and_is_flagged_as_fallback():
    llm = FallbackLlm(
        client(lambda r: httpx.Response(500), DEEPSEEK, ["deepseek-flash"]), client(lambda r: ok("free"))
    )
    result = llm.complete("s", "u")
    assert (result.content, result.fallback_triggered) == ("free", True)


def test_a_bad_primary_key_also_falls_back():
    llm = FallbackLlm(
        client(lambda r: httpx.Response(401, text="bad key"), DEEPSEEK, ["deepseek-flash"]),
        client(lambda r: ok("free")),
    )
    assert llm.complete("s", "u").content == "free"


def test_both_providers_failing_raises():
    llm = FallbackLlm(
        client(lambda r: httpx.Response(500), DEEPSEEK, ["deepseek-flash"]),
        client(lambda r: httpx.Response(429)),
    )
    with pytest.raises(UpstreamError):
        llm.complete("s", "u")


def test_stream_falls_back_only_before_the_first_token():
    llm = FallbackLlm(
        client(lambda r: httpx.Response(503), DEEPSEEK, ["deepseek-flash"]),
        client(lambda r: sse(delta("Hi [1]."), {"choices": [], "usage": {}})),
    )
    items = list(llm.stream("s", "u"))
    assert items[0] == "Hi [1]." and items[-1].fallback_triggered is True
