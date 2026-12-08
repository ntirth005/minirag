from typing import Literal


class UpstreamError(Exception):
    """A provider (Qdrant, Jina or the LLM) failed or timed out."""

    def __init__(self, provider: Literal["qdrant", "jina", "llm"], message: str, status: int | None = None):
        super().__init__(f"{provider}: {message}")
        self.provider = provider
        self.status = status


class InputError(Exception):
    """The caller's input is unacceptable; `code` is an envelope error code (e.g. ERR_PAYLOAD_TOO_LARGE)."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
