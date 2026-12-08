"""Builds the single-page UI from its source files.

The UI is authored as separate HTML, CSS and JavaScript files under app/web, but served as ONE document
at `/`. There is deliberately no static-file route, so nothing under app/web is reachable by URL.
"""

from functools import lru_cache
from pathlib import Path

WEB = Path(__file__).parent / "web"


@lru_cache(maxsize=1)
def render_page() -> str:
    html = (WEB / "index.html").read_text(encoding="utf-8")
    css = "\n".join(p.read_text(encoding="utf-8") for p in sorted((WEB / "css").glob("*.css")))
    js = "\n".join(p.read_text(encoding="utf-8") for p in sorted((WEB / "js").glob("*.js")))
    if "</script" in js.lower() or "</style" in css.lower():
        raise ValueError("UI source must not contain a closing script or style tag")
    return html.replace("<!-- @style -->", f"<style>\n{css}\n</style>").replace(
        "<!-- @script -->", f"<script>\n{js}\n</script>"
    )
