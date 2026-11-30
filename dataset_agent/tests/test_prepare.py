"""Tests for preparing a whole dataset: files, card, reuse and fallbacks."""
from __future__ import annotations

import dataclasses
import json

import pandas as pd
import pytest
from conftest import HUB_PLAN, TEXT_REQUIREMENT, FakeLLM, no_llm

from src.config import get_settings
from src.prepare import latest_card, prepare


def _folder(data_root, card):
    return data_root / "datasets" / card.run_id / card.dataset_id


def test_synthetic_dataset_with_explicit_requirement(data_root, run_dir):
    card = prepare("text_clf", llm_factory=no_llm, requirement=TEXT_REQUIREMENT, synthetic_only=True)

    assert card.mode == "synthetic" and card.source == "generated" and card.seed == 0
    assert [(f.path, f.rows, f.columns) for f in card.files] == [
        ("train.csv", 60, ["text", "label"]), ("test.csv", 60, ["text", "label"])]
    assert sum(card.files[0].label_stats["label"]["counts"].values()) == 60
    assert card.requirement.source == "request"

    folder = _folder(data_root, card)
    assert sorted(p.name for p in folder.iterdir()) == ["dataset_card.json", "test.csv", "train.csv"]
    assert list(pd.read_csv(folder / "train.csv").columns) == ["text", "label"]
    assert json.loads((folder / "dataset_card.json").read_text())["schema_version"] == "dataset_card_v1"
    assert not list((data_root / "datasets" / "text_clf").glob(".*"))  # no half-built folder left


def test_existing_dataset_is_reused_unless_forced(data_root, run_dir):
    first = prepare("text_clf", llm_factory=no_llm, requirement=TEXT_REQUIREMENT, synthetic_only=True)
    again = prepare("text_clf", llm_factory=no_llm)
    forced = prepare("text_clf", llm_factory=no_llm, requirement=TEXT_REQUIREMENT, synthetic_only=True, force=True)

    assert again.dataset_id == first.dataset_id
    assert forced.dataset_id != first.dataset_id
    assert latest_card(get_settings(), "text_clf")["dataset_id"] == max(first.dataset_id, forced.dataset_id)


def test_hub_dataset_is_inferred_planned_and_mapped(data_root, run_dir, hub):
    llm = FakeLLM([TEXT_REQUIREMENT, HUB_PLAN])
    card = prepare("text_clf", llm_factory=lambda: llm)

    assert len(llm.calls) == 2
    assert card.mode == "paper_dataset_subset" and card.source == "huggingface:stanfordnlp/imdb"
    assert card.column_mapping == {"review": "text", "sentiment": "label"} and card.seed is None
    assert card.requirement.source == "inferred"
    assert [f.rows for f in card.files] == [40, 40]  # DATASET_MAX_ROWS
    assert [c[2] for c in hub["calls"]] == ["train", "test"]
    train = pd.read_csv(_folder(data_root, card) / "train.csv")
    assert list(train.columns) == ["text", "label"] and train["text"][0] == "good film 0"


def test_substitute_dataset_mode(data_root, run_dir, hub):
    llm = FakeLLM([{**HUB_PLAN, "is_paper_dataset": False}])
    card = prepare("text_clf", llm_factory=lambda: llm, requirement=TEXT_REQUIREMENT)
    assert card.mode == "substitute_dataset"


def test_fetch_failure_falls_back_to_generated_data(data_root, run_dir, hub):
    hub["rows"] = [{"unrelated": 1}]
    card = prepare("text_clf", llm_factory=lambda: FakeLLM([HUB_PLAN]), requirement=TEXT_REQUIREMENT)

    assert card.mode == "synthetic" and card.repo_id == "" and card.column_mapping == {}
    assert any("fetch failed, generated instead" in note and "unrelated" in note for note in card.notes)
    assert [f.rows for f in card.files] == [60, 60]


def test_unknown_repo_falls_back_before_any_download(data_root, run_dir, hub):
    hub["exists"] = False
    card = prepare("text_clf", llm_factory=lambda: FakeLLM([HUB_PLAN]), requirement=TEXT_REQUIREMENT)
    assert card.mode == "synthetic" and hub["calls"] == []
    assert "not found on the Hub" in card.notes[0]


def test_size_cap_reduces_rows(data_root, run_dir, monkeypatch):
    monkeypatch.setenv("DATASET_SYNTHETIC_ROWS", "400")
    small = dataclasses.replace(get_settings(), max_bytes=8000)
    card = prepare("text_clf", settings=small, llm_factory=no_llm, requirement=TEXT_REQUIREMENT, synthetic_only=True)
    assert all(f.rows < 400 for f in card.files)
    assert sum(f.bytes for f in card.files) <= 8000
    assert any("reduced to" in note for note in card.notes)


def test_program_that_needs_no_data_gets_a_card_only(data_root, run_dir):
    card = prepare("text_clf", llm_factory=no_llm, requirement={"needs_data": False})
    assert card.mode == "none" and card.files == []
    assert [p.name for p in _folder(data_root, card).iterdir()] == ["dataset_card.json"]


def test_unknown_run_and_bad_run_id(data_root):
    with pytest.raises(FileNotFoundError):
        prepare("missing", llm_factory=no_llm)
    with pytest.raises(ValueError):
        prepare("../x", llm_factory=no_llm)
    assert latest_card(get_settings(), "missing") is None


def test_failure_leaves_no_partial_dataset(data_root, run_dir):
    image_in_csv = {"files": [{"path": "x.csv", "columns": [{"name": "img", "type": "image"}]}]}
    with pytest.raises(ValueError):
        prepare("text_clf", llm_factory=no_llm, requirement=image_in_csv)
    assert list((data_root / "datasets" / "text_clf").iterdir()) == []


def test_single_class_sample_is_flagged_in_the_card(data_root, run_dir, hub):
    hub["rows"] = [{"review": "fine", "sentiment": 1} for _ in range(50)]
    card = prepare("text_clf", llm_factory=lambda: FakeLLM([HUB_PLAN]), requirement=TEXT_REQUIREMENT)
    assert "train.csv: label 'label' has a single class in this sample" in card.notes
