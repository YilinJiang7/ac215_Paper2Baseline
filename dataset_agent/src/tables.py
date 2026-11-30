"""Writing data files and describing them for the card."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .card import FileInfo, FileSpec

MAX_CLASSES_FOR_COUNTS = 50


def write_table(frame: pd.DataFrame, path: Path, fmt: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if fmt == "csv":
        frame.to_csv(path, index=False)
    elif fmt == "jsonl":
        frame.to_json(path, orient="records", lines=True, force_ascii=False)
    elif fmt == "parquet":
        frame.to_parquet(path, index=False)
    else:
        raise ValueError(f"not a table format: {fmt}")


def write_arrays(arrays: dict[str, np.ndarray], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(path, **arrays)


def stats_for(values: Any) -> dict[str, Any]:
    """Class counts for a label with few distinct values, else mean and variance."""
    series = pd.Series(np.asarray(values).ravel())
    numeric = pd.api.types.is_numeric_dtype(series)
    if numeric and (pd.api.types.is_float_dtype(series) or series.nunique() > MAX_CLASSES_FOR_COUNTS):
        return {"kind": "numeric", "mean": float(series.mean()), "variance": float(series.var(ddof=0))}
    counts = series.astype(str).value_counts().sort_index()
    return {"kind": "classes", "counts": {str(k): int(v) for k, v in counts.items()}}


def describe(spec: FileSpec, path: Path, data: pd.DataFrame | dict[str, np.ndarray]) -> FileInfo:
    labels = [col.name for col in spec.columns if col.role == "label"]
    if isinstance(data, pd.DataFrame):
        rows, columns = len(data), [str(c) for c in data.columns]
    else:
        rows, columns = (len(next(iter(data.values()))) if data else 0), list(data)
    return FileInfo(
        path=spec.path, format=spec.format, split=spec.split, rows=rows, bytes=path.stat().st_size,
        columns=columns, label_stats={name: stats_for(data[name]) for name in labels if name in columns},
    )
