import math


def estimate_tokens(text: str) -> int:
    """Deterministic token estimate: blends a word-based and a char-based estimate.

    Words (x1.33) suit prose; chars/4 suits code, punctuation and URLs. Slightly conservative on
    purpose: it gates chunk size, it is not used for billing.
    """
    if not text:
        return 0
    by_words = len(text.split()) * 1.33
    by_chars = len(text) / 4
    return max(1, math.ceil((by_words + by_chars) / 2))
