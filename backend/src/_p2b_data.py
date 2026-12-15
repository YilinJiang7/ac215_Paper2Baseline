"""Dataset path handling shipped with generated Paper2Baseline projects."""
from __future__ import annotations

import os
from collections.abc import Iterable
from pathlib import Path


def dataset_root(*, demo_root: str | Path | None = None) -> Path:
    """Use the Runner's dataset directory, or a caller-selected demo directory."""
    source = "demo dataset directory" if demo_root is not None else "P2B_DATA_DIR"
    value = demo_root if demo_root is not None else os.environ.get("P2B_DATA_DIR")
    if not value:
        raise ValueError(f"{source} must point to a dataset directory")
    root = Path(value).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"{source} is not a directory: {root}")
    return root


def dataset_path(
    relative_path: str | Path, *, demo_root: str | Path | None = None,
) -> Path:
    """Find a required file or subdirectory within the selected dataset."""
    root = dataset_root(demo_root=demo_root)
    relative = Path(relative_path)
    path = (root / relative).resolve()
    if relative.is_absolute() or ".." in relative.parts or not path.is_relative_to(root):
        raise ValueError(f"Dataset path must be relative to {root}: {relative_path}")
    if not path.exists():
        raise FileNotFoundError(f"Required dataset path is missing: {path}")
    return path


def require_columns(path: str | Path, actual: Iterable[str], required: Iterable[str]) -> None:
    """Raise a diagnostic with the missing column names for a tabular input."""
    missing = sorted(set(required).difference(actual))
    if missing:
        raise ValueError(f"{path}: missing required dataset columns: {', '.join(missing)}")
