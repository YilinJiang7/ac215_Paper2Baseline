"""Unit tests for choosing the data source."""
from __future__ import annotations

import json

import pytest
from conftest import HUB_PLAN, TEXT_REQUIREMENT, FakeLLM, no_llm

from src.card import DataRequirement
from src.config import get_settings
from src.resolve import make_plan, paper_dataset_text

NEED = DataRequirement.model_validate(TEXT_REQUIREMENT)


def _plan(answer, exists=True, need=NEED):
    llm = FakeLLM([answer])
    return make_plan(need, "paper text", lambda: llm,
                     canonical=lambda repo_id: f"stanfordnlp/{repo_id.split('/')[-1]}" if exists else None), llm


def test_valid_hub_plan_is_kept_and_model_sees_requirement_and_paper():
    plan, llm = _plan(HUB_PLAN)
    assert plan.mode == "huggingface" and plan.repo_id == "stanfordnlp/imdb" and plan.is_paper_dataset
    user = json.loads(llm.calls[0][1])
    assert user["paper_datasets"] == "paper text"
    assert user["data_requirement"]["files"][0]["path"] == "train.csv"


def test_unknown_repo_becomes_synthetic():
    plan, _ = _plan(HUB_PLAN, exists=False)
    assert plan.mode == "synthetic" and "not found" in plan.reason


@pytest.mark.parametrize("answer, reason", [
    ({**HUB_PLAN, "repo_id": ""}, "not found"),
    ({**HUB_PLAN, "splits": {"train.csv": "train"}}, "no split for test.csv"),
    ({"mode": "download-it"}, "not valid"),
    ({"mode": "none"}, "expects files"),
    (RuntimeError("no credentials"), "could not be reached"),
])
def test_doubtful_plans_become_synthetic(answer, reason):
    plan, _ = _plan(answer)
    assert plan.mode == "synthetic" and reason in plan.reason


def test_model_may_choose_synthetic():
    plan, _ = _plan({"mode": "synthetic", "reason": "private clinical data"})
    assert plan.mode == "synthetic" and plan.reason == "private clinical data"


def test_no_data_needed_and_image_data_skip_the_model():
    assert make_plan(DataRequirement(needs_data=False), "", no_llm).mode == "none"
    assert make_plan(DataRequirement(files=[]), "", no_llm).mode == "none"
    images = DataRequirement.model_validate({"files": [{"path": "train.npz", "format": "npz", "columns": [
        {"name": "X", "type": "image"}, {"name": "y", "type": "int", "role": "label"}]}]})
    assert make_plan(images, "", no_llm).mode == "synthetic"


def test_paper_dataset_text_reads_skill_resources(data_root):
    refs = data_root / "skills" / "paper1" / "references"
    refs.mkdir(parents=True)
    (refs / "data.md").write_text("Trained on IMDb.")
    (refs / "method.md").write_text("not about data")
    text = paper_dataset_text(get_settings(), ["paper1", "missing", "../etc", 7])
    assert "[paper1/data]\nTrained on IMDb." in text and "not about data" not in text
    assert paper_dataset_text(get_settings(), []) == ""


def test_short_repo_name_is_replaced_by_the_full_id():
    plan, _ = _plan({**HUB_PLAN, "repo_id": "imdb"})
    assert plan.repo_id == "stanfordnlp/imdb"


def test_label_without_class_names_is_integer():
    from src.card import FileSpec
    from src.synth import generate

    frame = generate(FileSpec.model_validate({"path": "t.csv", "columns": [
        {"name": "text", "type": "text"}, {"name": "label", "type": "category", "role": "label"}]}), 50, 0)
    assert set(frame["label"]) == {0, 1}
