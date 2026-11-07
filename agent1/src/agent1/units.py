"""Step 1, last part: cut the paper into summary units (design doc, sections 2 and 3).

A unit is a top-level section unless it is longer than SPLIT_TOKENS, in which
case it is split into its subsections, recursively. Text before the first
subsection stays with the parent. A lowest-level section that is still too
long is split at sentence-ending line breaks. Units always tile the full text.
"""

from __future__ import annotations

import math
import re

from .normalize import normalize
from .outline import Heading, Outline

SPLIT_TOKENS = 6000
CHARS_PER_TOKEN = 4
_ABSTRACT = re.compile(r"^\s*abstract\b", re.I | re.M)


def est_tokens(text: str) -> int:
    return len(text) // CHARS_PER_TOKEN


def heading_ends(headings: list[Heading], n: int) -> None:
    """A heading's span runs until the next heading at the same or a higher level."""
    for i, h in enumerate(headings):
        h.char_end = next((g.char_start for g in headings[i + 1 :] if g.level <= h.level), n)


def children(headings: list[Heading], i: int) -> list[int]:
    h, kids, min_level = headings[i], [], None
    for j in range(i + 1, len(headings)):
        g = headings[j]
        if g.char_start >= h.char_end:
            break
        if min_level is None or g.level <= min_level:
            min_level = g.level
            kids = [k for k in kids if headings[k].level <= g.level]
            kids.append(j)
    return kids


def paragraph_cuts(full: str, start: int, end: int, split_tokens: int) -> list[int]:
    """Cut points inside [start, end), preferring line breaks right after a period."""
    pieces = math.ceil(est_tokens(normalize(full[start:end])) / split_tokens)
    cuts = []
    for k in range(1, pieces):
        target = start + (end - start) * k // pieces
        window = (end - start) // (pieces * 5)
        breaks = [m.end() for m in re.finditer(r"\.\n", full[target - window : target + window])]
        if breaks:
            cut = target - window + min(breaks, key=lambda b: abs(target - window + b - target))
        else:
            nl = full.find("\n", target)
            cut = nl + 1 if 0 <= nl < end else target
        if cuts and cut <= cuts[-1]:
            continue
        cuts.append(cut)
    return cuts


def make_units(outline: Outline, full: str, split_tokens: int = SPLIT_TOKENS) -> list[dict]:
    headings, n = outline.headings, len(full)
    heading_ends(headings, n)
    units: list[dict] = []

    def add(start: int, end: int, path: list[str], level: int, tag: str | None, skip: str | None):
        if end <= start:
            return
        text = normalize(full[start:end])
        if tag == "abstract":
            skip = skip or "verbatim"
        units.append({
            "unit_id": f"{outline.paper_id}:u{len(units)}",
            "paper_id": outline.paper_id,
            "path": path,
            "level": level,
            "tag": tag,
            "char_span": [start, end],
            "words": len(text.split()),
            "tokens": est_tokens(text),
            "skip": skip,
            "text": text,
        })

    def leaf(start: int, end: int, path: list[str], level: int, tag: str | None):
        cuts = paragraph_cuts(full, start, end, split_tokens) if est_tokens(normalize(full[start:end])) > split_tokens else []
        bounds = [start, *cuts, end]
        for k in range(len(bounds) - 1):
            p = path if len(bounds) == 2 else [*path[:-1], f"{path[-1]} (part {k + 1}/{len(bounds) - 1})"]
            add(bounds[k], bounds[k + 1], p, level, tag, None)

    def emit(i: int, parent_path: list[str]):
        h = headings[i]
        path = [*parent_path, h.title]
        if h.skip:
            add(h.char_start, h.char_end, path, h.level, None, h.skip)
            return
        kids = children(headings, i)
        if not kids or est_tokens(normalize(full[h.char_start : h.char_end])) <= split_tokens:
            leaf(h.char_start, h.char_end, path, h.level, h.tag)
            return
        if headings[kids[0]].char_start > h.char_start:
            leaf(h.char_start, headings[kids[0]].char_start, path, h.level, h.tag)
        for k in kids:
            emit(k, path)

    # front matter and abstract, before the first heading
    first = headings[0].char_start if headings else n
    m = _ABSTRACT.search(full, 0, first)
    if m:
        add(0, m.start(), ["Front matter"], 0, None, "front_matter")
        add(m.start(), first, ["Abstract"], 0, "abstract", "verbatim")
    else:
        add(0, first, ["Front matter"], 0, None, "front_matter")

    # top-level sections: each emit covers a heading's whole span, so jump past it
    i = 0
    while i < len(headings):
        emit(i, [])
        end = headings[i].char_end
        i = next((j for j in range(i + 1, len(headings)) if headings[j].char_start >= end), len(headings))

    check_tiling(units, n)
    return units


def check_tiling(units: list[dict], n: int) -> None:
    """Units must cover [0, n) with no gaps or overlaps."""
    pos = 0
    for u in units:
        start, end = u["char_span"]
        if start != pos:
            raise AssertionError(f"{u['unit_id']} starts at {start}, expected {pos}")
        pos = end
    if pos != n:
        raise AssertionError(f"units end at {pos}, text has {n} chars")
