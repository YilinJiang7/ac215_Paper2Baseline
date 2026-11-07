"""Step 2 input and output (`unit_v1`, design doc section 4).

`build_unit_prompt()` is the single source of the step 2 prompt. Teacher
labelling, tuning data and inference all call it, so they cannot drift apart.
"""

from __future__ import annotations

from importlib.resources import files
from typing import Literal

from pydantic import BaseModel, Field

UNIT_VERSION = "unit_v1"
LENGTH_RATIO = 0.12
MIN_WORDS = 50
MAX_WORDS = 400
ABSTRACT_MAX_WORDS = 300

SecondaryField = Literal[
    "introduction", "problem", "method", "architecture", "data", "training",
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


def target_words(unit_words: int) -> int:
    return max(MIN_WORDS, min(MAX_WORDS, round(LENGTH_RATIO * unit_words)))


def paper_context(units: list[dict], title: str = "") -> dict:
    """Title, abstract and outline lines for one paper, from its units."""
    abstract = next((u["text"] for u in units if u["tag"] == "abstract"), "")
    if abstract.lower().startswith("abstract"):
        abstract = abstract[len("abstract"):].lstrip(" .:-")
    if not title:
        front = next((u["text"] for u in units if u["skip"] == "front_matter"), "")
        title = " ".join(front.split()[:20])
    outline = [u["path"] for u in units if u["skip"] not in ("front_matter", "verbatim")]
    return {"title": title, "abstract": " ".join(abstract.split()[:ABSTRACT_MAX_WORDS]), "outline": outline}


def build_unit_prompt(unit: dict, context: dict) -> str:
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
        f"Target length: about {target_words(unit['words'])} words",
        "",
        unit["text"],
    ])
