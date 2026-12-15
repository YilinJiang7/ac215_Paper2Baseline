"""The OpenAI provider of LLMClient, with the OpenAI client replaced by a fake."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.llm import LLMClient, ModelResponseError


def openai_reply(content: str):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content), finish_reason="stop")],
        usage=SimpleNamespace(prompt_tokens=12, completion_tokens=5),
    )


def openai_llm(*replies) -> tuple[LLMClient, Mock]:
    create = Mock(side_effect=[openai_reply(text) for text in replies])
    llm = LLMClient.__new__(LLMClient)
    llm.progress = lambda *args: None
    llm.provider, llm.model = "openai", "gpt-test"
    llm.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    return llm, create


def test_openai_client_is_created_with_key_and_model(monkeypatch):
    import openai

    created = {}
    monkeypatch.setattr(openai, "OpenAI", lambda api_key: created.setdefault("key", api_key))
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("OPENAI_MODEL", "gpt-test")

    llm = LLMClient()
    assert (llm.provider, llm.model, created["key"]) == ("openai", "gpt-test", "sk-test")


def test_openai_json_request_and_answer():
    llm, create = openai_llm('{"decision": "relevant"}')

    assert llm.json("system text", "user text", temperature=0.3) == {"decision": "relevant"}

    kwargs = create.call_args.kwargs
    assert kwargs["model"] == "gpt-test"
    assert kwargs["temperature"] == 0.3
    assert kwargs["response_format"] == {"type": "json_object"}
    assert kwargs["messages"] == [{"role": "system", "content": "system text"},
                                  {"role": "user", "content": "user text"}]


def test_openai_invalid_json_is_retried_then_reported():
    llm, create = openai_llm("not json", "still not json", "{broken")
    with pytest.raises(ModelResponseError, match="after 3 attempts"):
        llm.json("system", "user")
    assert create.call_count == 3
    # Retries ask for valid JSON again and use temperature 0.
    assert [c.kwargs["temperature"] for c in create.call_args_list] == [0.1, 0.0, 0.0]
