"""Generate a small dataset from a schema.

Deterministic for a given seed. Features depend on the label, so a model that
works can score above chance; this is a stand-in for real data, not a
benchmark. No model-written code is executed here.
"""
from __future__ import annotations

import zlib

import numpy as np
import pandas as pd

from .card import ColumnSpec, FileSpec

DEFAULT_COLUMNS = [ColumnSpec(name=f"feature_{i}", type="float") for i in range(4)] + [
    ColumnSpec(name="label", type="int", role="label")]
FILLER = ["the", "a", "of", "and", "in", "to", "is", "that", "it", "was", "for", "on", "with", "as"]
TOPIC = ["alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf", "hotel", "india", "juliet"]
DEFAULT_IMAGE_SHAPE = [28, 28]
LABEL_NOISE = 0.2


def rng_for(seed: int, path: str) -> np.random.Generator:
    """A separate, stable stream per file, so train and test differ."""
    return np.random.default_rng([seed, zlib.crc32(path.encode())])


def _class_count(label: ColumnSpec | None) -> int:
    if label is None or label.type == "float":
        return 1
    return max(2, len(label.classes or []))


def _feature(col: ColumnSpec, classes: np.ndarray, rng: np.random.Generator) -> np.ndarray | list:
    n = len(classes)
    if col.role == "id":
        return np.arange(n)
    if col.type == "float":
        return np.round(rng.normal(loc=classes.astype(float), scale=1.0), 4)
    if col.type == "int":
        return rng.integers(0, 10, n) + classes
    if col.type == "category":
        options = col.classes or ["a", "b", "c"]
        return [options[i] for i in (rng.integers(0, len(options), n) + classes) % len(options)]
    if col.type == "text":
        texts = []
        for cls in classes:
            words = list(rng.choice(FILLER, size=8)) + [TOPIC[int(cls) % len(TOPIC)]] * 3
            texts.append(" ".join(rng.permutation(words)))
        return texts
    shape = col.shape or DEFAULT_IMAGE_SHAPE
    base = rng.random((n, *shape), dtype=np.float32)
    shift = (classes / max(1, classes.max() + 1)).astype(np.float32)
    return np.clip(base * 0.5 + shift.reshape(n, *[1] * len(shape)) * 0.5, 0, 1)


def _label(col: ColumnSpec, classes: np.ndarray, features: dict, rng: np.random.Generator):
    if col.type == "float":
        numeric = [np.asarray(v, dtype=float) for v in features.values()
                   if isinstance(v, np.ndarray) and v.ndim == 1]
        signal = np.sum(numeric, axis=0) if numeric else np.zeros(len(classes))
        return np.round(signal + rng.normal(scale=0.1, size=len(classes)), 4)
    if col.classes:
        return [col.classes[i] for i in classes]
    return classes  # no class names known: integer ids, which most training code accepts


def generate(spec: FileSpec, rows: int, seed: int) -> pd.DataFrame | dict[str, np.ndarray]:
    """Data for one file: a table, or named arrays for an npz file."""
    rng = rng_for(seed, spec.path)
    columns = spec.columns or DEFAULT_COLUMNS
    label = next((col for col in columns if col.role == "label"), None)
    classes = rng.integers(0, _class_count(label), rows)

    # A share of rows gets features of a random class, so the data is not perfectly separable.
    noisy = np.where(rng.random(rows) < LABEL_NOISE, rng.integers(0, _class_count(label), rows), classes)
    features = {col.name: _feature(col, noisy, rng) for col in columns if col.role != "label"}
    data = {col.name: (_label(col, classes, features, rng) if col.role == "label" else features[col.name])
            for col in columns}

    if spec.format == "npz":
        return {name: np.asarray(values) for name, values in data.items()}
    if any(col.type == "image" for col in columns):
        raise ValueError(f"{spec.path}: image columns need the npz format")
    return pd.DataFrame(data)
