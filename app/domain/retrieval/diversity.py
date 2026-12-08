import re
from collections.abc import Callable, Sequence

JACCARD_THRESHOLD = 0.85
_TOKEN = re.compile(r"[\w]+", re.UNICODE)


def _token_set(text: str) -> frozenset[str]:
    return frozenset(_TOKEN.findall(text.lower()))


def jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    if not a and not b:
        return 1.0
    return len(a & b) / len(a | b)


def drop_near_duplicates[T](
    items: Sequence[T], doc_of: Callable[[T], str], text_of: Callable[[T], str]
) -> list[T]:
    """MMR-style diversity guard over rank-ordered fused candidates.

    Drops a candidate from the same document whose token-set Jaccard similarity to an already
    accepted candidate exceeds 0.85, so reranker slots stay diverse.
    """
    kept: list[tuple[T, str, frozenset[str]]] = []
    for item in items:
        doc, tokens = doc_of(item), _token_set(text_of(item))
        if any(d == doc and jaccard(s, tokens) > JACCARD_THRESHOLD for _, d, s in kept):
            continue
        kept.append((item, doc, tokens))
    return [item for item, _, _ in kept]
