"""Step 2 input and output (`unit_v1`, design doc section 4).

`build_unit_prompt()` is the single source of the step 2 prompt. Teacher
labelling, tuning data and inference all call it, so they cannot drift apart.
"""

from __future__ import annotations

import json
from importlib.resources import files
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

UNIT_VERSION = "unit_v1"
LENGTH_RATIO = 0.15
MIN_WORDS = 50
MAX_WORDS = 400
ABSTRACT_MAX_WORDS = 300

# conclusion, like abstract, describes a position in the paper rather than a topic,
# so it is never a secondary tag
SecondaryField = Literal[
    "introduction", "problem", "related_work", "method", "architecture", "data", "training",
    "experiments", "results", "implementation", "limitations",
]


class Fact(BaseModel):
    type: Literal["dataset", "metric", "result", "hyperparameter", "other"]
    label: str | None = None
    text: str
    quote: str


class SecondaryTag(BaseModel):
    tag: SecondaryField
    quote: str


class UnitOutput(BaseModel):
    summary: str
    facts: list[Fact] = Field(default_factory=list, max_length=20)
    secondary_tags: list[SecondaryTag] = Field(default_factory=list, max_length=3)


def system_prompt() -> str:
    return files("agent1.prompts").joinpath(f"{UNIT_VERSION}.txt").read_text().strip()


def target_words(unit_words: int, ratio: float = LENGTH_RATIO, min_words: int = MIN_WORDS,
                 max_words: int = MAX_WORDS) -> int:
    return max(min_words, min(max_words, round(ratio * unit_words)))


def paper_context(units: list[dict], title: str) -> dict:
    """Title (from outline.json), abstract and outline lines for one paper."""
    abstract = next((u["text"] for u in units if u["tag"] == "abstract"), "")
    if abstract.lower().startswith("abstract"):
        abstract = abstract[len("abstract"):].lstrip(" .:-")
    outline = [u["path"] for u in units if u["skip"] not in ("front_matter", "verbatim")]
    return {"title": title, "abstract": " ".join(abstract.split()[:ABSTRACT_MAX_WORDS]), "outline": outline}


def load_paper(step1_dir: Path, paper_id: str, outline_version: str = "outline_v1") -> tuple[list[dict], dict]:
    """Units and prompt context for one paper from a step 1 output folder."""
    units = [json.loads(l) for l in (step1_dir / "units" / outline_version / f"{paper_id}.jsonl").open()]
    outline = json.loads((step1_dir / "outlines" / outline_version / f"{paper_id}.json").read_text())
    return units, paper_context(units, outline.get("title", ""))


def build_unit_prompt(unit: dict, context: dict, **length) -> str:
    """`length` overrides ratio / min_words / max_words (used by the length pilot)."""
    lines = []
    for path in context["outline"]:
        marker = "   <- this unit" if path == unit["path"] else ""
        lines.append(f"{'  ' * (len(path) - 1)}{path[-1]}{marker}")
    return "\n".join([
        f"Paper: {context['title']}",
        f"Abstract: {context['abstract']}",
        "Outline:",
        *[f"  {l}" for l in lines],
        f"Unit: {' > '.join(unit['path'])}",
        f"Primary tag: {unit['tag']}",
        f"Target length: about {target_words(unit['words'], **length)} words",
        "",
        unit["text"],
    ])
