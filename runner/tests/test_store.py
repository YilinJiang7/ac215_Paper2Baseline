"""Unit tests for the execution folder: ids, status, result and log reading."""
from __future__ import annotations

import pytest

from src import store
from src.result import ExecutionResult, Status


def test_ids():
    assert store.valid_id("4b65afb6efab") and store.valid_id("a_b-C1")
    assert not any(store.valid_id(bad) for bad in ["", "../x", "a/b", "a b", "a.b"])
    first, second = store.new_execution_id(), store.new_execution_id()
    assert first != second and store.valid_id(first)


@pytest.mark.parametrize("run_id, execution_id", [("../etc", "x"), ("ok", "../../x"), ("", "x")])
def test_execution_dir_rejects_unsafe_ids(tmp_path, run_id, execution_id):
    with pytest.raises(ValueError):
        store.execution_dir(tmp_path, run_id, execution_id)


def test_status_keeps_created_at_and_lists_in_order(tmp_path):
    first = store.execution_dir(tmp_path, "run1", "20261130T100000-aaaaaa")
    second = store.execution_dir(tmp_path, "run1", "20261130T100500-bbbbbb")
    queued = store.write_status(first, "run1", first.name, Status.queued)
    running = store.write_status(first, "run1", first.name, Status.running, "step 2")
    store.write_status(second, "run1", second.name, Status.queued)

    assert running["created_at"] == queued["created_at"]
    assert store.read_status(first)["message"] == "step 2"
    assert [s["execution_id"] for s in store.list_executions(tmp_path, "run1")] == [first.name, second.name]
    assert store.list_executions(tmp_path, "unknown") == []
    assert not list(first.glob("*.tmp"))


def test_result_roundtrip_and_missing(tmp_path):
    exec_dir = store.execution_dir(tmp_path, "run1", "e1")
    assert store.read_result(exec_dir) is None and store.read_status(exec_dir) is None
    store.write_result(exec_dir, ExecutionResult(run_id="run1", execution_id="e1", status=Status.failed))
    data = store.read_result(exec_dir)
    assert data["status"] == "failed" and data["schema_version"] == "execution_v1"


def test_read_log_by_offset(tmp_path):
    (tmp_path / "stdout.log").write_bytes(b"line one\nline two\n")
    first = store.read_log(tmp_path, "stdout", 0, 9)
    assert first["text"] == "line one\n" and first["next_offset"] == 9 and first["size"] == 18
    rest = store.read_log(tmp_path, "stdout", first["next_offset"])
    assert rest["text"] == "line two\n" and rest["next_offset"] == 18
    assert store.read_log(tmp_path, "stdout", 999)["text"] == ""
    assert store.read_log(tmp_path, "stderr")["size"] == 0  # not written yet
    with pytest.raises(ValueError):
        store.read_log(tmp_path, "../secret")
