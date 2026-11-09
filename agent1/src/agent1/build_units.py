"""Run step 1 over a folder of PDFs and write text, outlines and units.

    uv run python -m agent1.build_units --pdf-dir <pdfs> --out <dir>
    uv run python -m agent1.build_units --pdf-dir <pdfs> --out <dir> --no-tags   # no model call

Writes, per paper (paper_id = arXiv id without version):
    <out>/text/<paper_id>.jsonl
    <out>/outlines/<OUTLINE_VERSION>/<paper_id>.json
    <out>/units/<OUTLINE_VERSION>/<paper_id>.jsonl

Only papers with an embedded PDF outline are handled for now.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pymupdf

from .outline import OUTLINE_VERSION, from_embedded, from_model, has_embedded_outline, tag_headings
from .text import extract, paper_title
from .units import SPLIT_TOKENS, make_units


def build(pdf: Path, out: Path, tags: bool) -> dict:
    paper_id = pdf.stem.split("v")[0]
    doc = pymupdf.open(pdf)
    text = extract(doc)
    title = paper_title(doc)
    if has_embedded_outline(doc):
        outline = from_embedded(paper_id, doc, text)
        if tags:
            tag_headings(outline, title=title)
    elif tags:
        outline = from_model(paper_id, doc, text, SPLIT_TOKENS)
    else:
        return {"paper_id": paper_id, "status": "no_outline_needs_model"}
    outline.title = title
    units = make_units(outline, text.full)

    text.write(out / "text" / f"{paper_id}.jsonl")
    o = out / "outlines" / OUTLINE_VERSION / f"{paper_id}.json"
    o.parent.mkdir(parents=True, exist_ok=True)
    o.write_text(json.dumps(outline.to_dict(), indent=2, ensure_ascii=False) + "\n")
    u = out / "units" / OUTLINE_VERSION / f"{paper_id}.jsonl"
    u.parent.mkdir(parents=True, exist_ok=True)
    with u.open("w") as f:
        for unit in units:
            f.write(json.dumps(unit, ensure_ascii=False) + "\n")

    return {
        "paper_id": paper_id,
        "status": "ok",
        "headings": len(outline.headings),
        "units": len(units),
        "to_summarize": sum(1 for x in units if not x["skip"]),
        "source": outline.source,
        "model_calls": outline.model_calls,
        "flags": len(outline.flags),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdf-dir", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--no-tags", action="store_true", help="skip the tagging call")
    args = ap.parse_args()

    for pdf in sorted(args.pdf_dir.glob("*.pdf")):
        print(json.dumps(build(pdf, args.out, tags=not args.no_tags)))


if __name__ == "__main__":
    main()
