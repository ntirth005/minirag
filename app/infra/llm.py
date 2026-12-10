import json
import logging
from collections.abc import Iterator
from dataclasses import dataclass, replace
from typing import Any

import httpx

from app.infra.errors import UpstreamError
from app.infra.obs import log_event

log = logging.getLogger("minirag.llm")


def _fallback(reason: str, model: str, http_status: int | None) -> None:
    """One catalogue event per skipped model so the fallback rate can be counted from the logs."""
    log_event(
        log, logging.WARNING, "llm.fallback", failed_model=model, reason=reason, http_status=http_status
    )


@dataclass(frozen=True)
class LlmResult:
    content: str
    model: str
    fallback_triggered: bool
    prompt_tokens: int
    completion_tokens: int


def _reasoning_params(base_url: str, model: str, effort: str) -> dict[str, Any]:
    """Provider-specific switches that keep reasoning out of the answer and the latency budget."""
    if "openrouter.ai" in base_url:
        return {"reasoning": {"enabled": False}}  # ignored by models without reasoning
    if "deepseek.com" in base_url:
        return {"thinking": {"type": "disabled"}}  # the flash model thinks by default, which costs seconds
    if "groq.com" not in base_url:
        return {}
    if model.startswith("openai/gpt-oss"):
        return {"reasoning_effort": effort, "include_reasoning": False}
    if model.startswith("qwen/"):
        return {"reasoning_effort": "none", "reasoning_format": "hidden"}
    return {}


class LlmClient:
    """OpenAI-compatible chat completions with an ordered model fallback chain."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model_chain: list[str],
        reasoning_effort: str = "low",
        http: httpx.Client | None = None,
    ):
        self._base = base_url.rstrip("/")
        self._chain = model_chain
        self._effort = reasoning_effort
        self._http = http or httpx.Client(headers={"Authorization": f"Bearer {api_key}"})

    @property
    def first_model(self) -> str:
        return self._chain[0] if self._chain else "none"

    def complete(self, system: str, user: str) -> LlmResult:
        """Try each model in order; 429, 5xx, a network error or an empty completion advances the chain."""
        last_status: int | None = None
        for i, model in enumerate(self._chain):
            body = {
                "model": model,
                "temperature": 0.1,
                "max_completion_tokens": 1200,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                **_reasoning_params(self._base, model, self._effort),
            }
            try:
                res = self._http.post(f"{self._base}/chat/completions", json=body, timeout=30)
                extra = _reasoning_params(self._base, model, self._effort)
                if res.status_code == 400 and extra:  # model rejects the optional parameter: retry plain
                    for k in extra:
                        body.pop(k)
                    res = self._http.post(f"{self._base}/chat/completions", json=body, timeout=30)
            except httpx.HTTPError:
                _fallback("network_error", model, None)
                continue
            last_status = res.status_code
            if res.status_code == 429 or res.status_code >= 500:
                _fallback(
                    "rate_limited" if res.status_code == 429 else "server_error", model, res.status_code
                )
                continue
            if res.status_code >= 400:
                raise UpstreamError("llm", f"HTTP {res.status_code} {res.text[:200]}", res.status_code)
            data = res.json()
            content = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
            if not content.strip():
                _fallback("empty_completion", model, None)
                continue
            usage = data.get("usage") or {}
            return LlmResult(
                content.strip(),
                model,
                i > 0,
                int(usage.get("prompt_tokens", 0)),
                int(usage.get("completion_tokens", 0)),
            )
        raise UpstreamError("llm", "all models in the fallback chain failed", last_status or 429)

    def stream(self, system: str, user: str) -> Iterator[str | LlmResult]:
        """Yield text deltas, then one final LlmResult.

        The chain only advances before the first token: once text has been streamed, a failure is raised
        so the caller can keep the partial answer and mark it incomplete.
        """
        last_status: int | None = None
        for i, model in enumerate(self._chain):
            extra = _reasoning_params(self._base, model, self._effort)
            for attempt in (extra, {}) if extra else ({},):
                body = {
                    "model": model,
                    "temperature": 0.1,
                    "max_completion_tokens": 1200,
                    "stream": True,
                    "stream_options": {"include_usage": True},
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                    **attempt,
                }
                parts: list[str] = []
                usage: dict[str, Any] = {}
                try:
                    with self._http.stream(
                        "POST", f"{self._base}/chat/completions", json=body, timeout=30
                    ) as res:
                        last_status = res.status_code
                        if res.status_code == 400 and attempt:
                            res.read()
                            continue  # model rejects the optional parameter: retry plain
                        if res.status_code == 429 or res.status_code >= 500:
                            _fallback(
                                "rate_limited" if res.status_code == 429 else "server_error",
                                model,
                                res.status_code,
                            )
                            break
                        if res.status_code >= 400:
                            res.read()
                            raise UpstreamError(
                                "llm", f"HTTP {res.status_code} {res.text[:200]}", res.status_code
                            )
                        for line in res.iter_lines():
                            if not line.startswith("data:"):
                                continue
                            raw = line[5:].strip()
                            if raw == "[DONE]":
                                break
                            try:
                                chunk = json.loads(raw)
                            except ValueError:
                                continue
                            usage = chunk.get("usage") or usage
                            delta = ((chunk.get("choices") or [{}])[0].get("delta") or {}).get("content")
                            if delta:
                                parts.append(delta)
                                yield delta
                except httpx.HTTPError as e:
                    if parts:
                        raise UpstreamError("llm", f"stream interrupted: {e}", 502) from e
                    _fallback("network_error", model, None)
                    break
                if parts:
                    text = "".join(parts).strip()
                    yield LlmResult(
                        text,
                        model,
                        i > 0,
                        int(usage.get("prompt_tokens", 0)),
                        int(usage.get("completion_tokens", 0)),
                    )
                    return
                if res.status_code < 400:
                    _fallback("empty_completion", model, None)
                break
        raise UpstreamError("llm", "all models in the fallback chain failed", last_status or 429)


class FallbackLlm:
    """Try `primary`; if it fails before producing text, try `secondary` (here DeepSeek, then the free chain)."""

    def __init__(self, primary: LlmClient, secondary: LlmClient):
        self._primary, self._secondary = primary, secondary
        self._primary_name = primary.first_model

    def _log(self, e: UpstreamError) -> None:
        log_event(
            log,
            logging.WARNING,
            "llm.fallback",
            failed_model=self._primary_name,
            reason="provider_failed",
            http_status=e.status,
        )

    def complete(self, system: str, user: str) -> LlmResult:
        try:
            return self._primary.complete(system, user)
        except UpstreamError as e:
            self._log(e)
        return replace(self._secondary.complete(system, user), fallback_triggered=True)

    def stream(self, system: str, user: str) -> Iterator[str | LlmResult]:
        yielded = False
        try:
            for item in self._primary.stream(system, user):
                yielded = yielded or isinstance(item, str)
                yield item
            return
        except UpstreamError as e:
            if yielded:  # text already reached the user: let the caller keep it and mark it incomplete
                raise
            self._log(e)
        for item in self._secondary.stream(system, user):
            yield replace(item, fallback_triggered=True) if isinstance(item, LlmResult) else item
