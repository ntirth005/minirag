"""Token cost estimates. Rates are USD per 1M tokens; re-verify against pricing pages before release."""

PRICING_VERIFIED_ON = "2026-12-08"

JINA_USD_PER_M = 0.05

LLM_USD_PER_M: dict[str, tuple[float, float]] = {  # model -> (input, output)
    "openai/gpt-oss-20b": (0.17, 0.36),
    "openai/gpt-oss-120b": (0.33, 0.71),
    "qwen/qwen3.8-27b": (0.80, 4.00),
    # DeepSeek V4.1 Flash at its peak-hour rate (off-peak is half), verified 2026-12-10, cache misses only.
    "deepseek-flash": (0.30, 1.20),
}


def _per_token(usd_per_m: float, tokens: int) -> float:
    return usd_per_m * tokens / 1_000_000


def embed_cost_usd(tokens: int) -> float:
    return _per_token(JINA_USD_PER_M, tokens)


def rerank_cost_usd(tokens: int) -> float:
    return _per_token(JINA_USD_PER_M, tokens)


def llm_cost_usd(model: str, tokens_in: int, tokens_out: int) -> tuple[float, bool]:
    """Return (usd, known). Unknown models cost 0 and are flagged so a price is never invented."""
    if model.endswith(":free"):  # OpenRouter free-tier models
        return 0.0, True
    rate = LLM_USD_PER_M.get(model)
    if rate is None:
        return 0.0, False
    return _per_token(rate[0], tokens_in) + _per_token(rate[1], tokens_out), True


def round_usd(usd: float) -> float:
    return round(usd, 6)
