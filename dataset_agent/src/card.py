"""Data shapes of the dataset step: what the code needs, the plan, and the card."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

SCHEMA_VERSION = "dataset_card_v1"
CARD_FILE = "dataset_card.json"

ColumnType = Literal["int", "float", "text", "category", "image"]
FileFormat = Literal["csv", "jsonl", "parquet", "npz"]
DELIMITER_NAMES = {"\\t": "\t", "tab": "\t", "comma": ",", "space": " ", "pipe": "|", "semicolon": ";"}
Mode = Literal["paper_dataset_subset", "substitute_dataset", "synthetic", "none"]


class ColumnSpec(BaseModel):
    name: str
    type: ColumnType = "float"
    role: Literal["feature", "label", "id"] = "feature"
    classes: list[str] | None = None  # for a category column
    shape: list[int] | None = None  # for an image column, e.g. [28, 28] or [32, 32, 3]


class FileSpec(BaseModel):
    """One file the generated code expects to find in the data folder."""

    path: str  # relative to the data folder
    format: FileFormat = "csv"
    split: str = "train"
    delimiter: str = ","  # csv only: the character between fields, e.g. "\t"
    header: bool = True  # csv only: whether the first line holds the column names
    columns: list[ColumnSpec] = Field(default_factory=list)

    @field_validator("delimiter", mode="before")
    @classmethod
    def _one_character(cls, value: Any) -> str:
        if value is None or value == "":
            return ","
        value = DELIMITER_NAMES.get(str(value).lower(), str(value))
        if len(value) != 1 or value in '"\r\n':
            raise ValueError("delimiter must be one character")
        return value


class DataRequirement(BaseModel):
    """What the generated code reads. Produced by Agent 3 or inferred from its code."""

    needs_data: bool = True  # false when the program makes its own data (e.g. an RL environment)
    task: str = ""
    dataset_name: str = ""  # the dataset the paper used, if known
    files: list[FileSpec] = Field(default_factory=list)
    notes: str = ""
    source: str = "request"  # request | metadata | inferred


class DatasetPlan(BaseModel):
    """How to get the data: a Hugging Face dataset or a generated one."""

    mode: Literal["huggingface", "synthetic", "none"] = "synthetic"
    repo_id: str = ""
    config: str | None = None
    is_paper_dataset: bool = False
    splits: dict[str, str] = Field(default_factory=dict)  # expected file path -> Hub split
    column_mapping: dict[str, str] = Field(default_factory=dict)  # Hub column -> expected column
    reason: str = ""


class FileInfo(BaseModel):
    path: str
    format: str
    split: str
    delimiter: str | None = None  # csv only
    header: bool | None = None  # csv only
    rows: int
    bytes: int
    columns: list[str]
    label_stats: dict[str, Any] = Field(default_factory=dict)  # label column -> counts or mean/variance


class DatasetCard(BaseModel):
    schema_version: str = SCHEMA_VERSION
    run_id: str
    dataset_id: str
    mode: Mode
    source: str = ""  # e.g. "huggingface:stanfordnlp/imdb" or "generated"
    repo_id: str = ""
    config: str | None = None
    column_mapping: dict[str, str] = Field(default_factory=dict)
    files: list[FileInfo] = Field(default_factory=list)
    requirement: DataRequirement
    caps: dict[str, int] = Field(default_factory=dict)
    seed: int | None = None
    notes: list[str] = Field(default_factory=list)
    created_at: str = ""
