"""LLMClient configuration (no network: provider clients are not called)."""
from __future__ import annotations

import json
import logging
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src import llm as llm_module
from src.llm import JSON_ATTEMPTS, LLMClient, ModelResponseError, _json_object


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


@pytest.mark.parametrize("wrapper", [
    lambda text: text,
    lambda text: " \n\ufeff" + text + "\n ",
    lambda text: "```json\n" + text + "\n```",
    lambda text: "```JSON\n" + text + "\n```",
    lambda text: "```\n" + text + "\n```",
])
def test_unwrap_preserves_generated_code(wrapper):
    bundle = {"files": [{"path": "main.py", "content": 'print("{hello}")\n# ```json\n'}]}
    assert _json_object(wrapper(json.dumps(bundle))) == bundle


@pytest.mark.parametrize("content", [
    None, "", "  \n", "\ufeff", "not JSON", "[]", "null", '"text"',
    '{"files": [', 'Explanation: {"files": []}', '{"ok": true} extra',
])
def test_rejects_missing_partial_or_ambiguous_responses(content):
    with pytest.raises(ValueError):
        _json_object(content)


def fake_client(provider, answers):
    llm = LLMClient.__new__(LLMClient)
    llm.provider = provider
    llm.model = "test-model"
    llm.progress = Mock()
    call = Mock(side_effect=answers)
    setattr(llm, "_" + provider, call)
    return llm, call


@pytest.mark.parametrize("provider", ["vertex", "openai"])
def test_invalid_json_retries_and_recovers(provider):
    llm, call = fake_client(provider, [
        ("not JSON", {"finish_reason": "STOP"}),
        ('{"files": []}', {}),
    ])
    assert llm.json("system", "original user context", temperature=0.2) == {"files": []}
    assert call.call_count == 2
    assert call.call_args_list[0].args == ("system", "original user context", 0.2)
    assert "valid JSON object" in call.call_args.args[0]
    assert call.call_args.args[1:] == ("original user context", 0.0)
    assert llm.progress.call_args_list[0].args[1] == "running"
    assert llm.progress.call_args.args[1] == "done"


def test_exhaustion_is_bounded_and_logs_metadata_without_response(caplog):
    private_content = 'PRIVATE-CODE-CONTENTS {"files":'
    llm, call = fake_client("vertex", [
        (private_content, {"finish_reason": "MAX_TOKENS", "output_tokens": 42})
    ] * JSON_ATTEMPTS)
    with pytest.raises(ModelResponseError, match="after 3 attempts") as error:
        llm.json("system", "user")
    assert call.call_count == JSON_ATTEMPTS
    assert private_content not in str(error.value)
    assert private_content not in caplog.text
    assert "MAX_TOKENS" in caplog.text
    assert "output_tokens=42" in caplog.text
    assert llm.progress.call_args.args[1] == "error"


def test_empty_response_is_not_silently_accepted_as_empty_object():
    llm, call = fake_client("vertex", [(None, {}), ('{"ok": true}', {})])
    assert llm.json("system", "user") == {"ok": True}
    assert call.call_count == 2


def test_valid_response_does_not_retry():
    llm, call = fake_client("vertex", [('```json\n{"ok": true}\n```', {})])
    assert llm.json("system", "user") == {"ok": True}
    call.assert_called_once()
    llm.progress.assert_not_called()


def test_transport_failure_is_not_retried_as_format_error():
    llm, call = fake_client("vertex", [TimeoutError("network timeout")])
    with pytest.raises(TimeoutError):
        llm.json("system", "user")
    call.assert_called_once()


def test_progress_cancellation_stops_before_retry():
    llm, call = fake_client("vertex", [("invalid", {})])
    llm.progress.side_effect = RuntimeError("client disconnected")
    with pytest.raises(RuntimeError, match="disconnected"):
        llm.json("system", "user")
    call.assert_called_once()


def test_vertex_records_finish_reason_and_usage():
    from google.genai import types

    response = types.GenerateContentResponse(
        candidates=[types.Candidate(
            content=types.Content(parts=[types.Part(text='{"ok": true}')]),
            finish_reason="STOP",
        )],
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=10, candidates_token_count=5,
        ),
    )
    llm = LLMClient.__new__(LLMClient)
    llm.model = "test-model"
    llm.client = SimpleNamespace(models=SimpleNamespace(generate_content=Mock(return_value=response)))
    content, usage = llm._vertex("system", "user", 0.1)
    assert json.loads(content) == {"ok": True}
    assert "STOP" in usage["finish_reason"]
    assert usage["input_tokens"] == 10
    assert usage["output_tokens"] == 5
    assert usage["thinking_tokens"] == 0 and usage["cached_tokens"] == 0
    config = llm.client.models.generate_content.call_args.kwargs["config"]
    assert config.response_mime_type == "application/json"


@pytest.fixture
def usage_lines():
    lines = []
    handler = logging.Handler()
    handler.emit = lambda record: lines.append(json.loads(record.getMessage()))
    logging.getLogger("llm_usage").addHandler(handler)
    yield lines
    logging.getLogger("llm_usage").removeHandler(handler)


def test_every_attempt_logs_tokens_and_cost(usage_lines):
    tokens = {"input_tokens": 1000, "cached_tokens": 0, "output_tokens": 100, "thinking_tokens": 50}
    llm, call = fake_client("vertex", [("not JSON", tokens), ('{"ok": true}', tokens)])
    llm.model, llm.location = "gemini-3.8-flash", "global"
    assert llm.json("system", "user") == {"ok": True}
    first, second = usage_lines
    assert (first["attempt"], first["status"], first["severity"]) == (1, "invalid_response", "WARNING")
    assert (second["attempt"], second["status"]) == (2, "ok")
    assert second["event"] == "llm_call" and second["component"] == "agent-backend"
    assert second["thinking_tokens"] == 50
    assert second["cost_usd"] == pytest.approx((1000 * 0.75 + 150 * 3.75) / 1e6)


def test_cost_is_null_without_a_price(usage_lines):
    llm, call = fake_client("openai", [('{"ok": true}', {"input_tokens": 10, "output_tokens": 2})])
    llm.location = "openai"
    llm.json("system", "user")
    assert usage_lines[0]["input_tokens"] == 10 and usage_lines[0]["cost_usd"] is None


def test_prices_by_model_and_region():
    assert llm_module.price_for("gemini-3.8-flash")["input"] == 0.75
    assert llm_module.price_for("gemini-3.8-flash", "us-central1")["input"] == pytest.approx(0.825)
    assert llm_module.price_for("projects/1/locations/us/endpoints/2") == llm_module.PRICES["tuned-endpoint"]
    assert llm_module.price_for("gpt-4.1-mini") is None
