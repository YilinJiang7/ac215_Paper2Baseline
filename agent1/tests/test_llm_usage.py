import json
import logging
from types import SimpleNamespace

import pymupdf
import pytest
from google.genai import types

from agent1 import llm, run
from agent1.metadata import PaperMetadata
from agent1.unit_prompt import UnitOutput

TUNED = "projects/1/locations/us/endpoints/2"


def test_prices_by_model_and_region():
    assert llm.price_for("gemini-3.8-flash") == {"input": 0.75, "cached": 0.075, "output": 3.75}
    assert llm.price_for("gemini-3.8-flash", "us-central1")["output"] == pytest.approx(3.75 * 1.1)
    assert llm.price_for(TUNED, "us") == llm.PRICES["tuned-endpoint"]  # no extra regional factor
    assert llm.price_for("some-other-model") is None


def test_cost_counts_cached_and_thinking_tokens():
    tokens = {"input_tokens": 1_000_000, "cached_tokens": 200_000,
              "output_tokens": 100_000, "thinking_tokens": 100_000}
    # 0.8M x $0.75 + 0.2M x $0.075 + 0.2M x $3.75
    assert llm.estimate_cost("gemini-3.8-flash", "global", tokens) == pytest.approx(0.6 + 0.015 + 0.75)
    assert llm.estimate_cost("unknown", "global", tokens) is None
    assert llm.estimate_cost("gemini-3.8-flash", "global", llm.gemini_tokens(None)) is None


def test_price_override_from_env(monkeypatch):
    monkeypatch.setenv("LLM_PRICES_JSON", '{"gemini-3.8-flash": {"input": 1.5, "cached": 0.15, "output": 7.5}}')
    assert llm._load_prices()["gemini-3.8-flash"]["input"] == 1.5
    monkeypatch.setenv("LLM_PRICES_JSON", "not json")
    assert llm._load_prices() == llm.PRICES


@pytest.fixture
def usage_lines():
    lines = []
    handler = logging.Handler()
    handler.emit = lambda record: lines.append(json.loads(record.getMessage()))
    logging.getLogger("llm_usage").addHandler(handler)
    yield lines
    logging.getLogger("llm_usage").removeHandler(handler)


def test_structured_logs_one_json_line_per_call(monkeypatch, usage_lines):
    response = types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(parts=[types.Part(
            text='{"summary": "S.", "facts": [], "secondary_tags": []}')]))],
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=1000, candidates_token_count=100, thoughts_token_count=50),
    )
    fake = SimpleNamespace(models=SimpleNamespace(generate_content=lambda **kw: response))
    monkeypatch.setattr(llm, "client", lambda location: fake)

    with llm.paper_scope("2006.14372"):
        llm.structured(TUNED, "system", "user", UnitOutput)
    llm.structured("gemini-3.8-flash", "system", "user", UnitOutput)

    first, second = usage_lines
    assert first["event"] == "llm_call" and first["severity"] == "INFO" and first["status"] == "ok"
    assert first["paper_id"] == "2006.14372" and first["schema"] == "UnitOutput"
    assert first["model"] == TUNED and first["location"] == "us"
    assert (first["input_tokens"], first["output_tokens"], first["thinking_tokens"], first["cached_tokens"]) == (1000, 100, 50, 0)
    assert first["cost_usd"] == pytest.approx((1000 * 0.495 + 150 * 4.125) / 1e6)
    assert second["paper_id"] is None  # outside paper_scope


def test_unparseable_response_is_still_logged(monkeypatch, usage_lines):
    response = types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(parts=[types.Part(text="not json")]))],
        usage_metadata=types.GenerateContentResponseUsageMetadata(prompt_token_count=10, candidates_token_count=2),
    )
    fake = SimpleNamespace(models=SimpleNamespace(generate_content=lambda **kw: response))
    monkeypatch.setattr(llm, "client", lambda location: fake)
    with pytest.raises(ValueError):
        llm.structured("gemini-3.8-flash", "system", "user", UnitOutput)
    assert usage_lines[0]["status"] == "invalid_response" and usage_lines[0]["severity"] == "WARNING"


def test_paper_id_reaches_step2_worker_threads(monkeypatch, tmp_path):
    seen = []

    def fake_structured(model, system, user, schema, thinking=None):
        seen.append(llm._paper_id.get())
        if schema is UnitOutput:
            return UnitOutput(summary="A unit summary.", facts=[], secondary_tags=[])
        return PaperMetadata(title="T", authors=[], description="D.", overall_summary="S.",
                             capabilities=[], method_names=[], keywords=[])

    units = [{"unit_id": f"p:u{i}", "path": [f"{i} Section"], "tag": "method", "skip": None,
              "text": "We train a model.", "char_span": [0, 17], "words": 4} for i in range(6)]
    monkeypatch.setattr(llm, "structured", fake_structured)
    monkeypatch.setattr(run, "step1", lambda doc, pid: ("T", {"source": "embedded"}, units))
    pdf = tmp_path / "x.pdf"
    d = pymupdf.open()
    d.new_page()
    d.save(pdf)

    run.run_agent1(pdf.read_bytes(), paper_id="paper-42")
    assert len(seen) == 7 and set(seen) == {"paper-42"}  # 6 units in threads + metadata
    assert llm._paper_id.get() is None  # reset after the run
