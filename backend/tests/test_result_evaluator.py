"""Agent 4 evaluation: rules, guards around the model answer, and the HTTP endpoint.

The execution results and the dataset card are real files written by the Code
Runner and the Dataset Agent (tests/fixtures/agent4/README.md). No model is called.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from conftest import FakeLLM, write_skill

FIXTURES = Path(__file__).parent / "fixtures" / "agent4"
PAPER_FACT = {"type": "result", "label": None, "text": "Accuracy on IMDb is 91.3%.",
              "quote": "our model reaches 91.3% accuracy on IMDb"}


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def place_execution(data_root: Path, result: dict) -> dict:
    """Store a runner result where the runner stores it."""
    exec_dir = data_root / "executions" / result["run_id"] / result["execution_id"]
    exec_dir.mkdir(parents=True)
    (exec_dir / "result.json").write_text(json.dumps(result), encoding="utf-8")
    return result


def place_card(data_root: Path, result: dict, card: dict) -> None:
    """Copy a dataset card into the execution folder, as the runner does."""
    exec_dir = data_root / "executions" / result["run_id"] / result["execution_id"]
    (exec_dir / "dataset_card.json").write_text(json.dumps(card), encoding="utf-8")


def place_succeeded_run(data_root: Path, mode: str = "synthetic") -> dict:
    """The succeeded text-classification run with its dataset card, metadata and Paper Skill."""
    result = place_execution(data_root, fixture("result_succeeded"))
    place_card(data_root, result, {**fixture("dataset_card_synthetic"), "mode": mode})

    run_dir = data_root / "generated" / result["run_id"]
    run_dir.mkdir(parents=True)
    (run_dir / "_generation_metadata.json").write_text(json.dumps(
        {"run_id": result["run_id"], "paper_ids": ["paper1"],
         "experiment_purpose": "Reproduce the sentiment classifier"}), encoding="utf-8")

    write_skill(data_root, "paper1", {"results": "rendered text", "method": "m"})
    unit = {"unit_id": "u7", "path": ["5 Experiments", "5.2 Main results"], "match": "primary",
            "summary": "Main results table.", "facts": [PAPER_FACT]}
    (data_root / "skills" / "paper1" / "references" / "results.json").write_text(
        json.dumps({"tag": "results", "heading": "Results", "units": [unit]}), encoding="utf-8")
    return result


# ------------------------------------------------------------------ rules
@pytest.mark.parametrize("name, stage, in_summary", [
    ("result_failed", "run", "expected column 'label'"),
    ("result_timeout", "run", ""),
    ("result_install_failed", "install", "p2b-package-that-does-not-exist"),
    ("result_invalid_spec", "spec", ""),
])
def test_unsuccessful_execution_is_failed_without_a_model_call(data_root, name, stage, in_summary):
    from src.result_evaluator import evaluate_execution

    result = place_execution(data_root, fixture(name))
    llm = FakeLLM()
    report = evaluate_execution(result["run_id"], result["execution_id"], llm=llm)

    assert report["verdict"] == "failed" and report["needs_repair"] is True
    assert report["failed_stage"] == stage
    assert report["execution_status"] == result["status"]
    assert report["evaluated_by"] == "rules" and report["prompt_version"] is None
    assert report["suggestions"] and in_summary in report["error_summary"]
    assert llm.calls == []


def test_failed_run_tells_agent3_the_real_data_files(data_root):
    from src.result_evaluator import evaluate_execution

    succeeded = place_succeeded_run(data_root)
    crashed = {**succeeded, "execution_id": "20270101T000000-aaaaaa", "status": "failed",
               "metrics_raw": None, "error_summary": "KeyError: 'sentence'"}
    place_execution(data_root, crashed)
    place_card(data_root, crashed, fixture("dataset_card_synthetic"))
    report = evaluate_execution(crashed["run_id"], crashed["execution_id"], llm=FakeLLM())

    assert report["dataset"]["files"][0] == {"path": "train.csv", "format": "csv", "split": "train",
                                             "rows": 500, "columns": ["text", "label"]}
    assert "train.csv with columns ['text', 'label']" in report["suggestions"][-1]


def test_runner_error_is_inconclusive_and_does_not_ask_for_a_repair(data_root):
    from src.result_evaluator import evaluate_execution

    result = place_execution(data_root, {**fixture("result_failed"), "status": "error",
                                         "message": "disk full"})
    report = evaluate_execution(result["run_id"], llm=FakeLLM())

    assert report["verdict"] == "inconclusive" and report["needs_repair"] is False
    assert report["failed_stage"] == "runner" and report["suggestions"] == []


def test_success_without_metrics_is_suspicious(data_root):
    from src.result_evaluator import evaluate_execution

    result = place_execution(data_root, fixture("result_no_metrics"))
    llm = FakeLLM()
    report = evaluate_execution(result["run_id"], llm=llm)

    assert report["verdict"] == "suspicious" and report["needs_repair"] is True
    assert "metrics.json was not written" in report["reason"]
    assert "metrics.json" in report["suggestions"][0]
    assert llm.calls == []


@pytest.mark.parametrize("declared, verdict", [(False, "ok"), (True, "suspicious"), (None, "suspicious")])
def test_missing_metrics_are_fine_only_when_agent3_declared_none(data_root, declared, verdict):
    """Agent 3 writes metrics_expected into the generation metadata of every codebase."""
    from src.result_evaluator import evaluate_execution

    result = place_execution(data_root, fixture("result_no_metrics"))
    run_dir = data_root / "generated" / result["run_id"]
    run_dir.mkdir(parents=True)
    metadata = {} if declared is None else {"metrics_expected": declared}
    (run_dir / "_generation_metadata.json").write_text(json.dumps(metadata), encoding="utf-8")
    llm = FakeLLM()
    report = evaluate_execution(result["run_id"], llm=llm)

    assert report["verdict"] == verdict
    assert report["needs_repair"] is (verdict == "suspicious")
    assert report["metrics_expected"] is declared
    assert report["evaluated_by"] == "rules" and llm.calls == []


def test_nan_metric_is_suspicious(data_root):
    from src.result_evaluator import evaluate_execution

    result = fixture("result_succeeded")
    result["metrics_raw"] = {"accuracy": 0.9, "loss": math.nan}
    place_execution(data_root, result)
    llm = FakeLLM()
    report = evaluate_execution(result["run_id"], llm=llm)

    assert report["verdict"] == "suspicious"
    assert report["invalid_metrics"] == ["loss"] and report["metrics"] == {"accuracy": 0.9}
    assert llm.calls == []


def test_rule_decisions_need_no_model_client(data_root, monkeypatch):
    from src import result_evaluator

    def no_credentials():
        raise RuntimeError("no credentials")

    monkeypatch.setattr(result_evaluator, "LLMClient", no_credentials)
    result = place_execution(data_root, fixture("result_failed"))
    assert result_evaluator.evaluate_execution(result["run_id"])["verdict"] == "failed"


def test_numeric_metrics_flattens_and_separates_unusable_values():
    from src.result_evaluator import numeric_metrics

    raw = {"accuracy": 0.9, "n": 500, "ok": True, "name": "run", "curve": [1, 2],
           "val": {"loss": 0.3, "f1": math.inf}, "auc": None}
    assert numeric_metrics(raw) == ({"accuracy": 0.9, "n": 500, "val.loss": 0.3}, ["val.f1", "auc"])
    assert numeric_metrics([0.9]) == ({}, [])


def test_baseline_comes_from_the_test_split_label_counts():
    from src.result_evaluator import trivial_baseline

    card = fixture("dataset_card_synthetic")  # test.csv: 247 of class 0, 253 of class 1
    assert trivial_baseline(card) == {
        "file": "test.csv", "split": "test", "label": "label", "kind": "classes",
        "n_classes": 2, "majority_accuracy": 0.506, "chance_accuracy": 0.5}

    numeric = {"files": [{"path": "train.csv", "split": "train",
                          "label_stats": {"y": {"kind": "numeric", "mean": 2.0, "variance": 4.0}}}]}
    assert trivial_baseline(numeric)["mse_of_predicting_mean"] == 4.0
    assert trivial_baseline(None) is None and trivial_baseline({"files": []}) is None


@pytest.mark.parametrize("mode, expected", [
    ("paper_dataset_subset", "same_dataset_subset"),
    ("substitute_dataset", "substitute_dataset"),
    ("synthetic", "not_comparable"),
    ("none", "unknown"),
])
def test_comparability_follows_the_dataset_mode(mode, expected):
    from src.result_evaluator import comparability

    assert comparability({"mode": mode}) == expected
    assert comparability(None) == "unknown"


# ------------------------------------------------------------------ model call and its guards
def test_plausible_run_is_ok_and_cites_only_real_paper_facts(data_root):
    from src.result_evaluator import PROMPT_VERSION, evaluate_execution

    result = place_succeeded_run(data_root)
    fact_id = "paper1:results:u7:0"
    llm = FakeLLM([{
        "verdict": "ok", "reason": "Well above the 0.506 baseline.",
        "suggestions": ["not needed for an ok verdict"],
        "paper_reported": [{"fact_id": fact_id, "metric": "accuracy", "value": "91.3%"},
                           {"fact_id": "paper1:results:u99:0", "metric": "accuracy", "value": "99%"},
                           {"fact_id": fact_id, "metric": "accuracy", "value": "91.3%"}],
    }])
    report = evaluate_execution(result["run_id"], llm=llm)

    assert report["verdict"] == "ok" and report["needs_repair"] is False
    assert report["suggestions"] == []
    assert report["metrics"] == {"accuracy": 0.9, "n_test": 500}
    assert report["comparability"] == "not_comparable"
    assert report["evaluated_by"] == "llm" and report["prompt_version"] == PROMPT_VERSION
    assert report["code_sha256"] == result["code_sha256"]
    # The invented fact id and the duplicate are dropped; the real one carries the paper's quote.
    assert report["paper_reported"] == [{
        "fact_id": fact_id, "metric": "accuracy", "value": "91.3%", "paper_id": "paper1",
        "resource": "results", "section": "5 Experiments > 5.2 Main results",
        "text": PAPER_FACT["text"], "quote": PAPER_FACT["quote"]}]

    assert len(llm.calls) == 1
    sent = json.loads(llm.calls[0][1])
    assert sent["experiment_purpose"] == "Reproduce the sentiment classifier"
    assert sent["metrics"]["accuracy"] == 0.9
    assert sent["baseline"]["majority_accuracy"] == 0.506
    assert sent["comparability"] == "not_comparable"
    assert sent["dataset"]["mode"] == "synthetic"
    assert "accuracy=0.900" in sent["execution"]["output_tail"]
    assert sent["paper"][0]["sections"][0]["facts"] == [
        {"id": fact_id, "type": "result", "text": PAPER_FACT["text"]}]
    assert PAPER_FACT["quote"] not in llm.calls[0][1]  # the model cites ids; quotes are attached by code

    saved = data_root / "evaluations" / result["run_id"] / f"{result['execution_id']}.json"
    assert json.loads(saved.read_text(encoding="utf-8")) == report
    assert not (data_root / "generated" / result["run_id"] / "_evaluation.json").exists()


def test_suspicious_verdict_keeps_clean_suggestions(data_root):
    from src.result_evaluator import MAX_SUGGESTIONS, evaluate_execution

    result = place_succeeded_run(data_root)
    llm = FakeLLM([{"verdict": "suspicious", "reason": "  At chance level.  ",
                    "suggestions": ["Check the label column.", "", 7, "  Check the loss.  "] + ["x"] * 9,
                    "paper_reported": "not a list of objects"}])
    report = evaluate_execution(result["run_id"], llm=llm)

    assert report["verdict"] == "suspicious" and report["needs_repair"] is True
    assert report["reason"] == "At chance level."
    assert report["suggestions"][:2] == ["Check the label column.", "Check the loss."]
    assert len(report["suggestions"]) == MAX_SUGGESTIONS
    assert report["paper_reported"] == []


def test_unreadable_model_verdict_is_not_a_pass(data_root):
    from src.result_evaluator import evaluate_execution

    result = place_succeeded_run(data_root)
    report = evaluate_execution(result["run_id"], llm=FakeLLM([{"verdict": "looks fine"}]))
    assert report["verdict"] == "suspicious" and report["reason"] == ""


def test_missing_paper_skill_and_dataset_card_do_not_stop_the_evaluation(data_root):
    from src.result_evaluator import evaluate_execution

    result = place_execution(data_root, fixture("result_succeeded"))  # no dataset card
    run_dir = data_root / "generated" / result["run_id"]
    run_dir.mkdir(parents=True)
    (run_dir / "_generation_metadata.json").write_text(  # names a Paper Skill that is not on disk
        json.dumps({"paper_ids": ["ghost"]}), encoding="utf-8")
    llm = FakeLLM([{"verdict": "ok", "reason": "Plausible."}])
    report = evaluate_execution(result["run_id"], llm=llm)

    assert report["verdict"] == "ok"
    assert report["dataset"] is None and report["baseline"] is None
    assert report["comparability"] == "unknown"
    assert json.loads(llm.calls[0][1])["paper"] == []


def test_prompt_file_defines_both_verdicts():
    from src.result_evaluator import PROMPT_VERSION, PROMPTS_DIR

    prompt = (PROMPTS_DIR / f"{PROMPT_VERSION}.txt").read_text(encoding="utf-8")
    for needle in ("- ok:", "- suspicious:", "fact_id", "not_comparable"):
        assert needle in prompt


# ------------------------------------------------------------------ which execution
def test_newest_execution_is_used_when_no_id_is_given(data_root):
    from src.result_evaluator import evaluate_execution

    old = place_execution(data_root, fixture("result_failed"))
    new = place_execution(data_root, {**fixture("result_invalid_spec"), "run_id": old["run_id"],
                                      "execution_id": "20270101T000000-aaaaaa"})
    assert evaluate_execution(old["run_id"])["execution_id"] == new["execution_id"]
    assert evaluate_execution(old["run_id"], old["execution_id"])["execution_status"] == "failed"


def test_unknown_unfinished_and_unsafe_executions(data_root):
    from src.result_evaluator import ExecutionNotFinished, evaluate_execution

    with pytest.raises(FileNotFoundError):
        evaluate_execution("nope")
    running = data_root / "executions" / "run1" / "20270101T000000-bbbbbb"
    running.mkdir(parents=True)
    (running / "status.json").write_text(json.dumps({"status": "running"}), encoding="utf-8")
    with pytest.raises(ExecutionNotFinished):
        evaluate_execution("run1")
    with pytest.raises(FileNotFoundError):
        evaluate_execution("run1", "20270101T000000-cccccc")
    with pytest.raises(ValueError):
        evaluate_execution("run1", "../../skills")


# ------------------------------------------------------------------ HTTP endpoint
def test_post_evaluations_returns_the_report(client, data_root):
    result = place_execution(data_root, fixture("result_failed"))
    r = client.post("/evaluations", json={"run_id": result["run_id"]})
    assert r.status_code == 200
    assert r.json()["verdict"] == "failed" and r.json()["execution_id"] == result["execution_id"]


def test_post_evaluations_error_codes(client, data_root, monkeypatch):
    from src import result_evaluator

    assert client.post("/evaluations", json={"run_id": "nope"}).status_code == 404
    assert client.post("/evaluations", json={"run_id": "../skills"}).status_code == 422
    assert client.post("/evaluations", json={"run_id": "a", "execution_id": "b/c"}).status_code == 422
    assert client.post("/evaluations", json={}).status_code == 422

    running = data_root / "executions" / "run1" / "20270101T000000-bbbbbb"
    running.mkdir(parents=True)
    (running / "status.json").write_text(json.dumps({"status": "installing"}), encoding="utf-8")
    assert client.post("/evaluations", json={"run_id": "run1"}).status_code == 409

    def broken_llm():
        raise RuntimeError("no credentials")

    monkeypatch.setattr(result_evaluator, "LLMClient", broken_llm)
    result = place_execution(data_root, fixture("result_succeeded"))
    r = client.post("/evaluations", json={"run_id": result["run_id"]})
    assert r.status_code == 500 and "Evaluation failed" in r.json()["detail"]


# ------------------------------------------------------------------ dataset card of a revised run
def test_revised_run_reads_the_card_from_its_execution_folder(data_root):
    """A revision has a new run_id; its dataset stays under the first run of the experiment."""
    from src.result_evaluator import evaluate_execution

    card = fixture("dataset_card_synthetic")  # belongs to the first run, "text_clf"
    revised = place_execution(data_root, {**fixture("result_failed"), "run_id": "revised1",
                                          "dataset_id": card["dataset_id"]})
    place_card(data_root, revised, card)
    report = evaluate_execution("revised1", llm=FakeLLM())

    assert not (data_root / "datasets" / "revised1").exists()
    assert report["dataset"]["dataset_id"] == card["dataset_id"]
    assert report["comparability"] == "not_comparable"
    assert report["baseline"]["majority_accuracy"] == 0.506
    assert "train.csv with columns ['text', 'label']" in report["suggestions"][-1]


def test_card_falls_back_to_the_dataset_folder_for_older_executions(data_root):
    """Executions from before the runner copied the card still find it under datasets/."""
    from src.result_evaluator import load_dataset_card

    card = fixture("dataset_card_synthetic")
    card_dir = data_root / "datasets" / card["run_id"] / card["dataset_id"]
    card_dir.mkdir(parents=True)
    (card_dir / "dataset_card.json").write_text(json.dumps(card), encoding="utf-8")

    assert load_dataset_card(card["run_id"], "20270101T000000-aaaaaa", card["dataset_id"]) == card
    assert load_dataset_card(card["run_id"], "20270101T000000-aaaaaa", None) is None
    assert load_dataset_card(card["run_id"], "20270101T000000-aaaaaa", "../x") is None
