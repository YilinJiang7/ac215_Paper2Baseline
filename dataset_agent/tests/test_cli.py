"""Tests for the command-line entry point."""
from __future__ import annotations

import json

import pytest
from conftest import FIXTURE_RUNS, TEXT_REQUIREMENT, FakeLLM

from src import cli


def test_cli_with_requirement_file_writes_dataset_and_prints_card(data_root, tmp_path, capsys):
    requirement = tmp_path / "requirement.json"
    requirement.write_text(json.dumps(TEXT_REQUIREMENT))
    out = tmp_path / "out"
    code = cli.main([str(FIXTURE_RUNS / "text_clf"), "--out", str(out), "--requirement", str(requirement),
                     "--synthetic"])
    card = json.loads(capsys.readouterr().out)

    assert code == 0 and card["mode"] == "synthetic"
    assert (out / "datasets" / "text_clf" / card["dataset_id"] / "train.csv").is_file()


def test_cli_infers_the_requirement_with_the_model(data_root, capsys, monkeypatch):
    fake = FakeLLM([TEXT_REQUIREMENT])
    monkeypatch.setattr(cli, "_llm", lambda: fake)
    assert cli.main([str(FIXTURE_RUNS / "text_clf"), "--synthetic", "--force"]) == 0
    assert json.loads(capsys.readouterr().out)["requirement"]["source"] == "inferred"
    assert len(fake.calls) == 1


def test_cli_reports_a_bad_requirement(data_root, capsys, monkeypatch):
    monkeypatch.setattr(cli, "_llm", lambda: FakeLLM(["nonsense"]))
    assert cli.main([str(FIXTURE_RUNS / "text_clf")]) == 2
    assert "error:" in capsys.readouterr().err


def test_cli_rejects_a_missing_folder(data_root, tmp_path):
    with pytest.raises(SystemExit) as exc:
        cli.main([str(tmp_path / "nope")])
    assert exc.value.code == 2
