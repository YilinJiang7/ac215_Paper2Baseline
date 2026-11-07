"""PDF text extraction. The full text is the concatenation of page texts, and every
span in the outline and units is a character offset into it.

Reading order is PyMuPDF's native content-stream order (`sort=False`). For
LaTeX papers this follows the columns. `sort=True` orders by position instead,
which merges lines from the left and right columns into one line.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import pymupdf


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
