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

OUTLINE_VERSION = "outline_v2"  # v2: abstract stops at page-1 figures, captions and contents
TAG_MODEL = "gemini-3.5-flash-lite"

FIELDS = (
    "abstract", "introduction", "problem", "related_work", "method", "architecture", "data",
    "training", "experiments", "results", "implementation", "limitations", "conclusion",
)
Tag = Literal[
    "abstract", "introduction", "problem", "related_work", "method", "architecture", "data",
    "training", "experiments", "results", "implementation", "limitations", "conclusion", "other",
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
    title: str = ""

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

    add_skipped_from_text(text, headings, flags)
    return Outline(paper_id, "embedded_toc", headings, flags=flags)


def add_skipped_from_text(text: PaperText, headings: list[Heading], flags: list[dict]) -> None:
    """References and acknowledgements are often missing from the outline; find
    them in the text. Then sort headings and renumber their ids."""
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


# ---------------------------------------------------------------- model path (no embedded outline)
OUTLINE_MODEL = "gemini-3.5-flash-lite"
MAX_LEVEL = 6
LONG_SPAN_SHARE = 0.25
MAX_REPAIR_TASKS = 6
# TODO: page-window size for long-span repair is still to be decided (design doc, section 10).
REPAIR_MAX_LINES = 400
REPAIR_LINE_CHARS = 100
REPAIR_ID_START = 1000
MAX_LINE_FOR_HEADING = 100
DUPLICATE_WINDOW = 100  # chars


class ModelHeading(BaseModel):
    id: int
    level: int
    number: str | None = None
    title: str
    tag: Tag


class Missing(BaseModel):
    after_id: int
    before_id: int
    expected_number: str | None = None
    reason: str = ""


class OutlineResponse(BaseModel):
    headings: list[ModelHeading]
    suspected_missing: list[Missing] = []


class FoundHeading(BaseModel):
    id: int | None = None
    line: int | None = None
    level: int
    number: str | None = None
    title: str
    tag: Tag


class Resolution(BaseModel):
    task_id: str
    found: list[FoundHeading] = []


class RepairResponse(BaseModel):
    resolutions: list[Resolution]


def _prompt(name: str) -> str:
    return files("agent1.prompts").joinpath(name).read_text()


def _heading(id: int, level: int, number: str | None, title: str, tag: str, start: int, text: PaperText) -> Heading:
    full_title = f"{number} {title}" if number and not title.startswith(number) else title
    skip = skip_reason(full_title)
    return Heading(id, max(1, min(MAX_LEVEL, level)), full_title, number, text.page_of(start), start,
                   tag=None if skip else tag, skip=skip)


def _int_number(number: str | None) -> list[int] | None:
    if not number or not re.fullmatch(r"\d+(\.\d+)*", number):
        return None
    return [int(x) for x in number.split(".")]


def find_repair_tasks(headings: list[Heading], n: int, split_tokens: int, flags: list[dict]) -> list[dict]:
    """Numbering gaps and suspiciously long spans (design doc, section 3, step 5)."""
    from .units import est_tokens, heading_ends

    tasks: list[dict] = []
    # fix level jumps (1 -> 3) deterministically
    prev = 0
    for h in headings:
        if h.level > prev + 1:
            flags.append({"issue": "level_jump_fixed", "id": h.id, "from": h.level, "to": prev + 1})
            h.level = prev + 1
        prev = h.level

    # numbering gaps between consecutive numbered headings at the same depth
    # compare each numbered heading with the previous one at the same depth, under the same parent
    last_at_depth: dict[int, tuple[Heading, list[int]]] = {}
    for b in headings:
        nb = _int_number(b.number)
        if not nb:
            continue
        prev_entry = last_at_depth.get(len(nb))
        if prev_entry:
            a, na = prev_entry
            if na[:-1] == nb[:-1] and 1 < nb[-1] - na[-1] <= 3:
                expected = ".".join(map(str, [*na[:-1], na[-1] + 1]))
                tasks.append({"task_id": f"t{len(tasks)}", "type": "numbering_gap",
                              "after": a, "before": b, "expected_number": expected})
        last_at_depth[len(nb)] = (b, nb)
        for d in [d for d in last_at_depth if d > len(nb)]:
            del last_at_depth[d]

    # long spans
    heading_ends(headings, n)
    body = [h for h in headings if not h.skip]
    for i, h in enumerate(headings):
        if h.skip:
            continue
        has_child = i + 1 < len(headings) and headings[i + 1].level > h.level and headings[i + 1].char_start < h.char_end
        tokens = (h.char_end - h.char_start) // 4
        # only leaves: a long section with subsections is normal (Experiments usually is)
        if not has_child and (tokens > split_tokens or (len(body) > 3 and h.char_end - h.char_start > LONG_SPAN_SHARE * n)):
            nxt = headings[i + 1] if i + 1 < len(headings) else None
            tasks.append({"task_id": f"t{len(tasks)}", "type": "long_span", "after": h, "before": nxt})
    return tasks[:MAX_REPAIR_TASKS]


def _lines_between(text: PaperText, start: int, end: int) -> list[tuple[int, str]]:
    out, offset = [], 0
    for line in text.full.split("\n"):
        if start < offset < end:
            out.append((offset, line))
        offset += len(line) + 1
    return out


def repair(outline: Outline, text: PaperText, tasks: list[dict]) -> None:
    """Round 2: code searches, the model decides, code inserts by id or line number."""
    from .candidates import Candidate

    full, blocks, lookup = text.full, [], {}
    next_id = REPAIR_ID_START
    for t in tasks:
        start = t["after"].char_start + 1
        end = t["before"].char_start if t["before"] else len(full)
        lines = _lines_between(text, start, end)
        if t["type"] == "numbering_gap":
            rx = re.compile(rf"^\s*{re.escape(t['expected_number'])}\.?(\s|$)")
            found = []
            for k, (off, line) in enumerate(lines):
                if rx.match(line) and len(line.strip()) <= MAX_LINE_FOR_HEADING:
                    title = line.strip()
                    if re.fullmatch(r"[\d.]+", title) and k + 1 < len(lines):
                        title = f"{title} {lines[k + 1][1].strip()}"
                    c = Candidate(next_id, text.page_of(off), off, title, 1.0, False, t["expected_number"],
                                  lines[k - 1][1] if k else "", lines[k + 1][1] if k + 1 < len(lines) else "")
                    lookup[("id", next_id)] = off
                    found.append(c.render())
                    next_id += 1
            if not found:
                outline.flags.append({"issue": "numbering_gap_no_candidates", "task": t["task_id"],
                                      "expected_number": t["expected_number"]})
                continue
            blocks.append(f"Task {t['task_id']} numbering_gap: expected {t['expected_number']} "
                          f"between {t['after'].title!r} and {t['before'].title!r}\n" + "\n".join(found))
        else:
            numbered = []
            for off, line in lines[:REPAIR_MAX_LINES]:
                line_no = full.count("\n", 0, off)
                lookup[("line", line_no)] = off
                if line.strip():
                    numbered.append(f"L{line_no}: {line.strip()[:REPAIR_LINE_CHARS]}")
            if len(lines) > REPAIR_MAX_LINES:
                outline.flags.append({"issue": "long_span_truncated", "task": t["task_id"], "lines": len(lines)})
            nxt = t["before"].title if t["before"] else "end of paper"
            blocks.append(f"Task {t['task_id']} long_span: from {t['after'].title!r} to {nxt!r}\n" + "\n".join(numbered))

    if not blocks:
        return
    accepted = "\n".join(f"{'  ' * (h.level - 1)}{h.title}" for h in outline.headings)
    user = f"Accepted outline:\n{accepted}\n\n" + "\n\n".join(blocks)
    resp = llm.structured(OUTLINE_MODEL, _prompt("outline_repair_v1.txt"), user, RepairResponse)
    outline.model_calls += 1
    for r in resp.resolutions:
        for f in r.found:
            key = ("id", f.id) if f.id is not None else ("line", f.line)
            off = lookup.get(key)
            if off is None:
                outline.flags.append({"issue": "repair_unknown_ref", "task": r.task_id, "ref": list(key)})
                continue
            new = _heading(-1, f.level, f.number, f.title, f.tag, off, text)
            # the same heading already accepted without its number ("5" on the line
            # before "Conclusion"): update it instead of adding a duplicate
            near = next((h for h in outline.headings if 0 <= h.char_start - off <= DUPLICATE_WINDOW), None)
            if near:
                near.char_start, near.number, near.title = off, new.number, new.title
            else:
                outline.headings.append(new)
            outline.source = "model+repair"



def from_model(paper_id: str, doc: pymupdf.Document, text: PaperText, split_tokens: int) -> Outline:
    from .candidates import extract_candidates

    cands = extract_candidates(doc, text)
    by_id = {c.id: c for c in cands}
    user = (f"Pages: {len(text.pages)}\nCandidates:\n" + "\n".join(c.render() for c in cands))
    resp = llm.structured(OUTLINE_MODEL, _prompt("outline_v1.txt"), user, OutlineResponse)
    outline = Outline(paper_id, "model", [], model_calls=1, model=OUTLINE_MODEL)

    seen = set()
    for h in resp.headings:
        c = by_id.get(h.id)
        if c is None or h.id in seen:
            outline.flags.append({"issue": "unknown_or_duplicate_id", "id": h.id})
            continue
        seen.add(h.id)
        outline.headings.append(_heading(h.id, h.level, h.number, h.title, h.tag, c.char_start, text))
    outline.headings.sort(key=lambda h: h.char_start)

    tasks = find_repair_tasks(outline.headings, len(text.full), split_tokens, outline.flags)
    ids = {h.id: h for h in outline.headings}
    for m in resp.suspected_missing:
        a, b = ids.get(m.after_id), ids.get(m.before_id)
        if a and b and m.expected_number and not any(t["type"] == "numbering_gap" and t["after"] is a for t in tasks):
            tasks.append({"task_id": f"t{len(tasks)}", "type": "numbering_gap", "after": a, "before": b,
                          "expected_number": m.expected_number})
    if tasks:
        repair(outline, text, tasks[:MAX_REPAIR_TASKS])
        outline.headings.sort(key=lambda h: h.char_start)
        for t in find_repair_tasks(outline.headings, len(text.full), split_tokens, []):
            outline.flags.append({"issue": f"{t['type']}_unresolved", "after": t["after"].title})

    add_skipped_from_text(text, outline.headings, outline.flags)
    return outline
