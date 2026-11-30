"""Decide where the data comes from: a Hugging Face dataset or a generated one."""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Callable

from pydantic import ValidationError

from .card import DataRequirement, DatasetPlan
from .config import Settings

logger = logging.getLogger("dataset-agent")

PROMPT_VERSION = "dataset_plan_v1"
PROMPTS_DIR = Path(__file__).parent / "prompts"
# Paper Skill resources that describe the paper's data, in the order they are shown.
PAPER_RESOURCES = ("data", "datasets", "experiments", "training", "results")
MAX_PAPER_CHARS = 12_000
TABULAR = {"csv", "jsonl", "parquet"}


def paper_dataset_text(settings: Settings, paper_ids: list[str]) -> str:
    """What the papers' skills say about their datasets."""
    parts = []
    for paper_id in paper_ids:
        if not isinstance(paper_id, str) or "/" in paper_id or ".." in paper_id:
            continue
        for name in PAPER_RESOURCES:
            path = settings.skills_dir / paper_id / "references" / f"{name}.md"
            if path.is_file():
                parts.append(f"[{paper_id}/{name}]\n{path.read_text(encoding='utf-8', errors='replace')}")
    return "\n\n".join(parts)[:MAX_PAPER_CHARS]


def is_tabular(requirement: DataRequirement) -> bool:
    return all(spec.format in TABULAR and all(col.type != "image" for col in spec.columns)
               for spec in requirement.files)


def canonical_repo(repo_id: str) -> str | None:
    """The dataset's full `owner/name` id if it is on the Hub and open, else None.

    Old short names such as "imdb" resolve to their current id. Kept separate
    so tests can replace it.
    """
    from huggingface_hub import HfApi

    try:
        info = HfApi().dataset_info(repo_id, timeout=15)
    except Exception:
        return None
    if getattr(info, "private", False) or getattr(info, "gated", False):
        return None
    return getattr(info, "id", None) or repo_id


def synthetic(reason: str) -> DatasetPlan:
    return DatasetPlan(mode="synthetic", reason=reason)


def make_plan(requirement: DataRequirement, paper_text: str, llm_factory: Callable[[], Any],
              canonical: Callable[[str], str | None] | None = None) -> DatasetPlan:
    """Ask the model for a source and check it; anything doubtful becomes synthetic."""
    if not requirement.needs_data or not requirement.files:
        return DatasetPlan(mode="none", reason="the program reads no data files")
    if not is_tabular(requirement):
        return synthetic("image or array data is generated, not fetched")

    system = (PROMPTS_DIR / f"{PROMPT_VERSION}.txt").read_text(encoding="utf-8")
    user = json.dumps({"data_requirement": requirement.model_dump(), "paper_datasets": paper_text},
                      ensure_ascii=False)
    try:
        plan = DatasetPlan.model_validate(llm_factory().json(system, user, temperature=0.0))
    except ValidationError:
        return synthetic("the model's plan was not valid")
    except Exception as exc:
        logger.warning("dataset_plan failed error=%s", exc)
        return synthetic(f"the model could not be reached: {type(exc).__name__}")

    if plan.mode != "huggingface":
        return plan if plan.mode == "synthetic" else synthetic("the code expects files, so data is generated")
    found = (canonical or canonical_repo)(plan.repo_id) if plan.repo_id else None
    if not found:
        return synthetic(f"dataset {plan.repo_id!r} was not found on the Hub or is not open")
    plan.repo_id = found
    missing = [spec.path for spec in requirement.files if spec.path not in plan.splits]
    if missing:
        return synthetic(f"the plan gave no split for {', '.join(missing)}")
    return plan
