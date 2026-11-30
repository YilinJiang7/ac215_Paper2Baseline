"""Decide how to install and start a generated codebase.

This is the one place that knows where the entry command comes from. Order:
1. a spec sent with the request,
2. `entry_command` in Agent 3's `_generation_metadata.json`,
3. a fallback: the first of main.py / run.py / train.py at the run folder root.
"""
from __future__ import annotations

import json
import shlex
from pathlib import Path, PurePosixPath
from typing import Any

from .result import RunSpec

METADATA_FILE = "_generation_metadata.json"
ENTRY_KEY = "entry_command"
REVISION_KEY = "code_revision"
FALLBACK_ENTRIES = ("main.py", "run.py", "train.py")
DEPENDENCY_FILES = ("pyproject.toml", "requirements.txt")
DEFAULT_METRICS_PATH = "metrics.json"


class SpecError(ValueError):
    """The run folder or the request does not describe a runnable program."""


def read_metadata(run_dir: Path) -> dict[str, Any]:
    path = run_dir / METADATA_FILE
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def code_revision(run_dir: Path) -> int | None:
    value = read_metadata(run_dir).get(REVISION_KEY)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _command(value: Any, where: str) -> list[str]:
    if isinstance(value, str):
        try:
            value = shlex.split(value)
        except ValueError as exc:
            raise SpecError(f"{where}: cannot parse command: {exc}") from exc
    if not isinstance(value, list) or not value or not all(isinstance(x, str) and x for x in value):
        raise SpecError(f"{where}: command must be a non-empty list of strings or one string")
    return value


def _relative(value: Any, where: str) -> str:
    """A path inside the run folder: relative, no '..', no drive or NUL."""
    if not isinstance(value, str) or not value.strip():
        raise SpecError(f"{where}: path must be a non-empty string")
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or ":" in value or "\x00" in value:
        raise SpecError(f"{where}: path must stay inside the run folder: {value!r}")
    return str(path)


def _dependency_file(run_dir: Path) -> str | None:
    return next((name for name in DEPENDENCY_FILES if (run_dir / name).is_file()), None)


def resolve_spec(run_dir: Path, override: dict[str, Any] | None = None) -> RunSpec:
    """Return the spec for `run_dir`, or raise SpecError if nothing runnable is found."""
    override = {k: v for k, v in (override or {}).items() if v is not None}
    metadata = read_metadata(run_dir)

    if "command" in override:
        command, source = _command(override["command"], "request"), "request"
    elif metadata.get(ENTRY_KEY):
        command, source = _command(metadata[ENTRY_KEY], METADATA_FILE), "metadata"
    else:
        entry = next((name for name in FALLBACK_ENTRIES if (run_dir / name).is_file()), None)
        if entry is None:
            raise SpecError(
                f"no entry command: none in the request, no '{ENTRY_KEY}' in {METADATA_FILE}, "
                f"and none of {', '.join(FALLBACK_ENTRIES)} at the run folder root"
            )
        command, source = ["python", entry], "fallback"

    if "dependency_file" in override:
        dependency_file = _relative(override["dependency_file"], "dependency_file")
        if not (run_dir / dependency_file).is_file():
            raise SpecError(f"dependency_file not found in the run folder: {dependency_file}")
    else:
        dependency_file = _dependency_file(run_dir)

    metrics_path = _relative(override.get("metrics_path", DEFAULT_METRICS_PATH), "metrics_path")
    return RunSpec(command=command, dependency_file=dependency_file,
                   metrics_path=metrics_path, source=source)
