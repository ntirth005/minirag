import os

# Deterministic settings for tests; set before any app module reads them.
os.environ.update(
    QDRANT_URL="http://localhost:6333",
    QDRANT_API_KEY="k",
    JINA_API_KEY="k",
    LLM_API_KEY="k",
    SESSION_SECRET="s" * 32,
    CRON_SECRET="c" * 16,
)

import pytest


@pytest.fixture(autouse=True)
def _fresh_rate_limits():
    from app.api.deps import reset_rate_limits

    reset_rate_limits()
