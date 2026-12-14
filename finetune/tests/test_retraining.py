"""Retraining workflow: quality gate, new-data selection, candidate record, labels guard.

No cloud calls: GCS is replaced by dicts and fakes.

    uv run --with pytest pytest tests/test_retraining.py
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import evaluate_step  # noqa: E402
import gate  # noqa: E402
import model_registry as mr  # noqa: E402
import retrain_data as rd  # noqa: E402

REPO = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------- gate
def v1_like():
    """The v1 test-set results (docs/hezi_test_evaluation_results.json), in the two file shapes."""
    summary = {
        "all_attempts": {"base": {"success_rate": 0.984}, "tuned": {"success_rate": 1.0}},
        "paired_successes": {
            "base": {"fact_quote_valid_rate": 0.806, "teacher_tag_f1_micro": 0.457},
            "tuned": {"fact_quote_valid_rate": 0.795, "teacher_tag_f1_micro": 0.514},
        },
    }
    judge = {
        "all_candidates": {"base": {"judge_errors": 0}, "tuned": {"judge_errors": 0}},
        "paired_successes": {
            "base": {"summary_faithfulness_mean": 4.867, "key_detail_coverage_mean": 3.817, "fact_support_rate": 0.994},
            "tuned": {"summary_faithfulness_mean": 4.883, "key_detail_coverage_mean": 3.967, "fact_support_rate": 0.968},
        },
    }
    return summary, judge


def failed(result):
    return {c["check"] for c in result["checks"] if not c["passed"]}


def test_gate_passes_v1():
    result = gate.check(*v1_like())
    assert result["passed"], failed(result)


def test_gate_passes_v1_on_saved_results():
    saved = json.loads((REPO / "docs/hezi_test_evaluation_results.json").read_text())
    result = gate.check(saved, saved["judge"])  # merged file: deterministic metrics under "deterministic"
    assert result["passed"], failed(result)


def test_gate_blocks_override_for_demo():
    result = gate.check(*v1_like(), overrides={"summary_faithfulness_mean": 4.95})
    assert not result["passed"] and failed(result) == {"summary_faithfulness_mean"}


def test_gate_compares_with_base_of_same_run():
    summary, judge = v1_like()
    judge["paired_successes"]["tuned"]["key_detail_coverage_mean"] = 3.80  # below base 3.817
    assert failed(gate.check(summary, judge)) == {"key_detail_coverage_mean"}


def test_gate_fails_absolute_thresholds():
    summary, judge = v1_like()
    summary["all_attempts"]["tuned"]["success_rate"] = 0.90
    judge["paired_successes"]["tuned"]["fact_support_rate"] = 0.90
    judge["all_candidates"]["tuned"]["judge_errors"] = 2
    assert failed(gate.check(summary, judge)) == {"success_rate", "fact_support_rate", "judge_errors"}


def test_gate_missing_values_fail():
    summary, _ = v1_like()
    result = gate.check(summary, None)  # no judge_summary.json
    assert not result["passed"]
    assert {"fact_support_rate", "summary_faithfulness_mean", "judge_errors"} <= failed(result)


def test_gate_rejects_unknown_override():
    with pytest.raises(ValueError):
        gate.check(*v1_like(), overrides={"no_such_check": 1})


def test_parse_overrides():
    assert gate.parse_overrides(["", "summary_faithfulness_mean=4.95"]) == {"summary_faithfulness_mean": 4.95}
    assert gate.parse_overrides(['{"success_rate": 0.99}']) == {"success_rate": 0.99}


def test_gate_cli_writes_decision(tmp_path):
    summary, judge = v1_like()
    (tmp_path / "summary.json").write_text(json.dumps(summary))
    (tmp_path / "judge_summary.json").write_text(json.dumps(judge))
    rc = gate.main(["--evaluation", str(tmp_path), "--out", str(tmp_path / "gate.json"),
                    "--override", "summary_faithfulness_mean=4.95", "--passed-output", str(tmp_path / "passed")])
    assert rc == 0  # a blocked model is a decision, not an error
    assert (tmp_path / "passed").read_text() == "false"
    assert json.loads((tmp_path / "gate.json").read_text())["passed"] is False


def test_gate_cli_without_summary(tmp_path):
    assert gate.main(["--evaluation", str(tmp_path)]) == 2


# ---------------------------------------------------------------- new data
PAPERS_CSV = (
    "arxiv_id,title,arxiv_title,sha256,split\n"
    "1802.09477,Addressing Function Approximation Error in Actor-Critic Methods,"
    "Addressing Function Approximation Error in Actor-Critic Methods,429a584222ffc9c3,train\n"
    "2011.10566,Exploring Simple Siamese Representation Learning,"
    "Exploring Simple Siamese Representation Learning,aaaaaaaaaaaa0000,test\n"
)


def upload(pid, created, title):
    return {"paper_id": pid, "created": created, "title": title}


def test_select_new_filters_old_known_failed_and_duplicates():
    hashes, titles = rd.base_papers(PAPERS_CSV)
    uploads = [
        upload("070b55561e7c", "2026-11-10T16:55:18+00:00", "A Minimalist Approach to Offline RL"),
        upload("429a584222ff", "2026-12-02T02:05:57+00:00", "Addressing Function Approximation Error ..."),  # same PDF
        upload("0000000000aa", "2026-12-03T00:00:00+00:00", "Exploring simple Siamese representation learning"),  # test
        upload("0000000000bb", "2026-11-01T00:00:00+00:00", "Before the cutoff"),
        upload("0000000000cc", "2026-12-04T00:00:00+00:00", None),  # processing failed: no manifest
        upload("0000000000dd", "2026-12-05T00:00:00+00:00", "A minimalist approach to offline RL"),  # re-upload
        upload("0000000000ee", "2026-12-06T00:00:00+00:00", "Adam: A Method for Stochastic Optimization"),
    ]
    new = rd.select_new(uploads, "2026-11-09T04:42:00+00:00", hashes, titles)
    assert [p["paper_id"] for p in new] == ["070b55561e7c", "0000000000ee"]


def test_select_new_respects_exclude():
    new = rd.select_new([upload("0000000000ee", "2026-12-06T00:00:00+00:00", "Adam")],
                        "2026-11-09T00:00:00+00:00", set(), set(), exclude={"0000000000ee"})
    assert new == []


def test_merged_split_adds_train_only():
    doc = {"seed": 215, "split": {"a": "train", "b": "val", "c": "test"}}
    merged = rd.merged_split(doc, ["c", "n1", "n2"])
    assert merged["split"] == {"a": "train", "b": "val", "c": "test", "n1": "train", "n2": "train"}
    assert merged["added_train"] == ["n1", "n2"]
    assert doc["split"] == {"a": "train", "b": "val", "c": "test"}  # base split unchanged


def test_check_counts_and_respects_pending_candidate(monkeypatch):
    record = mr.initial_record()
    monkeypatch.setattr(rd, "registry_state", lambda uri: record)
    monkeypatch.setattr(rd, "list_uploads", lambda: [])
    monkeypatch.setattr(rd, "find_new", lambda rec, ups: [{"title": f"p{i}"} for i in range(3)])
    assert rd.check(3, "gs://x")["should_retrain"] is True
    assert rd.check(4, "gs://x")["should_retrain"] is False
    record["candidate"] = {"endpoint": "e2"}
    out = rd.check(3, "gs://x")
    assert out["candidate_pending"] and not out["should_retrain"]


# ---------------------------------------------------------------- candidate record
def test_with_candidate_sets_and_refuses_second():
    rec = mr.with_candidate(mr.initial_record(), {"endpoint": "projects/p/locations/us/endpoints/2"})
    assert rec["candidate"]["endpoint"].endswith("/2") and rec["candidate"]["created_at"]
    with pytest.raises(mr.RegistryConflict):
        mr.with_candidate(rec, {"endpoint": "projects/p/locations/us/endpoints/3"})


def test_with_candidate_refuses_production():
    with pytest.raises(mr.RegistryConflict):
        mr.with_candidate(mr.initial_record(), {"endpoint": mr.V1_PRODUCTION["endpoint"]})


def test_initial_record_matches_serving_endpoint():
    from agent1.run import TUNED_ENDPOINT
    assert mr.initial_record()["production"]["endpoint"] == TUNED_ENDPOINT


def test_candidate_from_round_and_tune_result():
    cand = mr.candidate_from(
        {"endpoint": "e", "job_name": "j", "tuned_model": "m"},
        {"trained_until": "t", "dataset_uri": "d", "outline_version": "outline_v2", "unit_version": "unit_v1",
         "new_papers": [{"paper_id": "p1"}, {"paper_id": "p2"}]},
        "gs://eval", "gs://eval/gate.json")
    assert cand["new_papers"] == ["p1", "p2"] and cand["tuning_job"] == "j" and cand["gate"].endswith("gate.json")


def test_json_arg_inline_or_file(tmp_path):
    (tmp_path / "r.json").write_text('{"a": 1}')
    assert mr.json_arg('{"a": 1}') == mr.json_arg(str(tmp_path / "r.json")) == {"a": 1}


# ---------------------------------------------------------------- evaluation step and labels guard
def test_tuned_model_from_result():
    ok = json.dumps({"state": "JOB_STATE_SUCCEEDED", "endpoint": "projects/p/locations/us/endpoints/9"})
    assert evaluate_step.tuned_model_from(ok).endswith("/9")
    with pytest.raises(SystemExit):
        evaluate_step.tuned_model_from(json.dumps({"state": "JOB_STATE_FAILED", "endpoint": None}))


def test_run_name_uses_endpoint_id():
    assert evaluate_step.run_name("projects/p/locations/us/endpoints/123").endswith("-123")


def test_retrain_labels_refuses_finetune_v1():
    import retrain_labels
    with pytest.raises(SystemExit):
        retrain_labels.label("gs://paper2baseline-data-2026/datasets/finetune-v1", "outline_v2")
