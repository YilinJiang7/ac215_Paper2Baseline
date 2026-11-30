"""Dataset agent settings, read from environment variables each time they are needed."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    return int(raw) if raw else default


@dataclass(frozen=True)
class Settings:
    data_root: Path
    max_rows: int  # rows per file taken from a real dataset
    scan_rows: int  # rows of a real split read to sample from
    synthetic_rows: int  # rows per file when generating
    max_bytes: int  # total size of one prepared dataset
    seed: int
    max_code_chars: int  # how much of the run folder is shown to the model

    @property
    def generated_dir(self) -> Path:
        return self.data_root / "generated"

    @property
    def skills_dir(self) -> Path:
        return self.data_root / "skills"

    @property
    def datasets_dir(self) -> Path:
        return self.data_root / "datasets"


def get_settings() -> Settings:
    return Settings(
        data_root=Path(os.getenv("DATA_ROOT", "/data")),
        max_rows=_int("DATASET_MAX_ROWS", 2000),
        scan_rows=_int("DATASET_SCAN_ROWS", 20_000),
        synthetic_rows=_int("DATASET_SYNTHETIC_ROWS", 500),
        max_bytes=_int("DATASET_MAX_MB", 50) * 1024 * 1024,
        seed=_int("DATASET_SEED", 0),
        max_code_chars=_int("DATASET_MAX_CODE_CHARS", 60_000),
    )
