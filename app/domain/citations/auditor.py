import re
from dataclasses import dataclass, field

from app.domain.citations.prompt_builder import INSUFFICIENT_EVIDENCE


@dataclass(frozen=True)
class AuditResult:
    answer: str
    grounded: bool
    no_answer_reason: str | None
    cited_indices: list[int] = field(default_factory=list)
    citations_repaired: int = 0


def audit_answer(output: str, passed_sources: int) -> AuditResult:
    """Deterministic post-generation audit.

    Honours the INSUFFICIENT_EVIDENCE sentinel, normalises ``[1, 2]`` to ``[1][2]`` and strips
    markers that point at sources that do not exist.
    """
    trimmed = output.strip()
    if INSUFFICIENT_EVIDENCE in trimmed:
        return AuditResult("", False, "llm_insufficient_evidence")

    grouped = re.sub(
        r"\[(\d+(?:\s*,\s*\d+)+)\]",
        lambda m: "".join(f"[{n.strip()}]" for n in m.group(1).split(",")),
        trimmed,
    )

    cited: set[int] = set()
    repaired = 0

    def check(m: re.Match[str]) -> str:
        nonlocal repaired
        k = int(m.group(1))
        if 1 <= k <= passed_sources:
            cited.add(k)
            return f"[{k}]"
        repaired += 1
        return ""

    cleaned = re.sub(r"\[(\d+)\]", check, grouped)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r" +([.,;:!?])", r"\1", cleaned)
    return AuditResult(cleaned, True, None, sorted(cited), repaired)
