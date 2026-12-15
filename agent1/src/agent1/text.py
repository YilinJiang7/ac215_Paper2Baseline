"""PDF text extraction. The full text is the concatenation of page texts, and every
span in the outline and units is a character offset into it.

Reading order is PyMuPDF's native content-stream order (`sort=False`). For
LaTeX papers this follows the columns. `sort=True` orders by position instead,
which merges lines from the left and right columns into one line.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

import pymupdf

from .normalize import normalize


@dataclass
class PaperText:
    pages: list[dict]  # {"page": 1-based, "char_start": int, "text": str}

    @property
    def full(self) -> str:
        return "".join(p["text"] for p in self.pages)

    def page_of(self, offset: int) -> int:
        for p in reversed(self.pages):
            if offset >= p["char_start"]:
                return p["page"]
        return 1

    def write(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w") as f:
            for p in self.pages:
                f.write(json.dumps(p, ensure_ascii=False) + "\n")


_ARXIV_STAMP = re.compile(r"arXiv:\d{4}\.\d{4,5}", re.I)
_TITLE_TOP_SHARE = 0.4  # title must sit in the top 40% of page 1
_TITLE_SIZE_TOLERANCE = 0.5  # pt; lines of a multi-line title share one size


def paper_title(doc: pymupdf.Document) -> str:
    """PDF metadata title if it looks real, otherwise the largest-font lines near
    the top of page 1 (skipping the arXiv side stamp), joined in reading order."""
    meta = normalize((doc.metadata or {}).get("title", ""))
    if len(meta.split()) >= 3:
        return meta
    page = doc[0]
    lines = []  # (size, text)
    for b in page.get_text("dict")["blocks"]:
        for line in b.get("lines", []):
            t = "".join(s["text"] for s in line["spans"]).strip()
            if (
                line["bbox"][1] > page.rect.height * _TITLE_TOP_SHARE
                or len(re.sub(r"[^A-Za-z]", "", t)) < 3
                or _ARXIV_STAMP.search(t)
            ):
                continue
            lines.append((max(s["size"] for s in line["spans"] if s["text"].strip()), t))
    if not lines:
        return ""
    top = max(size for size, _ in lines)
    return normalize(" ".join(t for size, t in lines if size >= top - _TITLE_SIZE_TOLERANCE))


def extract(pdf: Path | pymupdf.Document) -> PaperText:
    doc = pdf if isinstance(pdf, pymupdf.Document) else pymupdf.open(pdf)
    pages, offset = [], 0
    for page in doc:
        text = page.get_text("text", sort=False)
        if not text.endswith("\n"):
            text += "\n"
        pages.append({"page": page.number + 1, "char_start": offset, "text": text})
        offset += len(text)
    return PaperText(pages)
