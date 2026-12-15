"""Shared fixtures: a temporary data root, a fake LLM, a fixture run folder and a test client.

No real model and no Hugging Face Hub is called in these tests.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

FIXTURE_RUNS = Path(__file__).parent / "fixtures" / "runs"

TEXT_REQUIREMENT = {
    "task": "text classification",
    "dataset_name": "IMDb",
    "files": [
        {"path": "train.csv", "format": "csv", "split": "train",
         "columns": [{"name": "text", "type": "text"}, {"name": "label", "type": "int", "role": "label"}]},
        {"path": "test.csv", "format": "csv", "split": "test",
         "columns": [{"name": "text", "type": "text"}, {"name": "label", "type": "int", "role": "label"}]},
    ],
}
HUB_PLAN = {
    "mode": "huggingface", "repo_id": "stanfordnlp/imdb", "config": None, "is_paper_dataset": True,
    "splits": {"train.csv": "train", "test.csv": "test"},
    "column_mapping": {"review": "text", "sentiment": "label"}, "reason": "the paper's dataset",
}


class FakeLLM:
    """Stands in for LLMClient: returns queued answers and records every call."""

    def __init__(self, answers: list | None = None) -> None:
        self.answers = list(answers or [])
        self.calls: list[tuple[str, str]] = []

    def json(self, system_prompt: str, user_prompt: str, temperature: float = 0.1) -> dict:
        self.calls.append((system_prompt, user_prompt))
        answer = self.answers.pop(0) if self.answers else {}
        if isinstance(answer, Exception):
            raise answer
        return answer


def no_llm():
    raise AssertionError("the model must not be called in this test")


@pytest.fixture
def data_root(tmp_path, monkeypatch) -> Path:
    root = tmp_path / "data"
    (root / "generated").mkdir(parents=True)
    monkeypatch.setenv("DATA_ROOT", str(root))
    monkeypatch.setenv("DATASET_SYNTHETIC_ROWS", "60")
    monkeypatch.setenv("DATASET_MAX_ROWS", "40")
    return root


@pytest.fixture
def run_dir(data_root) -> Path:
    """The text_clf fixture copied to <data_root>/generated/text_clf."""
    target = data_root / "generated" / "text_clf"
    shutil.copytree(FIXTURE_RUNS / "text_clf", target)
    return target


@pytest.fixture
def hub(monkeypatch):
    """Replace the Hub: `rows` is what any split returns, `exists` whether a repo is found."""
    from src import fetch, resolve

    state = {"rows": [{"review": f"good film {i}", "sentiment": i % 2, "extra": i} for i in range(100)],
             "exists": True, "calls": []}

    def load_rows(repo_id, config, split, limit, scan=0, seed=0):
        state["calls"].append((repo_id, config, split, limit))
        if isinstance(state["rows"], Exception):
            raise state["rows"]
        return state["rows"][:limit]

    monkeypatch.setattr(fetch, "load_rows", load_rows)
    monkeypatch.setattr(resolve, "canonical_repo", lambda repo_id: repo_id if state["exists"] else None)
    return state


@pytest.fixture
def client(data_root) -> TestClient:
    from src import main

    return TestClient(main.app)
