"""Nothing outside the documented routes and the three static assets may be reachable."""

import pytest
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


@pytest.mark.parametrize(
    "path",
    [
        "/app/main.py",
        "/main.py",
        "/app/config.py",
        "/.env",
        "/.env.example",
        "/.git/config",
        "/pyproject.toml",
        "/requirements.txt",
        "/vercel.json",
        "/Dockerfile",
        "/README.md",
        "/uv.lock",
        "/docs/api.md",
        "/eval/results.md",
        "/app/data/sample-corpus.md",
        "/static/",
        "/static/../main.py",
        "/static/..%2fconfig.py",
        "/static/%2e%2e/config.py",
        "/static/%2e%2e%2fconfig.py",
        "/static/../../.env",
        "/static/missing.js",
        "/static/index.html",
        "/static/app.js",
        "/static/style.css",
        "/openapi.json",
        "/docs",
        "/redoc",
        "/api",
        "/api/",
        "/index.html",
        "/robots.txt",
    ],
)
def test_internal_and_unknown_paths_return_404_envelope(path: str):
    r = client.get(path)
    assert r.status_code == 404, path
    assert r.json()["error"]["code"] == "ERR_NOT_FOUND"
    assert "Traceback" not in r.text and "main.py" not in r.json()["error"]["message"]


@pytest.mark.parametrize("path", ["/api/health/", "/api/documents/", "/api/sample/", "/api/cron/cleanup/"])
def test_trailing_slash_variants_are_not_redirected_to_real_routes(path: str):
    r = client.get(path, follow_redirects=False)
    assert r.status_code == 404


def test_wrong_method_uses_the_error_envelope():
    r = client.post("/api/sample")
    assert r.status_code == 405 and r.json()["error"]["code"] == "ERR_METHOD_NOT_ALLOWED"


def test_only_the_page_and_api_routes_exist():
    """The UI is one self-contained HTML file; no /static route and no other file is reachable."""
    page = client.get("/")
    assert page.status_code == 200 and "text/html" in page.headers["content-type"]
    assert "/static/" not in page.text  # CSS and JS are inline, so nothing else needs to be fetched
    paths = {getattr(r, "path", "") for r in app.routes}
    assert all(p == "/" or p.startswith("/api/") for p in paths), paths
    assert "<!-- @" not in page.text  # every placeholder was filled


def test_ui_source_files_are_not_reachable_by_url():
    for path in (
        "/web/index.html",
        "/web/css/style.css",
        "/web/js/00-core.js",
        "/js/00-core.js",
        "/css/style.css",
    ):
        assert client.get(path).status_code == 404, path
