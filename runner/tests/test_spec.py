"""Unit tests for spec resolution: request, then metadata, then fallback."""
from __future__ import annotations

import json

import pytest

from src.spec import SpecError, code_revision, resolve_spec


def _run(tmp_path, files: dict[str, str]):
    for name, content in files.items():
        (tmp_path / name).write_text(content, encoding="utf-8")
    return tmp_path


def test_request_command_wins_over_metadata_and_fallback(tmp_path):
    run = _run(tmp_path, {"main.py": "", "pyproject.toml": "",
                          "_generation_metadata.json": json.dumps({"entry_command": ["python", "a.py"]})})
    spec = resolve_spec(run, {"command": "python other.py --fast"})
    assert spec.command == ["python", "other.py", "--fast"]
    assert spec.source == "request"


def test_metadata_entry_command_list_and_string(tmp_path):
    run = _run(tmp_path, {"main.py": "", "_generation_metadata.json": json.dumps({"entry_command": ["python", "a.py"]})})
    assert resolve_spec(run).command == ["python", "a.py"]
    assert resolve_spec(run).source == "metadata"

    (run / "_generation_metadata.json").write_text(json.dumps({"entry_command": "python a.py --x 'b c'"}))
    assert resolve_spec(run).command == ["python", "a.py", "--x", "b c"]


@pytest.mark.parametrize("present, expected", [
    (["main.py", "run.py", "train.py"], "main.py"),
    (["run.py", "train.py"], "run.py"),
    (["train.py"], "train.py"),
])
def test_fallback_entry_order(tmp_path, present, expected):
    run = _run(tmp_path, {name: "" for name in present})
    spec = resolve_spec(run)
    assert spec.command == ["python", expected]
    assert spec.source == "fallback"


def test_no_entry_raises(tmp_path):
    run = _run(tmp_path, {"model.py": "", "README.md": ""})
    with pytest.raises(SpecError, match="no entry command"):
        resolve_spec(run)


def test_unreadable_metadata_falls_back(tmp_path):
    run = _run(tmp_path, {"main.py": "", "_generation_metadata.json": "{not json"})
    assert resolve_spec(run).source == "fallback"


@pytest.mark.parametrize("command", [[], "", ["python", ""], ["python", 3], 7, "python 'unclosed"])
def test_bad_command_rejected(tmp_path, command):
    run = _run(tmp_path, {"main.py": ""})
    with pytest.raises(SpecError):
        resolve_spec(run, {"command": command})


def test_none_values_in_request_are_ignored(tmp_path):
    run = _run(tmp_path, {"main.py": ""})
    spec = resolve_spec(run, {"command": None, "dependency_file": None, "metrics_path": None})
    assert spec.source == "fallback"


def test_dependency_file_detection(tmp_path):
    run = _run(tmp_path, {"main.py": ""})
    assert resolve_spec(run).dependency_file is None
    (run / "requirements.txt").write_text("")
    assert resolve_spec(run).dependency_file == "requirements.txt"
    (run / "pyproject.toml").write_text("")
    assert resolve_spec(run).dependency_file == "pyproject.toml"
    assert resolve_spec(run, {"dependency_file": "requirements.txt"}).dependency_file == "requirements.txt"


def test_missing_dependency_file_rejected(tmp_path):
    run = _run(tmp_path, {"main.py": ""})
    with pytest.raises(SpecError, match="not found"):
        resolve_spec(run, {"dependency_file": "deps.txt"})


@pytest.mark.parametrize("path", ["../metrics.json", "/etc/passwd", "a/../../b.json", "C:metrics.json", ""])
def test_paths_must_stay_inside_run_folder(tmp_path, path):
    run = _run(tmp_path, {"main.py": ""})
    with pytest.raises(SpecError):
        resolve_spec(run, {"metrics_path": path})


def test_metrics_path_default_and_override(tmp_path):
    run = _run(tmp_path, {"main.py": ""})
    assert resolve_spec(run).metrics_path == "metrics.json"
    assert resolve_spec(run, {"metrics_path": "results/scores.json"}).metrics_path == "results/scores.json"


def test_code_revision(tmp_path):
    run = _run(tmp_path, {"main.py": ""})
    assert code_revision(run) is None
    (run / "_generation_metadata.json").write_text(json.dumps({"code_revision": 2}))
    assert code_revision(run) == 2
    (run / "_generation_metadata.json").write_text(json.dumps({"code_revision": "two"}))
    assert code_revision(run) is None
