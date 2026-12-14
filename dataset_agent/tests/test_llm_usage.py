"""Token and cost log line of the dataset step's LLM client (no network)."""
import json
import logging
from types import SimpleNamespace

import pytest
from google.genai import types

from src.llm import LLMClient


@pytest.fixture
def usage_lines():
    lines = []
    handler = logging.Handler()
    handler.emit = lambda record: lines.append(json.loads(record.getMessage()))
    logging.getLogger("llm_usage").addHandler(handler)
    yield lines
    logging.getLogger("llm_usage").removeHandler(handler)


def client_returning(text):
    response = types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(parts=[types.Part(text=text)]))],
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=2000, cached_content_token_count=1000,
            candidates_token_count=100, thoughts_token_count=20),
    )
    llm = LLMClient.__new__(LLMClient)
    llm.provider, llm.model, llm.location = "vertex", "gemini-3.8-flash", "global"
    llm.client = SimpleNamespace(models=SimpleNamespace(generate_content=lambda **kw: response))
    return llm


def test_call_logs_tokens_and_cost(usage_lines):
    assert client_returning('{"ok": true}').json("system", "user") == {"ok": True}
    (line,) = usage_lines
    assert line["event"] == "llm_call" and line["component"] == "dataset-agent" and line["status"] == "ok"
    assert (line["input_tokens"], line["cached_tokens"], line["output_tokens"], line["thinking_tokens"]) == (2000, 1000, 100, 20)
    assert line["cost_usd"] == pytest.approx((1000 * 0.75 + 1000 * 0.075 + 120 * 3.75) / 1e6)


def test_unparseable_response_is_still_logged(usage_lines):
    with pytest.raises(ValueError):
        client_returning("not json").json("system", "user")
    assert usage_lines[0]["status"] == "invalid_response"
