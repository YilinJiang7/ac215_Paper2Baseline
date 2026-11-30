"""Work out what data files the generated code expects.

This is the one place that knows where the requirement comes from. Order:
1. a requirement sent with the request,
2. `data_requirement` in Agent 3's `_generation_metadata.json`,
3. one model call that reads the run folder's README and Python files.
"""
from __future__ import annotations

import json
from pathlib import Path, PurePosixPath
from typing import Any, Callable

from pydantic import ValidationError

from .card import DataRequirement
from .config import Settings

METADATA_FILE = "_generation_metadata.json"
REQUIREMENT_KEY = "data_requirement"
PROMPT_VERSION = "dataset_requirement_v1"
PROMPTS_DIR = Path(__file__).parent / "prompts"
CODE_SUFFIXES = {".py", ".md", ".toml", ".yaml", ".yml", ".json", ".txt", ".cfg"}


class RequirementError(ValueError):
    """The data requirement is missing, malformed or unsafe."""


def read_metadata(run_dir: Path) -> dict[str, Any]:
    try:
        data = json.loads((run_dir / METADATA_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _validated(raw: Any, source: str) -> DataRequirement:
    if not isinstance(raw, dict):
        raise RequirementError(f"data requirement from {source} is not an object")
    try:
        requirement = DataRequirement.model_validate({**raw, "source": source})
    except ValidationError as exc:
        raise RequirementError(f"data requirement from {source} is not valid: {exc.errors()[:3]}") from exc
    seen = set()
    for spec in requirement.files:
        path = PurePosixPath(spec.path)
        if not spec.path.strip() or path.is_absolute() or ".." in path.parts or ":" in spec.path:
            raise RequirementError(f"file path must stay inside the data folder: {spec.path!r}")
        if str(path) in seen or str(path) == "dataset_card.json":
            raise RequirementError(f"duplicate or reserved file path: {spec.path!r}")
        seen.add(str(path))
        spec.path = str(path)
    return requirement


def code_view(run_dir: Path, max_chars: int) -> list[dict[str, str]]:
    """The run folder's text files, README first, cut to a total size."""
    paths = sorted(
        (p for p in run_dir.rglob("*") if p.is_file() and p.suffix in CODE_SUFFIXES
         and not p.name.startswith("_") and ".venv" not in p.parts),
        key=lambda p: (p.name != "README.md", p.suffix != ".py", p.as_posix()),
    )
    view, used = [], 0
    for path in paths:
        if used >= max_chars:
            break
        content = path.read_text(encoding="utf-8", errors="replace")[: max_chars - used]
        view.append({"path": path.relative_to(run_dir).as_posix(), "content": content})
        used += len(content)
    return view


def resolve_requirement(run_dir: Path, settings: Settings, llm_factory: Callable[[], Any],
                        override: dict[str, Any] | None = None) -> DataRequirement:
    if override:
        return _validated(override, "request")
    from_metadata = read_metadata(run_dir).get(REQUIREMENT_KEY)
    if from_metadata:
        return _validated(from_metadata, "metadata")

    files = code_view(run_dir, settings.max_code_chars)
    if not files:
        raise RequirementError("the run folder has no readable code to infer a data requirement from")
    system = (PROMPTS_DIR / f"{PROMPT_VERSION}.txt").read_text(encoding="utf-8")
    answer = llm_factory().json(system, json.dumps({"files": files}, ensure_ascii=False), temperature=0.0)
    return _validated(answer, "inferred")
