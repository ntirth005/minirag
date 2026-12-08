import re

from app.domain.types import Block

_HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_FENCE_OPEN = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*([^\s`]*)")
_TABLE_SEP = re.compile(r"^\s*\|?(\s*:?-+:?\s*\|)+\s*:?-+:?\s*\|?\s*$")


def parse_blocks(text: str) -> list[Block]:
    """Single-pass scanner: classify a normalised document into heading/prose/table/code blocks.

    Headings and pipes inside code fences are never parsed as headings or tables.
    """
    lines: list[tuple[str, int, int]] = []  # (text, start, end)
    off = 0
    for s in text.split("\n"):
        lines.append((s, off, off + len(s)))
        off += len(s) + 1

    blocks: list[Block] = []
    stack: list[tuple[int, str]] = []  # (heading level, title)
    para: list[int] = []

    def section() -> str:
        return " > ".join(title for _, title in stack)

    def flush_para() -> None:
        nonlocal para
        if not para:
            return
        start, end = lines[para[0]][1], lines[para[-1]][2]
        blocks.append(Block("prose", text[start:end], section(), None, start, end))
        para = []

    i = 0
    while i < len(lines):
        line = lines[i][0]

        fence = _FENCE_OPEN.match(line)
        if fence:
            flush_para()
            marker = fence.group(1)
            lang = fence.group(2).lower() if fence.group(2) else "plaintext"
            j = i + 1
            while j < len(lines):
                t = lines[j][0].strip()
                if len(t) >= len(marker) and t[0] == marker[0] and t == t[0] * len(t):
                    break
                j += 1
            last = min(j, len(lines) - 1)  # unclosed fences close at EOF
            start, end = lines[i][1], lines[last][2]
            blocks.append(Block("code", text[start:end], section(), lang, start, end))
            i = last + 1
            continue

        heading = _HEADING.match(line)
        if heading:
            flush_para()
            level = len(heading.group(1))
            while (
                stack and stack[-1][0] >= level
            ):  # a heading closes every open heading at its level or deeper
                stack.pop()
            stack.append((level, heading.group(2).strip()))
            blocks.append(Block("heading", line, section(), None, lines[i][1], lines[i][2]))
            i += 1
            continue

        if "|" in line and i + 1 < len(lines) and _TABLE_SEP.match(lines[i + 1][0]):
            flush_para()
            j = i + 2
            while j < len(lines) and lines[j][0].strip() != "" and "|" in lines[j][0]:
                j += 1
            start, end = lines[i][1], lines[j - 1][2]
            blocks.append(Block("table", text[start:end], section(), None, start, end))
            i = j
            continue

        if line.strip() == "":
            flush_para()
        else:
            para.append(i)
        i += 1

    flush_para()
    return blocks
