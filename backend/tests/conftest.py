"""Shared fixtures: a temporary /data folder, a fake LLM and a test client.

No real model, GitHub or Paper Processor is called in these tests.
"""
from __future__ import annotations

import importlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


class FakeLLM:
    """Stands in for LLMClient: returns queued answers and records every call."""

    def __init__(self, answers: list[dict] | None = None) -> None:
        self.answers = list(answers or [])
        self.calls: list[tuple[str, str]] = []

    def json(self, system_prompt: str, user_prompt: str, temperature: float = 0.1) -> dict:
        self.calls.append((system_prompt, user_prompt))
        return self.answers.pop(0) if self.answers else {}


def write_skill(data_root: Path, paper_id: str, resources: dict[str, str]) -> dict:
    """Write a Paper Skill the way the Paper Processor does (manifest + references)."""
    skill_dir = data_root / "skills" / paper_id
    (skill_dir / "references").mkdir(parents=True)
    for name, text in resources.items():
        (skill_dir / "references" / f"{name}.md").write_text(text, encoding="utf-8")
    manifest = {
        "paper_id": paper_id,
        "title": f"Paper {paper_id}",
        "description": "A test paper.",
        "overall_summary": "Summary.",
        "capabilities": ["classification"],
        "available_resources": list(resources),
        "github_urls": [],
    }
    (skill_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return manifest


@pytest.fixture
def data_root(tmp_path, monkeypatch) -> Path:
    """Point DATA_ROOT at a temp folder and reload the modules that read it."""
    monkeypatch.setenv("DATA_ROOT", str(tmp_path))
    from src import code_agent, main, purpose_agent, skills

    for module in (skills, purpose_agent, code_agent, main):
        importlib.reload(module)
    return tmp_path


@pytest.fixture
def client(data_root) -> TestClient:
    from src import main

    return TestClient(main.app)
