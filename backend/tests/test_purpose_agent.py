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


def test_select_prompt_uses_configured_resource_range(data_root, monkeypatch):
    from src import purpose_agent

    monkeypatch.setattr(purpose_agent, "MIN_RESOURCES", 1)
    monkeypatch.setattr(purpose_agent, "MAX_RESOURCES", 2)
    manifest = write_skill(data_root, "p1", {"method": "m"})
    llm = FakeLLM([{"selected_resources": ["method"]}])
    purpose_agent.PurposeMatchingAgent(llm).select_resources("x", manifest)
    system_prompt = llm.calls[0][0]
    assert "Prefer 1-2 resources." in system_prompt
    assert "{" + "max_resources}" not in system_prompt


def test_default_judge_prompt_defines_the_three_labels(data_root):
    from src import purpose_agent

    write_skill(data_root, "p1", {"method": "m"})
    llm = FakeLLM([{"selected_resources": ["method"]}, {"decision": "relevant"}])
    purpose_agent.PurposeMatchingAgent(llm).judge_one("x", "p1")
    judge_prompt = llm.calls[1][0]
    for label in ("- relevant:", "- partially_relevant:", "- not_relevant:"):
        assert label in judge_prompt


def test_every_prompt_version_file_loads():
    from src.purpose_agent import PROMPTS_DIR, load_prompt

    names = sorted(p.stem for p in PROMPTS_DIR.glob("*.txt"))
    assert names == ["purpose_judge_v1", "purpose_judge_v2", "purpose_select_v1"]
    assert all(load_prompt(n).strip() for n in names)
