from app.domain.chunking.tokenizer import estimate_tokens
from app.domain.types import DEFAULT_LIMITS, OVERLAP_RATIO, ChunkLimits, Piece


def split_table(text: str, limits: ChunkLimits = DEFAULT_LIMITS) -> list[Piece]:
    """Keep tables up to the hard cap whole; otherwise split on row boundaries.

    Every continuation chunk re-injects the header and separator rows so it is a valid table.
    """
    if estimate_tokens(text) <= limits.hard_cap:
        return [Piece(text, 0, 0, len(text))]

    lines = text.split("\n")
    offsets: list[int] = []
    off = 0
    for line in lines:
        offsets.append(off)
        off += len(line) + 1

    preamble = f"{lines[0]}\n{lines[1]}"
    budget = max(100, limits.target - estimate_tokens(preamble))
    overlap_target = int(budget * OVERLAP_RATIO)
    rows = [(t, estimate_tokens(t), offsets[i + 2]) for i, t in enumerate(lines[2:])]

    pieces: list[Piece] = []
    carry: list[tuple[str, int, int]] = []
    idx = 0
    while idx < len(rows):
        # Drop carried rows that would leave no room for at least one new row.
        while carry and sum(r[1] for r in carry) + rows[idx][1] > budget:
            carry.pop(0)

        packed = list(carry)
        tokens = sum(r[1] for r in packed)
        first_new = len(packed)
        while idx < len(rows) and (len(packed) == first_new or tokens + rows[idx][1] <= budget):
            packed.append(rows[idx])
            tokens += rows[idx][1]
            idx += 1

        body = "\n".join(r[0] for r in packed)
        overlap_text = "\n".join(r[0] for r in carry)
        last = packed[-1]
        pieces.append(
            Piece(
                f"{preamble}\n{body}",
                estimate_tokens(overlap_text) if carry else 0,
                packed[0][2],
                last[2] + len(last[0]),
            )
        )
        if idx >= len(rows):
            break

        max_carry = max(1, int(len(packed) * 0.3))
        carry = []
        total = 0
        for row in reversed(packed):
            if len(carry) >= max_carry:
                break
            carry.insert(0, row)
            total += row[1]
            if total >= overlap_target:
                break
    return pieces
