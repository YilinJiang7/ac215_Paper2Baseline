"""Heading candidates for papers without an embedded outline (design doc, section 3, step 3).

The rules are deliberately loose: a missed heading is expensive, an extra
candidate is cheap because the model filters it out.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

import pymupdf

from .outline import _NUMBER
from .text import PaperText

MAX_CHARS = 100
_LONE_NUMBER = re.compile(r"^(?:\d+|[A-Z]|[IVX]+)(?:\.\d+)*\.?$")
_BOLD_FONT = re.compile(r"bold|black|heavy|semibold|medi|cmbx|\.b$|-b$", re.I)


@dataclass
class Candidate:
    id: int
    page: int
    char_start: int
    text: str
    size_ratio: float
    bold: bool
    number: str | None
    before: str = ""
    after: str = ""

    def render(self) -> str:
        num = self.number or "-"
        return (
            f"[{self.id}] p{self.page} size×{self.size_ratio:.2f} {'bold' if self.bold else 'regular'} num={num} | {self.text!r}\n"
            f"     before: {self.before[-90:]!r}\n"
            f"     after:  {self.after[:90]!r}"
        )


def body_size(doc: pymupdf.Document) -> float:
    """Most common font size (to 0.5pt) in the first 60% of pages, so references
    and appendix tables in a smaller font do not outweigh the body text."""
    sizes: Counter = Counter()
    for page in list(doc)[: max(1, int(len(doc) * 0.6))]:
        for b in page.get_text("dict")["blocks"]:
            for line in b.get("lines", []):
                for s in line["spans"]:
                    sizes[round(s["size"] * 2) / 2] += len(s["text"].strip())
    return sizes.most_common(1)[0][0] if sizes else 10.0


def _is_bold(span: dict) -> bool:
    return bool(span["flags"] & 16) or bool(_BOLD_FONT.search(span["font"]))


def extract_candidates(doc: pymupdf.Document, text: PaperText) -> list[Candidate]:
    body = body_size(doc)
    out: list[Candidate] = []
    for p in text.pages:
        page_text, cursor = p["text"], 0
        lines = []  # (offset in page text, text, size, bold)
        for b in doc[p["page"] - 1].get_text("dict")["blocks"]:
            for line in b.get("lines", []):
                spans = [s for s in line["spans"] if s["text"].strip()]
                if not spans:
                    continue
                t = "".join(s["text"] for s in line["spans"]).strip()
                pos = page_text.find(t, cursor)
                if pos < 0:
                    continue
                cursor = pos + len(t)
                lines.append((pos, t, max(s["size"] for s in spans), _is_bold(spans[0])))

        i = 0
        while i < len(lines):
            pos, t, size, bold = lines[i]
            joined, span_end = t, i
            # a lone number line ("3") is joined with the title on the next line
            if _LONE_NUMBER.match(t) and i + 1 < len(lines):
                joined, span_end = f"{t} {lines[i + 1][1]}", i + 1
                bold = bold or lines[i + 1][3]
                size = max(size, lines[i + 1][2])
            m = _NUMBER.match(joined)
            larger = size >= body + 0.75
            # "A large disadvantage..." is a sentence, not appendix heading "A"; letter
            # and roman numbering only count when the line is also bold or larger
            if m and not m.group(1)[0].isdigit() and not (bold or larger):
                m = None
            # numbered lines that continue as a sentence are body text
            if m and (len(joined) >= 80 or joined.rstrip()[-1] in "-,;"):
                m = None
            letters = re.sub(r"[^A-Za-z]", "", joined)
            looks = bold or larger or m is not None or (len(letters) >= 4 and letters.isupper())
            if looks and letters and len(joined) <= MAX_CHARS and not _LONE_NUMBER.match(joined):
                before = lines[i - 1][1] if i > 0 else ""
                after = lines[span_end + 1][1] if span_end + 1 < len(lines) else ""
                out.append(Candidate(len(out), p["page"], p["char_start"] + pos, joined,
                                     size / body, bold, m.group(1) if m else None, before, after))
            i = span_end + 1
    return out
