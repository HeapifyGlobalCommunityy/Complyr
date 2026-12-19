from __future__ import annotations

import re


def exact_span(source: str, content: str, start: int, end: int) -> tuple[int, int] | None:
    """Return verified half-open offsets, or None if the source match is ambiguous."""
    if 0 <= start < end <= len(source) and source[start:end] == content:
        return start, end
    matches = []
    cursor = 0
    while True:
        found = source.find(content, cursor)
        if found < 0:
            break
        matches.append((found, found + len(content)))
        cursor = found + 1
    return matches[0] if len(matches) == 1 else None


def obligation_spans(source: str, clause: str, clause_span: tuple[int, int]):
    """Return exact obligation sentence candidates; downstream requires human review."""
    offset, _ = clause_span
    for match in re.finditer(r"[^.!?]+[.!?]?", clause):
        sentence = match.group(0).strip()
        if not sentence or not re.search(
            r"\b(shall|must|required to|is required to|must not|shall not)\b", sentence, re.I
        ):
            continue
        local_start = match.start() + len(match.group(0)) - len(match.group(0).lstrip())
        start, end = offset + local_start, offset + local_start + len(sentence)
        if source[start:end] == sentence:
            yield start, end, sentence
