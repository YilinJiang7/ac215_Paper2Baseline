from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import fitz
from fastapi import FastAPI, File, HTTPException, UploadFile
from openai import OpenAI

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [paper-processor] %(message)s",
)
logger = logging.getLogger(__name__)

app = FastAPI(title="Paper Processor", version="0.1.0")

DATA_ROOT = Path("/data")
UPLOAD_DIR = DATA_ROOT / "uploads"
SKILLS_DIR = DATA_ROOT / "skills"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
SKILLS_DIR.mkdir(parents=True, exist_ok=True)

OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
SCHEMA_VERSION = "paper-skill-v1"

STANDARD_SECTIONS = [
    "abstract",
    "introduction",
    "problem",
    "method",
    "architecture",
    "data",
    "training",
    "experiments",
    "results",
    "implementation",
    "limitations",
]


def get_client() -> OpenAI:
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise HTTPException(status_code=500, detail="OPENAI_API_KEY is not configured.")
    return OpenAI(api_key=api_key)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def extract_pdf_text(pdf_bytes: bytes) -> tuple[str, int]:
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    pages = []
    for page_num, page in enumerate(doc, start=1):
        text = page.get_text("text")
        pages.append(f"\n\n=== PAGE {page_num} ===\n{text}")
    return "".join(pages), len(doc)


def extract_urls(text: str) -> list[str]:
    # Conservative URL extraction is sufficient for the prototype.
    urls = re.findall(r'https?://[^\s<>()\[\]{}"\']+', text)
    cleaned = []
    for url in urls:
        url = url.rstrip(".,;:")
        if url not in cleaned:
            cleaned.append(url)
    return cleaned[:100]


def json_completion(system_prompt: str, user_prompt: str) -> dict[str, Any]:
    client = get_client()
    response = client.chat.completions.create(
        model=OPENAI_MODEL,
        temperature=0.1,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    )
    content = response.choices[0].message.content or "{}"
    return json.loads(content)


def build_paper_skill(text: str, filename: str) -> dict[str, Any]:
    # Keep a conservative cap for a milestone prototype.
    # The prompt explicitly asks the model to summarize rather than reproduce the paper.
    text_for_model = text[:120_000]

    system_prompt = f"""
You convert research papers into reusable "Paper Skills" for downstream agents.

The project uses this fixed semantic schema:
{", ".join(STANDARD_SECTIONS)}

Important:
- A paper does not need to explicitly contain every schema section.
- Map information by meaning, not only by original heading names.
- Summaries must be faithful to the supplied paper.
- If the paper does not support a field, return an empty string.
- Do not invent implementation details.
- Keep detailed_section_summaries useful enough for a later agent to reason from,
  but do not copy long passages verbatim.
- "description" should be a compact discovery hint: what this paper is about and
  when another agent would want to load it.
- "capabilities" should be short method/task/domain tags useful for discovery.

Return one JSON object with exactly these top-level keys:
title, authors, description, overall_summary, capabilities,
detailed_section_summaries, method_names, keywords

"detailed_section_summaries" must be an object with exactly these keys:
{", ".join(STANDARD_SECTIONS)}
"""

    user_prompt = f"""
Source filename: {filename}

PAPER TEXT:
{text_for_model}
"""

    data = json_completion(system_prompt, user_prompt)

    summaries = data.get("detailed_section_summaries") or {}
    data["detailed_section_summaries"] = {
        section: str(summaries.get(section, "") or "").strip()
        for section in STANDARD_SECTIONS
    }
    data["capabilities"] = [
        str(x).strip() for x in (data.get("capabilities") or []) if str(x).strip()
    ][:20]
    data["method_names"] = [
        str(x).strip() for x in (data.get("method_names") or []) if str(x).strip()
    ][:20]
    data["keywords"] = [
        str(x).strip() for x in (data.get("keywords") or []) if str(x).strip()
    ][:30]
    return data


def write_skill(
    paper_id: str,
    filename: str,
    pdf_hash: str,
    page_count: int,
    extracted_urls: list[str],
    skill_data: dict[str, Any],
) -> dict[str, Any]:
    skill_dir = SKILLS_DIR / paper_id
    refs_dir = skill_dir / "references"
    refs_dir.mkdir(parents=True, exist_ok=True)

    available_resources = []
    for section, summary in skill_data["detailed_section_summaries"].items():
        if summary:
            (refs_dir / f"{section}.md").write_text(
                f"# {section.replace('_', ' ').title()}\n\n{summary}\n",
                encoding="utf-8",
            )
            available_resources.append(section)

    skill_md = f"""---
name: paper-{paper_id}
description: {skill_data.get("description", "").strip()}
---

# {skill_data.get("title", filename)}

## Overall summary

{skill_data.get("overall_summary", "").strip()}

## Capabilities

{chr(10).join(f"- {item}" for item in skill_data.get("capabilities", []))}

## Available resources

{chr(10).join(f"- references/{name}.md" for name in available_resources)}

## Usage guidance

1. Start with this short skill description and overall summary.
2. Decide which resources are necessary for the current task.
3. Load only those resources.
4. Do not assume missing information is present in the paper.
"""

    (skill_dir / "SKILL.md").write_text(skill_md, encoding="utf-8")

    manifest = {
        "paper_id": paper_id,
        "title": skill_data.get("title") or filename,
        "authors": skill_data.get("authors") or [],
        "description": skill_data.get("description") or "",
        "overall_summary": skill_data.get("overall_summary") or "",
        "capabilities": skill_data.get("capabilities") or [],
        "method_names": skill_data.get("method_names") or [],
        "keywords": skill_data.get("keywords") or [],
        "available_resources": available_resources,
        "source_filename": filename,
        "source_sha256": pdf_hash,
        "page_count": page_count,
        "extracted_urls": extracted_urls,
        "github_urls": [u for u in extracted_urls if "github.com" in u.lower()],
        "schema_version": SCHEMA_VERSION,
        "parser": "PyMuPDF",
        "openai_model": OPENAI_MODEL,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    (skill_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return manifest


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/process")
async def process_paper(file: UploadFile = File(...)) -> dict[str, Any]:
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are supported.")

    pdf_bytes = await file.read()
    if not pdf_bytes:
        raise HTTPException(status_code=400, detail="Uploaded PDF is empty.")

    pdf_hash = sha256_bytes(pdf_bytes)
    paper_id = pdf_hash[:12]
    skill_dir = SKILLS_DIR / paper_id
    manifest_path = skill_dir / "manifest.json"

    # Reuse exact snapshot if already processed.
    if manifest_path.exists():
        logger.info("Reusing existing Paper Skill %s", paper_id)
        return json.loads(manifest_path.read_text(encoding="utf-8"))

    upload_path = UPLOAD_DIR / f"{paper_id}.pdf"
    upload_path.write_bytes(pdf_bytes)

    logger.info("Extracting PDF %s", file.filename)
    try:
        text, page_count = extract_pdf_text(pdf_bytes)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Could not parse PDF: {exc}") from exc

    if len(text.strip()) < 200:
        raise HTTPException(
            status_code=400,
            detail="PDF contains too little extractable text. Scanned PDFs need OCR, which is not included in this milestone.",
        )

    logger.info("Building Paper Skill %s", paper_id)
    skill_data = build_paper_skill(text, file.filename)
    manifest = write_skill(
        paper_id=paper_id,
        filename=file.filename,
        pdf_hash=pdf_hash,
        page_count=page_count,
        extracted_urls=extract_urls(text),
        skill_data=skill_data,
    )

    logger.info(
        "Created Paper Skill %s with resources=%s",
        paper_id,
        manifest["available_resources"],
    )
    return manifest
