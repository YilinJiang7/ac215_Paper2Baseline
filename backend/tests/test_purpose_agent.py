"""Unit tests for Agent 2's deterministic guards around the LLM."""
from __future__ import annotations

from conftest import FakeLLM, write_skill


def test_select_resources_drops_unknown_names(data_root):
    from src.purpose_agent import PurposeMatchingAgent

    manifest = write_skill(data_root, "p1", {"method": "m", "experiments": "e"})
    llm = FakeLLM([{"selected_resources": ["method", "made_up_section"]}])
    assert PurposeMatchingAgent(llm).select_resources("x", manifest) == ["method"]


def test_select_resources_falls_back_when_llm_picks_nothing(data_root):
    from src.purpose_agent import PurposeMatchingAgent

    manifest = write_skill(data_root, "p1", {"problem": "p", "method": "m", "results": "r"})
    llm = FakeLLM([{"selected_resources": []}])
    assert PurposeMatchingAgent(llm).select_resources("x", manifest) == ["problem", "method"]


def test_invalid_decision_becomes_partially_relevant(data_root):
    from src.purpose_agent import PurposeMatchingAgent

    write_skill(data_root, "p1", {"method": "the method text"})
    llm = FakeLLM([{"selected_resources": ["method"]}, {"decision": "maybe?"}])
    result = PurposeMatchingAgent(llm).judge_one("x", "p1")
    assert result["decision"] == "partially_relevant"
    assert result["selected_resources"] == ["method"]
    # The judge prompt received the loaded resource text.
    assert "the method text" in llm.calls[1][1]


def test_load_resources_only_reads_declared_resources(data_root):
    from src.skills import load_resources

    write_skill(data_root, "p1", {"method": "m"})
    assert load_resources("p1", ["method", "../manifest"]) == {"method": "m"}
