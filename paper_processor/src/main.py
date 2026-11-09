"""Paper Processor: one PDF in, one Paper Skill folder out (Agent 1, Milestone 3).

POST /process runs the redesigned Agent 1 (`agent1.run.run_agent1`): step 1
outline and units, step 2 one summary per unit with the fine-tuned model,
step 3 merge and metadata. This service only validates the upload, decides
whether a cached skill can be reused, and writes the folder:

    /data/skills/<paper_id>/
    ├── SKILL.md            discovery card (metadata.render_skill_md)
    ├── manifest.json       written last: its presence marks a complete skill
    ├── outline.json        step 1 headings and tags
    ├── sections.jsonl      one step 2 result per unit (merge.write_paper)
    └── references/<name>.json + .md

paper_id is the first 12 hex characters of the PDF's SHA-256. A cached skill is
reused only if its manifest has the current `pipeline_version`, a hash of every
prompt version and model (including the tuned endpoint). Changing any of them
rebuilds the skill instead of serving a stale one.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pymupdf
from fastapi import FastAPI, File, HTTPException, UploadFile

from agent1 import merge, metadata
from agent1.run import manifest_fields, pipeline_version, run_agent1

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [paper-processor] %(message)s",
)
logger = logging.getLogger(__name__)

app = FastAPI(title="Paper Processor", version="0.2.0")

DATA_ROOT = Path(os.getenv("DATA_ROOT", "/data"))
UPLOAD_DIR = DATA_ROOT / "uploads"
SKILLS_DIR = DATA_ROOT / "skills"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
SKILLS_DIR.mkdir(parents=True, exist_ok=True)

MIN_TEXT_CHARS = 200  # less than this means a scanned PDF, which needs OCR
PARSER = f"PyMuPDF {pymupdf.VersionBind}"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def extract_pdf_text(pdf_bytes: bytes) -> tuple[str, int]:
    """Plain text of all pages (for the scanned-PDF check and URL extraction) and the page count."""
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    return "\n".join(page.get_text("text") for page in doc), len(doc)


def extract_urls(text: str) -> list[str]:
    """URLs in the paper. Agent 3 uses the GitHub ones as repository candidates."""
    cleaned: list[str] = []
    for url in re.findall(r'https?://[^\s<>()\[\]{}"\']+', text):
        url = url.rstrip(".,;:")
        if re.fullmatch(r"https?://(www\.)?github\.com/?", url, flags=re.I):
            continue  # a bare github.com link is not a repository (Milestone 2 bug)
        if url not in cleaned:
            cleaned.append(url)
    return cleaned[:100]


def cached_manifest(skill_dir: Path, version: str) -> dict[str, Any] | None:
    """The stored manifest if it is complete and was built by the current pipeline_version."""
    path = skill_dir / "manifest.json"
    if not path.exists():
        return None
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    return manifest if manifest.get("pipeline_version") == version else None


def write_skill(
    skill_dir: Path,
    paper_id: str,
    filename: str,
    pdf_hash: str,
    page_count: int,
    extracted_urls: list[str],
    result: dict[str, Any],
) -> dict[str, Any]:
    skill_dir.mkdir(parents=True, exist_ok=True)
    # Remove the old completion marker first: if writing stops halfway, the
    # folder must not look like a finished skill of either version.
    (skill_dir / "manifest.json").unlink(missing_ok=True)

    merge.write_paper(skill_dir, result["merged"])  # references/ and sections.jsonl
    names = list(result["merged"]["available_resources"])
    (skill_dir / "SKILL.md").write_text(
        metadata.render_skill_md(paper_id, result["metadata"], names), encoding="utf-8"
    )
    (skill_dir / "outline.json").write_text(
        json.dumps(result["outline"], indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    manifest = {
        "paper_id": paper_id,
        **manifest_fields(result),
        "source_filename": filename,
        "source_sha256": pdf_hash,
        "page_count": page_count,
        "extracted_urls": extracted_urls,
        "github_urls": [u for u in extracted_urls if "github.com" in u.lower()],
        "parser": PARSER,
        "agent1_stats": result["stats"],
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    manifest["title"] = manifest.get("title") or filename
    (skill_dir / "manifest.json").write_text(  # last: marks the skill as complete
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return manifest


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "pipeline_version": pipeline_version()}


@app.post("/process")
def process_paper(file: UploadFile = File(...)) -> dict[str, Any]:
    # A plain `def`: Agent 1 takes a minute or more, and FastAPI runs sync
    # endpoints in a worker thread, so /health stays responsive meanwhile.
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are supported.")

    pdf_bytes = file.file.read()
    if not pdf_bytes:
        raise HTTPException(status_code=400, detail="Uploaded PDF is empty.")

    pdf_hash = sha256_bytes(pdf_bytes)
    paper_id = pdf_hash[:12]
    skill_dir = SKILLS_DIR / paper_id
    version = pipeline_version()

    cached = cached_manifest(skill_dir, version)
    if cached:
        logger.info("Reusing Paper Skill %s (pipeline_version %s)", paper_id, version)
        return cached

    try:
        text, page_count = extract_pdf_text(pdf_bytes)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Could not parse PDF: {exc}") from exc
    if len(text.strip()) < MIN_TEXT_CHARS:
        raise HTTPException(
            status_code=400,
            detail="PDF contains too little extractable text. Scanned PDFs need OCR, which is not supported yet.",
        )
    (UPLOAD_DIR / f"{paper_id}.pdf").write_bytes(pdf_bytes)  # only PDFs that passed the checks

    logger.info("Running Agent 1 on %s (%s, pipeline_version %s)", file.filename, paper_id, version)
    try:
        result = run_agent1(pdf_bytes, paper_id=paper_id)
    except Exception as exc:
        logger.exception("Agent 1 failed on %s", paper_id)
        raise HTTPException(status_code=502, detail=f"Agent 1 failed: {type(exc).__name__}: {exc}") from exc
    if not result["merged"]["resources"]:
        raise HTTPException(status_code=502, detail="Agent 1 produced no resources for this paper.")

    manifest = write_skill(
        skill_dir=skill_dir,
        paper_id=paper_id,
        filename=file.filename,
        pdf_hash=pdf_hash,
        page_count=page_count,
        extracted_urls=extract_urls(text),
        result=result,
    )
    logger.info(
        "Created Paper Skill %s: resources=%s stats=%s",
        paper_id, manifest["available_resources"], result["stats"],
    )
    return manifest
