"""Tests for a whole execution: real child processes on the fixture run folders."""
from __future__ import annotations

import json
import os
import stat
import time

import pytest
from conftest import needs_uv

from src import store
from src.config import get_settings
from src.executor import copy_code, error_summary, execute, install_command, requirements_file
from src.result import Status

pytestmark = needs_uv


def _execute(run_dir, **kwargs):
    return execute(run_dir, run_dir.name, store.new_execution_id(), **kwargs)


def _exec_dir(result):
    return store.execution_dir(get_settings().executions_dir, result.run_id, result.execution_id)


def test_success_writes_result_metrics_and_logs(make_run, make_dataset):
    run_dir = make_run("ok_metrics")
    result = _execute(run_dir, data_dir=make_dataset("ok_metrics"))

    assert result.status is Status.succeeded
    assert result.spec.source == "fallback" and result.spec.command == ["python", "main.py"]
    assert result.metrics_raw == {"accuracy": 0.75, "n_data_files": 2}
    assert result.dataset_id == "ds1"
    assert [p.name for p in result.phases] == ["install", "run"]
    assert result.phases[1].exit_code == 0
    assert "done" in result.phases[1].tails["stdout"]

    exec_dir = _exec_dir(result)
    assert json.loads((exec_dir / "dataset_card.json").read_text())["dataset_id"] == "ds1"
    assert json.loads((exec_dir / "result.json").read_text())["status"] == "succeeded"
    assert json.loads((exec_dir / "status.json").read_text())["status"] == "succeeded"
    assert "data files: ['dataset_card.json', 'train.csv']" in (exec_dir / "stdout.log").read_text()
    assert (exec_dir / "install.log").is_file()
    assert json.loads((exec_dir / "outputs" / "metrics.json").read_text())["accuracy"] == 0.75
    assert result.output_files[0].path == "metrics.json"  # metrics first


def test_generated_folder_is_not_modified_and_workdir_is_removed(make_run):
    run_dir = make_run("ok_metrics")
    before = sorted(p.name for p in run_dir.iterdir())
    _execute(run_dir)
    assert sorted(p.name for p in run_dir.iterdir()) == before
    assert not any(get_settings().work_dir.glob("ok_metrics-*"))


def test_child_environment_has_no_inherited_secrets(make_run, monkeypatch):
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", "/secrets/adc.json")
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_secret")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret")
    result = _execute(make_run("ok_metrics"))

    env = json.loads((_exec_dir(result) / "outputs" / "outputs" / "env.json").read_text())
    assert not {"GOOGLE_APPLICATION_CREDENTIALS", "GITHUB_TOKEN", "OPENAI_API_KEY", "DATA_ROOT"} & set(env)
    assert env["P2B_DATA_DIR"].endswith("/code/data")
    assert env["HOME"].endswith("/home")


def test_entry_command_and_revision_from_metadata(make_run):
    result = _execute(make_run("with_metadata"), spec_override={"metrics_path": "results/scores.json"})
    assert result.status is Status.succeeded
    assert result.spec.source == "metadata"
    assert result.code_revision == 2
    assert result.metrics_raw == {"args": ["--epochs", "1"], "f1": 0.5}


def test_missing_metrics_file_is_reported_not_fatal(make_run):
    result = _execute(make_run("with_metadata"))
    assert result.status is Status.succeeded
    assert result.metrics_raw is None
    assert "metrics.json was not written" in result.metrics_error


def test_crash_gives_failed_with_traceback_summary(make_run):
    result = _execute(make_run("crash"))
    assert result.status is Status.failed
    assert result.phases[-1].exit_code == 1
    assert result.error_summary.startswith("Traceback (most recent call last):")
    assert "ValueError: expected column 'label'" in result.error_summary
    assert 'File "main.py", line 8' in result.error_summary  # scratch path removed
    assert "loading data" in result.phases[-1].tails["stdout"]


def test_timeout_kills_the_program_and_its_children(make_run):
    started = time.monotonic()
    result = _execute(make_run("hang"), run_timeout=2)
    assert time.monotonic() - started < 30
    assert result.status is Status.timeout
    assert result.phases[-1].timed_out is True

    child_pid = int((_exec_dir(result) / "outputs" / "child.pid").read_text())
    for _ in range(50):  # the orphan is reaped by init shortly after the kill
        try:
            os.kill(child_pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.1)
    else:
        pytest.fail("child process survived the timeout")


def test_log_output_is_capped(make_run, monkeypatch):
    monkeypatch.setenv("RUNNER_MAX_LOG_BYTES", "5000")
    result = _execute(make_run("noisy"))
    assert result.status is Status.succeeded
    assert result.phases[-1].truncated == {"stdout": True, "stderr": False}
    log = (_exec_dir(result) / "stdout.log").read_text()
    assert len(log) < 5200
    assert "output truncated at 5000 bytes" in log
    assert "to stderr" in (_exec_dir(result) / "stderr.log").read_text()


def test_no_entry_is_invalid_spec(make_run):
    result = _execute(make_run("no_entry"))
    assert result.status is Status.invalid_spec
    assert "no entry command" in result.message
    assert result.phases == []


def test_missing_run_folder_and_data_dir(data_root, make_run):
    result = execute(data_root / "generated" / "ghost", "ghost", store.new_execution_id())
    assert result.status is Status.invalid_spec

    result = _execute(make_run("ok_metrics"), data_dir=data_root / "datasets" / "nope")
    assert result.status is Status.invalid_spec
    assert "data_dir not found" in result.message


def test_command_that_does_not_exist_fails_cleanly(make_run):
    result = _execute(make_run("ok_metrics"), spec_override={"command": ["no-such-program-p2b"]})
    assert result.status is Status.failed
    assert result.phases[-1].exit_code == 127
    assert "could not start" in result.phases[-1].tails["stderr"]


def _fake_uv(tmp_path, body: str) -> str:
    script = tmp_path / "fake-uv"
    script.write_text(f"#!/bin/sh\n{body}\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return str(script)


def test_install_failure(make_run, tmp_path, monkeypatch):
    monkeypatch.setenv("RUNNER_UV_BIN", _fake_uv(tmp_path, "echo 'No solution found: torch==99' >&2; exit 1"))
    result = _execute(make_run("ok_metrics"))
    assert result.status is Status.install_failed
    assert "exit code 1" in result.message
    assert "No solution found" in result.error_summary
    assert [p.name for p in result.phases] == ["install"]


def test_install_timeout(make_run, tmp_path, monkeypatch):
    monkeypatch.setenv("RUNNER_UV_BIN", _fake_uv(tmp_path, "sleep 60"))
    result = _execute(make_run("ok_metrics"), install_timeout=1)
    assert result.status is Status.install_failed
    assert "timed out after 1s" in result.message


def test_request_timeouts_are_clamped(make_run, monkeypatch):
    monkeypatch.setenv("RUNNER_MAX_TIMEOUT", "3")
    result = _execute(make_run("ok_metrics"), run_timeout=9999, install_timeout=9999)
    assert [p.timeout_s for p in result.phases] == [3, 3]


def test_runner_error_is_recorded(make_run, monkeypatch):
    from src import executor

    def boom(*args, **kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(executor, "copy_code", boom)
    result = _execute(make_run("ok_metrics"))
    assert result.status is Status.error
    assert "disk full" in result.message
    assert json.loads((_exec_dir(result) / "status.json").read_text())["status"] == "error"


def test_copy_code_skips_agent3_bookkeeping_and_hash_tracks_content(tmp_path):
    run = tmp_path / "run"
    (run / "pkg").mkdir(parents=True)
    for name in ("main.py", "pkg/__init__.py", "_review.json", "_writer_draft.json", "_generation_metadata.json"):
        (run / name).write_text("x")
    copied, first = copy_code(run, tmp_path / "a")
    assert copied == {"main.py", "pkg/__init__.py"}

    _, same = copy_code(run, tmp_path / "b")
    (run / "main.py").write_text("y")
    _, changed = copy_code(run, tmp_path / "c")
    assert first == same != changed


def test_error_summary_without_traceback_uses_last_lines():
    assert error_summary("a\nb\nKilled\n") == "a\nb\nKilled"
    assert error_summary("") == ""


def test_file_size_limit_stops_the_program(make_run, monkeypatch):
    monkeypatch.setenv("RUNNER_MAX_FILE_MB", "1")
    write = "open('big.bin', 'wb').write(b'0' * 3_000_000)"
    result = _execute(make_run("ok_metrics"), spec_override={"command": ["python", "-c", write]})
    assert result.status is Status.failed
    assert result.limits["max_file_mb"] == 1


def test_sandbox_user_is_passed_to_the_child(make_run, monkeypatch):
    """Switching user needs root, so only check what the child would be started with."""
    import pwd
    import subprocess

    from src import sandbox

    me = pwd.getpwuid(os.getuid())
    seen = []
    real_popen = subprocess.Popen

    def popen(*args, **kwargs):
        seen.append({k: kwargs.pop(k, None) for k in ("user", "group", "extra_groups")})
        return real_popen(*args, **kwargs)

    monkeypatch.setenv("RUNNER_SANDBOX_USER", me.pw_name)
    monkeypatch.setattr(sandbox.subprocess, "Popen", popen)
    result = _execute(make_run("ok_metrics"))
    assert result.status is Status.succeeded
    assert seen and all(s == {"user": me.pw_uid, "group": me.pw_gid, "extra_groups": []} for s in seen)
    assert sandbox.identity(None) == {}


def test_requirements_come_from_pyproject_dependencies(tmp_path):
    code = tmp_path / "code"
    code.mkdir()
    (code / "pyproject.toml").write_text('[project]\nname = "x"\ndependencies = ["numpy>=1.26", "torch"]\n')
    assert requirements_file(code, "pyproject.toml", tmp_path).read_text() == "numpy>=1.26\ntorch\n"

    (code / "pyproject.toml").write_text('[project]\nname = "x"\ndependencies = []\n')
    assert requirements_file(code, "pyproject.toml", tmp_path) is None
    (code / "requirements.txt").write_text("pandas\n")
    assert requirements_file(code, "requirements.txt", tmp_path) == code / "requirements.txt"
    (code / "requirements.txt").write_text("\n")
    assert requirements_file(code, "requirements.txt", tmp_path) is None


def test_unreadable_pyproject_is_an_install_failure(make_run):
    run_dir = make_run("ok_metrics")
    (run_dir / "pyproject.toml").write_text("[project\nname = broken")
    result = _execute(run_dir)
    assert result.status is Status.install_failed
    assert "cannot read dependencies from pyproject.toml" in result.error_summary


def test_install_command_uses_pip_of_the_base_interpreter_when_present(tmp_path, monkeypatch):
    import dataclasses
    import subprocess

    from src import executor

    settings = dataclasses.replace(get_settings(), base_python="/base/python")
    for returncode, expected in ((0, ["/base/python", "-m", "pip", "--python"]), (1, ["uv", "pip", "install"])):
        monkeypatch.setattr(executor.subprocess, "run",
                            lambda *a, **k: subprocess.CompletedProcess(a, returncode))
        command = install_command(settings, "uv", tmp_path / "venv", tmp_path / "requirements.txt")
        assert command[: len(expected)] == expected
        assert command[-2:] == ["-r", str(tmp_path / "requirements.txt")]


def test_pyproject_without_project_dependencies_falls_back(tmp_path):
    code = tmp_path / "code"
    code.mkdir()
    (code / "pyproject.toml").write_text(
        '[tool.poetry]\nname = "x"\n[tool.poetry.dependencies]\npython = ">=3.8"\ntorch = "^2.0.0"\n'
        'pandas = "~1.5"\nnumpy = ">=1.26"\ntqdm = "*"\nrich = {version = "^13.0", optional = true}\n')
    assert requirements_file(code, "pyproject.toml", tmp_path).read_text() == (
        "torch>=2.0.0\npandas>=1.5\nnumpy>=1.26\ntqdm\nrich>=13.0\n")

    (code / "requirements.txt").write_text("torch>=2.0.0\n")
    assert requirements_file(code, "pyproject.toml", tmp_path) == code / "requirements.txt"
