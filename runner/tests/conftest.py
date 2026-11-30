"""Shared fixtures: a temporary data root, fixture run folders and a test client.

The generated programs here are tiny hand-written stand-ins for Agent 3 output.
They run as real child processes; nothing is downloaded and no model is called.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

FIXTURE_RUNS = Path(__file__).parent / "fixtures" / "runs"

needs_uv = pytest.mark.skipif(shutil.which("uv") is None, reason="uv is needed to create the per-run venv")


@pytest.fixture
def data_root(tmp_path, monkeypatch) -> Path:
    """Point the runner at a temp data root and scratch folder."""
    root = tmp_path / "data"
    (root / "generated").mkdir(parents=True)
    monkeypatch.setenv("DATA_ROOT", str(root))
    monkeypatch.setenv("RUNNER_WORK_DIR", str(tmp_path / "work"))
    monkeypatch.setenv("RUNNER_KILL_GRACE", "1")
    return root


@pytest.fixture
def make_run(data_root):
    """Copy a fixture run folder to <data_root>/generated/<run_id> and return its path."""

    def _make(fixture: str, run_id: str | None = None) -> Path:
        target = data_root / "generated" / (run_id or fixture)
        shutil.copytree(FIXTURE_RUNS / fixture, target)
        return target

    return _make


@pytest.fixture
def make_dataset(data_root):
    """Write a small dataset folder the way the dataset step would."""

    def _make(run_id: str, dataset_id: str = "ds1") -> Path:
        folder = data_root / "datasets" / run_id / dataset_id
        folder.mkdir(parents=True)
        (folder / "train.csv").write_text("text,label\nhello,1\n", encoding="utf-8")
        (folder / "dataset_card.json").write_text(f'{{"dataset_id": "{dataset_id}", "mode": "synthetic"}}',
                                                  encoding="utf-8")
        return folder

    return _make


@pytest.fixture
def client(data_root) -> TestClient:
    from src import main

    return TestClient(main.app)
