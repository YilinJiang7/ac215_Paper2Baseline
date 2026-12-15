"""Agent 1 entry point: one PDF in, everything for its Paper Skill out.

    from agent1.run import run_agent1, manifest_fields
    result = run_agent1(pdf_bytes)

Runs step 1 (outline and units), step 2 (one summary per unit, in parallel) and
step 3 (merge and metadata). It writes no files: the caller (paper_processor)
stores the result, with `merge.write_paper()` for references/ and
`metadata.render_skill_md()` for SKILL.md, and adds `manifest_fields(result)` to
manifest.json. `pipeline_version()` can be called before a run, for the cache key.

From the command line, for a quick check on one paper:

    uv run python -m agent1.run <paper.pdf> --out <dir>
"""

from __future__ import annotations

import argparse
import contextvars
import hashlib
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pymupdf
from google.genai import types

from . import llm, merge, metadata
from .metadata import META_MODEL, META_VERSION, describe_paper
from .outline import OUTLINE_MODEL, OUTLINE_VERSION, TAG_MODEL, from_embedded, from_model, has_embedded_outline, tag_headings
from .summarize import summarize_unit
from .text import extract, paper_title
from .unit_prompt import UNIT_VERSION, paper_context
from .units import SPLIT_TOKENS, make_units

SCHEMA_VERSION = "paper-skill-v2"
# Fine-tuned step 2 model (job 6959540267426775040, version 1, checkpoint 2).
# Serving restored on 2026-12-12; see docs/milestone5/. A new tuning run makes a
# new endpoint: set AGENT1_UNIT_MODEL instead of editing this line.
TUNED_ENDPOINT = "projects/959795059814/locations/us/endpoints/8538156390424772608"
UNIT_MODEL = os.getenv("AGENT1_UNIT_MODEL", TUNED_ENDPOINT)
UNIT_THINKING = types.ThinkingLevel.MINIMAL
WORKERS = int(os.getenv("AGENT1_WORKERS", "8"))
ATTEMPTS = 2  # per unit; a unit that still fails is listed in `missing`


def versions(unit_model: str = UNIT_MODEL) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "outline_version": OUTLINE_VERSION,
        "unit_version": UNIT_VERSION,
        "meta_version": META_VERSION,
        "models": {"outline": OUTLINE_MODEL, "tags": TAG_MODEL, "unit": unit_model, "meta": META_MODEL},
    }


def pipeline_version(unit_model: str = UNIT_MODEL) -> str:
    """Short hash of every version and model (design doc section 7). Any change
    to a prompt, rule or model gives a new value, so cached skills are rebuilt."""
    blob = json.dumps(versions(unit_model), sort_keys=True).encode()
    return hashlib.sha256(blob).hexdigest()[:12]


def step1(doc: pymupdf.Document, paper_id: str) -> tuple[str, dict, list[dict]]:
    """Title, outline and units. Uses the PDF's own outline when it has one."""
    text = extract(doc)
    title = paper_title(doc)
    if has_embedded_outline(doc):
        outline = from_embedded(paper_id, doc, text)
        tag_headings(outline, title=title)
    else:
        outline = from_model(paper_id, doc, text, SPLIT_TOKENS)
    outline.title = title
    return title, outline.to_dict(), make_units(outline, text.full)


def step2(units: list[dict], context: dict, model: str, thinking: types.ThinkingLevel,
          workers: int = WORKERS) -> dict[str, dict]:
    """unit_id -> step 2 output, for every unit to summarize. Failed units are left out."""
    todo = [u for u in units if not u["skip"]]

    def one(u: dict) -> tuple[str, dict | None]:
        for attempt in range(ATTEMPTS):
            try:
                return u["unit_id"], summarize_unit(u, context, model=model, thinking=thinking)["output"]
            except Exception as e:  # noqa: BLE001 - one bad unit must not fail the paper
                if attempt == ATTEMPTS - 1:
                    print(f"step 2 failed for {u['unit_id']}: {type(e).__name__}: {e}")
        return u["unit_id"], None

    with ThreadPoolExecutor(workers) as pool:
        # Each task gets a copy of this thread's context, so its log lines keep the paper id.
        futures = [pool.submit(contextvars.copy_context().run, one, u) for u in todo]
        return {uid: out for uid, out in (f.result() for f in futures) if out is not None}


def run_agent1(pdf: bytes | str | Path, paper_id: str = "paper", unit_model: str = UNIT_MODEL,
               unit_thinking: types.ThinkingLevel = UNIT_THINKING) -> dict:
    """Run all three steps on one PDF (bytes or path). `paper_id` prefixes unit ids
    and tags each model call's token and cost log line."""
    t0 = time.time()
    doc = pymupdf.open(stream=pdf, filetype="pdf") if isinstance(pdf, bytes) else pymupdf.open(pdf)
    with llm.paper_scope(paper_id):
        title, outline, units = step1(doc, paper_id)
        results = step2(units, paper_context(units, title), unit_model, unit_thinking)
        merged = merge.merge_paper(units, results)
        meta = describe_paper(units, merged["sections"], title)
    return {
        "title": title,
        "metadata": meta,
        "merged": merged,
        "outline": outline,
        "pipeline_version": pipeline_version(unit_model),
        **versions(unit_model),
        "stats": {
            "pages": len(doc),
            "units": len(units),
            "summarized": len(results),
            "missing": len(merged["missing"]),
            "seconds": round(time.time() - t0, 1),
        },
    }


def manifest_fields(result: dict) -> dict:
    """Agent 1's part of manifest.json. The caller adds paper_id, source file
    fields, URLs and created_at. `available_resources` stays a list of names, as
    the backend expects; which units feed each one goes in `resource_units`."""
    units = result["merged"]["available_resources"]
    return {
        **result["metadata"],
        "available_resources": list(units),
        "resource_units": units,
        "missing_units": result["merged"]["missing"],
        "outline_source": result["outline"]["source"],
        "pipeline_version": result["pipeline_version"],
        **{k: result[k] for k in ("schema_version", "outline_version", "unit_version", "meta_version", "models")},
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Run Agent 1 on one PDF and write its Paper Skill folder.")
    ap.add_argument("pdf", type=Path)
    ap.add_argument("--out", type=Path, required=True, help="skill folder to write")
    ap.add_argument("--unit-model", default=UNIT_MODEL, help="step 2 model or tuned endpoint")
    args = ap.parse_args()

    paper_id = args.pdf.stem
    result = run_agent1(args.pdf, paper_id=paper_id, unit_model=args.unit_model)
    merge.write_paper(args.out, result["merged"])
    names = list(result["merged"]["available_resources"])
    (args.out / "SKILL.md").write_text(metadata.render_skill_md(paper_id, result["metadata"], names))
    manifest = {"paper_id": paper_id, **manifest_fields(result)}
    (args.out / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    (args.out / "outline.json").write_text(json.dumps(result["outline"], indent=2, ensure_ascii=False) + "\n")
    print(json.dumps(result["stats"]))


if __name__ == "__main__":
    main()
