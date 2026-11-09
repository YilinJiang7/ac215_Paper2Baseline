"""LLMClient configuration (no network: provider clients are not called)."""
from __future__ import annotations

import pytest

from src.llm import LLMClient


def test_unknown_provider_raises(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "nope")
    with pytest.raises(RuntimeError, match="Unknown LLM_PROVIDER"):
        LLMClient()


def test_openai_requires_key(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        LLMClient()


def test_vertex_is_default_and_reads_model(monkeypatch):
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    monkeypatch.setenv("GEMINI_MODEL", "gemini-test")
    llm = LLMClient()  # genai.Client does not call the network on creation
    assert llm.provider == "vertex"
    assert llm.model == "gemini-test"
