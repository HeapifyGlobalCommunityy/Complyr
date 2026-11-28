"""Conservative source alignment utilities; no model or database dependencies."""
import re
from difflib import SequenceMatcher


def ignored_line(line: str) -> bool:
    return bool(re.search(r"\.{3,}\s*\d+$", line.strip()) or
                re.fullmatch(r"\d{1,3}|table of contents|index", line.strip(), re.I))


def source_projection(text: str):
    """Drop only known formatting lines and retain each character's source index."""
    characters, positions = [], []
    offset = 0
    for line in text.splitlines(keepends=True):
        if not ignored_line(line):
            characters.extend(line)
            positions.extend(range(offset, offset + len(line)))
        offset += len(line)
    return "".join(characters), positions


def comparison_text(text: str) -> str:
    # Remove numbering, not values inside obligations. Preserve negation and units.
    text = re.sub(r"(?m)^\s*(?:\d+(?:\.\d+)*\.?|\([a-z0-9ivx]+\)|[A-Z]\.)\s+", "", text)
    return " ".join(text.lower().split())


def align_clauses(base: dict, new: dict):
    """One-to-one matching; ambiguity stays unmatched rather than guessed."""
    matches, used = {}, set()
    base_tokens = {key: comparison_text(value).split() for key, value in base.items()}
    new_tokens = {key: comparison_text(value).split() for key, value in new.items()}
    for ref, content in new.items():
        candidates = [key for key, old in base.items()
                      if key not in used and comparison_text(old) == comparison_text(content)]
        if len(candidates) == 1:
            matches[ref] = (candidates[0], "equivalent")
            used.add(candidates[0])
    for ref in new:
        if ref not in matches and ref in base and ref not in used:
            matches[ref] = (ref, "heading")
            used.add(ref)
    proposals = []
    for ref, content in new.items():
        if ref in matches:
            continue
        scores = sorted(((SequenceMatcher(None, new_tokens[ref], base_tokens[key],
                                          autojunk=False).ratio(), key)
                         for key, old in base.items() if key not in used), reverse=True)
        if scores and scores[0][0] >= .72 and (len(scores) == 1 or scores[0][0] - scores[1][0] >= .1):
            proposals.append((scores[0][0], ref, scores[0][1]))
    for _, ref, key in sorted(proposals, reverse=True):
        if key not in used:
            matches[ref] = (key, "approximate")
            used.add(key)
    return matches


def equivalent_obligation(old: str, new: str) -> bool:
    def normalize(text):
        return re.sub(r"\bmust\b", "shall", comparison_text(text))
    return normalize(old) == normalize(new)
