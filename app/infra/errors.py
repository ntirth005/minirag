from typing import Literal


class UpstreamError(Exception):
    """A provider (Qdrant, Jina or the LLM) failed or timed out."""

    def __init__(self, provider: Literal["qdrant", "jina", "llm"], message: str, status: int | None = None):
        super().__init__(f"{provider}: {message}")
        self.provider = provider
        self.status = status


class QuotaExceeded(Exception):
    """The session has used all of its LLM calls; retrieval still works, answers wait for a new session."""

    def __init__(self, used: int, limit: int, seconds_left: int):
        super().__init__(
            f"You have used all {limit} AI answers for this session. "
            "Search and the chunk inspector still work; a new session starts when this one expires."
        )
        self.used, self.limit, self.seconds_left = used, limit, seconds_left


class InputError(Exception):
    """The caller's input is unacceptable; `code` is an envelope error code (e.g. ERR_PAYLOAD_TOO_LARGE)."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
