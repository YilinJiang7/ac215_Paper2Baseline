"""Step 3 metadata (`meta_v1`, design doc section 6): one call per paper.

Input is the paper's first page, its abstract and the step 2 summaries in paper
order, not the full text. Output is the discovery metadata Milestone 2 already
wrote to manifest.json and the backend reads: title, authors, description,
overall_summary, capabilities, method_names, keywords.
"""

from __future__ import annotations

from importlib.resources import files

from google.genai import types
from pydantic import BaseModel, Field

from . import llm

META_VERSION = "meta_v1"
META_MODEL = "gemini-3.8-flash"
META_THINKING = types.ThinkingLevel.MEDIUM
FRONT_MATTER_WORDS = 300
LIST_LIMITS = {"capabilities": 20, "method_names": 20, "keywords": 30}


class PaperMetadata(BaseModel):
    title: str
    authors: list[str] = Field(default_factory=list)
    description: str
    overall_summary: str
    capabilities: list[str] = Field(default_factory=list)
    method_names: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)


def system_prompt() -> str:
    return files("agent1.prompts").joinpath(f"{META_VERSION}.txt").read_text().strip()


def build_meta_prompt(units: list[dict], sections: list[dict], title: str) -> str:
    """units: step 1 units (for the first page and abstract); sections: step 2
    results in paper order, each with `path`, `tag` and `summary` (merge output)."""
    front = next((u["text"] for u in units if u["skip"] == "front_matter"), "")
    abstract = next((u["text"] for u in units if u["tag"] == "abstract"), "")
    lines = [
        f"Extracted title: {title}",
        f"First page: {' '.join(front.split()[:FRONT_MATTER_WORDS])}",
        f"Abstract: {abstract}",
        "",
        "Section summaries:",
    ]
    for s in sections:
        lines += [f"## {' > '.join(s['path'])} ({s['tag']})", s["summary"], ""]
    return "\n".join(lines).rstrip()


def clean(meta: PaperMetadata, title: str) -> PaperMetadata:
    """Strip, drop empty and duplicate list items (case-insensitive), apply limits."""
    out = meta.model_dump()
    out["title"] = out["title"].strip() or title
    for key in ("authors", *LIST_LIMITS):
        seen, items = set(), []
        for item in out[key]:
            item = " ".join(str(item).split())
            if item and item.lower() not in seen:
                seen.add(item.lower())
                items.append(item)
        out[key] = items[: LIST_LIMITS.get(key, len(items))]
    return PaperMetadata(**out)


def describe_paper(units: list[dict], sections: list[dict], title: str,
                   model: str = META_MODEL, thinking: types.ThinkingLevel = META_THINKING) -> dict:
    """One metadata call for one paper; returns the cleaned fields."""
    prompt = build_meta_prompt(units, sections, title)
    meta = llm.structured(model, system_prompt(), prompt, PaperMetadata, thinking=thinking)
    return clean(meta, title).model_dump()


def render_skill_md(paper_id: str, meta: dict, resources: list[str]) -> str:
    """SKILL.md, the human-readable discovery card (same layout as Milestone 2)."""
    return "\n".join([
        "---",
        f"name: paper-{paper_id}",
        f"description: {meta['description']}",
        "---",
        "",
        f"# {meta['title']}",
        "",
        "## Overall summary",
        "",
        meta["overall_summary"],
        "",
        "## Capabilities",
        "",
        *[f"- {c}" for c in meta["capabilities"]],
        "",
        "## Available resources",
        "",
        *[f"- references/{name}.md" for name in resources],
        "",
        "## Usage guidance",
        "",
        "1. Start with this short skill description and overall summary.",
        "2. Decide which resources are necessary for the current task.",
        "3. Load only those resources.",
        "4. Do not assume missing information is present in the paper.",
        "",
    ])
