"""Take a capped slice of a Hugging Face dataset and shape it like the code expects."""
from __future__ import annotations

from typing import Any

import pandas as pd

from .card import DatasetPlan, FileSpec


class FetchError(RuntimeError):
    """The dataset could not be loaded or does not have the expected columns."""


def load_rows(repo_id: str, config: str | None, split: str, limit: int,
              scan: int = 20_000, seed: int = 0) -> list[dict[str, Any]]:
    """`limit` rows of one split, sampled from its first `scan` rows. Kept separate so tests can replace it.

    Many datasets are stored sorted by label, so the head of a split can hold a
    single class; sampling from a shuffled window avoids that for most of them.
    Only datasets stored as plain data files can be used: the installed
    `datasets` version does not run repository loading scripts.
    """
    from datasets import load_dataset

    stream = load_dataset(repo_id, config, split=split, streaming=True)
    return list(stream.shuffle(seed=seed, buffer_size=max(scan, limit)).take(limit))


def fetch_file(spec: FileSpec, plan: DatasetPlan, limit: int, scan: int = 20_000, seed: int = 0) -> pd.DataFrame:
    """Rows for one expected file, with columns renamed and ordered as the code expects."""
    split = plan.splits.get(spec.path, spec.split)
    try:
        rows = load_rows(plan.repo_id, plan.config, split, limit, scan, seed)
    except Exception as exc:
        raise FetchError(f"could not load {plan.repo_id} split {split!r}: {type(exc).__name__}: {exc}") from exc
    if not rows:
        raise FetchError(f"{plan.repo_id} split {split!r} returned no rows")

    frame = pd.DataFrame(rows).rename(columns=plan.column_mapping)
    expected = [col.name for col in spec.columns]
    missing = [name for name in expected if name not in frame.columns]
    if missing:
        raise FetchError(f"{plan.repo_id} has no column for {missing}; available after mapping: "
                         f"{[str(c) for c in frame.columns]}")
    if expected:
        frame = frame[expected]
    # Nested values (lists, dicts, images) cannot go into a flat file as they are.
    for name in frame.columns:
        if frame[name].map(lambda v: isinstance(v, (list, dict, bytes)) or hasattr(v, "save")).any():
            raise FetchError(f"column {name!r} of {plan.repo_id} is not a plain value")
    return frame
