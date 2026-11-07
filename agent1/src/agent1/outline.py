"""Step 1: find section headings and their primary tags (design doc, section 3).

This module currently covers papers with an embedded PDF outline. The
candidate + model path for papers without one comes next.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from difflib import SequenceMatcher
from importlib.resources import files
from typing import Literal

import pymupdf
from pydantic import BaseModel

from . import llm
from .normalize import match_key, normalize
from .text import PaperText

OUTLINE_VERSION = "outline_v1"
TAG_MODEL = "gemini-3.5-flash-lite"

FIELDS = (
    "abstract", "introduction", "problem", "method", "architecture", "data",
    "training", "experiments", "results", "implementation", "limitations",
)
Tag = Literal[
    "abstract", "introduction", "problem", "method", "architecture", "data",
    "training", "experiments", "results", "implementation", "limitations", "other",
]

_NUMBER = re.compile(r"^\s*((?:\d+|[A-Z]|[IVX]+)(?:\.\d+)*)\.?\s+(?=\S)")
_SKIP = {
    "references": re.compile(r"^(references|bibliography|reference)$", re.I),
    "acknowledgements": re.compile(r"^acknowledge?ments?$", re.I),
}
_LOOKAHEAD_LINES = 3
_MAX_EXTRA_CHARS = 6  # text heading may carry symbols the outline drops ("Forward process and L_T")
_FUZZY_RATIO = 0.6


@dataclass
class Heading:
    id: int
    level: int
    title: str
    number: str | None
    page: int
    char_start: int
    char_end: int = -1
    tag: str | None = None
    skip: str | None = None  # "references" | "acknowledgements"
    located: bool = True


@dataclass
class Outline:
    paper_id: str
    source: str
    headings: list[Heading]
    model_calls: int = 0
    flags: list[dict] = field(default_factory=list)
    outline_version: str = OUTLINE_VERSION
    model: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


# ---------------------------------------------------------------- helpers
def split_number(title: str) -> tuple[str | None, str]:
    m = _NUMBER.match(title)
    return (m.group(1), title[m.end():].strip()) if m else (None, title.strip())


def skip_reason(title: str) -> str | None:
    bare = re.sub(r"[^A-Za-z ]", "", split_number(title)[1]).strip()
    return next((name for name, rx in _SKIP.items() if rx.match(bare)), None)


def page_lines(text: PaperText, page: int) -> list[tuple[int, str]]:
    """(absolute char offset, line) for every line on a 1-based page."""
    p = text.pages[page - 1]
    out, offset = [], p["char_start"]
    for line in p["text"].split("\n"):
        out.append((offset, line))
        offset += len(line) + 1
    return out


def title_matches(candidate: str, keys: set[str]) -> bool:
    """Candidate text matches if equal to a key, with or without its own leading
    number, or if it starts with a key and adds only a few characters."""
    for c in {match_key(candidate), match_key(split_number(candidate)[1])}:
        if c in keys or any(len(k) >= 6 and c.startswith(k) and len(c) - len(k) <= _MAX_EXTRA_CHARS for k in keys):
            return True
    return False


def locate(text: PaperText, title: str, page: int, after: int) -> int | None:
    """Offset of the line where `title` starts on `page` (or the next page), after `after`.

    Handles a number on its own line ("3" then "Model"), numbers present in only
    one of outline and text, and titles wrapped over several lines.
    """
    number, bare = split_number(title)
    keys = {match_key(title), match_key(bare)} - {""}
    for pg in (page, page + 1):
        if not 1 <= pg <= len(text.pages):
            continue
        lines = page_lines(text, pg)
        for i, (offset, line) in enumerate(lines):
            if offset < after or not line.strip():
                continue
            window = [l for _, l in lines[i : i + _LOOKAHEAD_LINES + 1]]
            joined = ""
            for j, l in enumerate(window):
                joined += " " + l
                if title_matches(joined, keys):
                    return offset
                # number alone on this line, title on the following lines
                if j == 0 and _NUMBER.match(l.strip() + " x") and len(l.strip()) <= 6:
                    rest = ""
                    for l2 in window[1:]:
                        rest += " " + l2
                        if title_matches(rest, keys):
                            return offset
    return locate_fuzzy(text, number, bare, page, after) if number else None


def locate_fuzzy(text: PaperText, number: str, bare: str, page: int, after: int) -> int | None:
    """Fallback for numbered headings whose text differs from the outline, e.g. lost
    ligatures ("Qery") or reworded titles. The number must match exactly and the
    title must be similar."""
    target = match_key(bare)
    for pg in (page, page + 1, page - 1):
        if not 1 <= pg <= len(text.pages):
            continue
        lines = page_lines(text, pg)
        for i, (offset, line) in enumerate(lines):
            s = line.strip()
            if offset < after or not (s == number or s.startswith(number + " ")):
                continue
            rest = s[len(number):].strip() or (lines[i + 1][1] if i + 1 < len(lines) else "")
            if SequenceMatcher(None, match_key(rest), target).ratio() >= _FUZZY_RATIO:
                return offset
    return None


def find_standalone(text: PaperText, reason: str, after: int) -> int | None:
    """First standalone line such as 'References' after `after`."""
    rx, offset = _SKIP[reason], 0
    for line in text.full.split("\n"):
        bare = re.sub(r"[^A-Za-z ]", "", split_number(normalize(line))[1]).strip()
        if offset >= after and bare and rx.match(bare):
            return offset
        offset += len(line) + 1
    return None


# ---------------------------------------------------------------- embedded outline
def has_embedded_outline(doc: pymupdf.Document) -> bool:
    return len(doc.get_toc()) > 1


def from_embedded(paper_id: str, doc: pymupdf.Document, text: PaperText) -> Outline:
    flags: list[dict] = []
    headings: list[Heading] = []
    after = 0
    for level, title, page in doc.get_toc():
        title = normalize(title)
        if page < 1:
            flags.append({"issue": "toc_entry_without_page", "title": title})
            continue
        start = locate(text, title, page, after)
        located = start is not None
        if not located:
            # fall back to the top of the outline's page, keeping document order
            start = max(text.pages[page - 1]["char_start"], after)
            flags.append({"issue": "heading_not_located", "title": title, "page": page})
        number, _ = split_number(title)
        headings.append(Heading(len(headings), level, title, number, page, start,
                                skip=skip_reason(title), located=located))
        after = start + 1

    # References and acknowledgements are often missing from the outline; find them in the text.
    for reason in ("acknowledgements", "references"):
        if any(h.skip == reason for h in headings):
            continue
        body_start = headings[0].char_start if headings else 0
        start = find_standalone(text, reason, body_start)
        if start is not None and all(abs(start - h.char_start) > 3 for h in headings):
            title = "References" if reason == "references" else "Acknowledgements"
            headings.append(Heading(-1, 1, title, None, text.page_of(start), start, skip=reason))
            flags.append({"issue": f"{reason}_added_from_text", "char_start": start})

    headings.sort(key=lambda h: h.char_start)
    for i, h in enumerate(headings):
        h.id = i
    return Outline(paper_id, "embedded_toc", headings, flags=flags)


# ---------------------------------------------------------------- tagging
class HeadingTag(BaseModel):
    id: int
    tag: Tag


class TagResponse(BaseModel):
    tags: list[HeadingTag]


def tag_headings(outline: Outline, title: str = "") -> None:
    """One small call: heading titles and levels only, no paper text."""
    todo = [h for h in outline.headings if not h.skip]
    if not todo:
        return
    listing = "\n".join(f"[{h.id}] {'  ' * (h.level - 1)}{h.title}" for h in todo)
    user = f"Paper: {title}\n\nHeadings:\n{listing}" if title else f"Headings:\n{listing}"
    system = files("agent1.prompts").joinpath("outline_tags_v1.txt").read_text()
    resp = llm.structured(TAG_MODEL, system, user, TagResponse)
    tags = {t.id: t.tag for t in resp.tags}
    for h in todo:
        h.tag = tags.get(h.id)
        if h.tag is None:
            h.tag = "other"
            outline.flags.append({"issue": "tag_missing", "id": h.id})
    outline.model_calls += 1
    outline.model = TAG_MODEL
