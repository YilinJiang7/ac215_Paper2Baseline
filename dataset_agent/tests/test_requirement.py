"""Unit tests for the data requirement: request, then metadata, then inferred from code."""
from __future__ import annotations

import json

import pytest
from conftest import TEXT_REQUIREMENT, FakeLLM, no_llm

from src.config import get_settings
from src.requirement import RequirementError, code_view, resolve_requirement


def test_request_wins_and_model_is_not_called(run_dir):
    need = resolve_requirement(run_dir, get_settings(), no_llm, TEXT_REQUIREMENT)
    assert need.source == "request"
    assert [f.path for f in need.files] == ["train.csv", "test.csv"]
    assert need.files[0].columns[1].role == "label"


def test_metadata_requirement_is_used_before_the_model(run_dir):
    meta = json.loads((run_dir / "_generation_metadata.json").read_text())
    meta["data_requirement"] = {"files": [{"path": "data.parquet", "format": "parquet"}]}
    (run_dir / "_generation_metadata.json").write_text(json.dumps(meta))
    need = resolve_requirement(run_dir, get_settings(), no_llm)
    assert need.source == "metadata" and need.files[0].format == "parquet"


def test_inferred_from_code_with_one_model_call(run_dir):
    llm = FakeLLM([TEXT_REQUIREMENT])
    need = resolve_requirement(run_dir, get_settings(), lambda: llm)
    assert need.source == "inferred" and need.dataset_name == "IMDb"
    assert len(llm.calls) == 1
    shown = json.loads(llm.calls[0][1])["files"]
    assert shown[0]["path"] == "README.md"
    assert "main.py" in [f["path"] for f in shown]
    assert "_generation_metadata.json" not in [f["path"] for f in shown]


def test_program_without_data_files(run_dir):
    need = resolve_requirement(run_dir, get_settings(), lambda: FakeLLM([{"needs_data": False, "files": []}]))
    assert need.needs_data is False and need.files == []


@pytest.mark.parametrize("bad", [
    "not a dict",
    {"files": [{"path": "../train.csv"}]},
    {"files": [{"path": "/etc/passwd"}]},
    {"files": [{"path": "a.csv"}, {"path": "a.csv"}]},
    {"files": [{"path": "dataset_card.json"}]},
    {"files": [{"path": "a.csv", "format": "xlsx"}]},
    {"files": [{"path": "a.csv", "columns": [{"name": "x", "type": "tensor"}]}]},
])
def test_bad_requirement_from_the_model_is_rejected(run_dir, bad):
    with pytest.raises(RequirementError):
        resolve_requirement(run_dir, get_settings(), lambda: FakeLLM([bad]))


def test_empty_run_folder_cannot_be_inferred(tmp_path):
    with pytest.raises(RequirementError, match="no readable code"):
        resolve_requirement(tmp_path, get_settings(), no_llm)


def test_code_view_is_cut_to_the_size_limit(run_dir):
    view = code_view(run_dir, 50)
    assert sum(len(f["content"]) for f in view) == 50
    assert view[0]["path"] == "README.md"
