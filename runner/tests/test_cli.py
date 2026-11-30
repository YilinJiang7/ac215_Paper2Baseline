"""Tests for the command-line entry point."""
from __future__ import annotations

import json

import pytest
from conftest import FIXTURE_RUNS, needs_uv

from src import cli


@needs_uv
def test_cli_runs_a_folder_and_prints_the_result(data_root, tmp_path, capsys):
    out = tmp_path / "out"
    code = cli.main([str(FIXTURE_RUNS / "ok_metrics"), "--out", str(out)])
    result = json.loads(capsys.readouterr().out)

    assert code == 0
    assert result["status"] == "succeeded" and result["run_id"] == "ok_metrics"
    exec_dir = out / "executions" / "ok_metrics" / result["execution_id"]
    assert (exec_dir / "result.json").is_file()
    assert not (data_root / "executions").exists()


@needs_uv
def test_cli_exit_code_and_command_override(data_root, capsys):
    code = cli.main([str(FIXTURE_RUNS / "ok_metrics"), "--command", "python -c 'raise SystemExit(3)'"])
    result = json.loads(capsys.readouterr().out)
    assert code == 1
    assert result["status"] == "failed" and result["phases"][-1]["exit_code"] == 3


def test_cli_rejects_a_missing_folder(data_root, tmp_path):
    with pytest.raises(SystemExit) as exc:
        cli.main([str(tmp_path / "nope")])
    assert exc.value.code == 2
