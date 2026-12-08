import re

_FENCE_LINE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")


def normalize_text(text: str) -> str:
    """Strip NUL/BOM, normalise line endings, trim trailing spaces outside fenced code."""
    text = text.replace("\x00", "").removeprefix("﻿")
    text = re.sub(r"\r\n?", "\n", text)
    fence: tuple[str, int] | None = None
    out: list[str] = []
    for line in text.split("\n"):
        m = _FENCE_LINE.match(line)
        if fence:
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= fence[1] and line.strip() == m.group(1):
                fence = None
            out.append(line)
            continue
        if m:
            fence = (m.group(1)[0], len(m.group(1)))
        out.append(line.rstrip(" \t"))
    return "\n".join(out)
