import copy
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import shadow_deployment as shadow  # noqa: E402


def scores(faithfulness=40, coverage=40, supported=18, succeeded=10):
    return {"attempted": 10, "succeeded": succeeded, "judged": 10,
            "faithfulness": faithfulness, "coverage": coverage, "facts": 20, "supported": supported}


@pytest.mark.parametrize(("candidate", "passed"), [
    (scores(faithfulness=42), True),
    (scores(coverage=42), True),
    (scores(supported=19), True),
    (scores(faithfulness=42, supported=17), False),
    (scores(faithfulness=41, coverage=41), False),
    (scores(), False),
])
def test_any_improvement_requires_no_regressions(candidate, passed):
    papers = [{"production": scores(), "candidate": candidate}] * 10
    assert shadow.compare(papers)["passed"] is passed


def test_success_can_trigger_promotion_and_undefined_quality_blocks_it():
    paper = {"production": scores(succeeded=9), "candidate": scores()}
    assert shadow.compare([paper])["passed"]
    paper["candidate"]["facts"] = 0
    assert not shadow.compare([paper])["passed"]


@pytest.mark.parametrize("passes", [True, False])
def test_run_resumes_and_applies_decision(monkeypatch, passes):
    record = {"production": {"endpoint": "old"},
              "candidate": {"endpoint": "new", "created_at": "2026-12-13T00:00:00+00:00"},
              "history": []}
    stored = (record, 1)
    scored, deployed, reports = [], [], []
    uploads = [
        {"paper_id": str(i), "title": f"Paper {i}", "created": f"2026-12-13T{i + 1:02d}:00:00+00:00"}
        for i in range(10)
    ]

    def save(record, generation, registry):
        nonlocal stored
        assert generation == stored[1]
        stored = (copy.deepcopy(record), generation + 1)
        return stored[1]

    def evaluate(paper_id, models):
        scored.append(paper_id)
        assert models == {"production": "old", "candidate": "new"}
        return {"production": scores(), "candidate": scores(faithfulness=42 if passes else 40)}

    monkeypatch.setattr(shadow, "load", lambda uri: copy.deepcopy(stored))
    monkeypatch.setattr(shadow, "save", save)
    monkeypatch.setattr(shadow, "evaluate_paper", evaluate)
    monkeypatch.setattr(shadow, "deploy", lambda *args: deployed.append(args))
    monkeypatch.setattr(shadow, "save_report", lambda uri, report: reports.append((uri, report)))
    monkeypatch.setattr(shadow, "list_uploads", lambda: uploads[:9])
    assert shadow.run("registry", "ns", apply=False)["status"] == "waiting"
    monkeypatch.setattr(shadow, "list_uploads", lambda: uploads)
    assert shadow.run("registry", "ns", apply=False)["passed"] is passes
    assert not deployed
    result = shadow.run("registry", "ns", apply=True)
    assert result["status"] == ("promoted" if passes else "rejected")
    assert reports[0] == reports[1]
    assert result["report_uri"] == reports[0][0]
    assert reports[0][1]["passed"] is passes
    assert len(scored) == 10
    assert bool(deployed) is passes
    assert stored[0]["production"]["endpoint"] == ("new" if passes else "old")
    assert stored[0]["candidate"] is None


def test_rollout_failure_restores_previous_model(monkeypatch):
    changes, rollouts = [], []

    def rollout(namespace, run_id):
        rollouts.append(run_id)
        if run_id == "run":
            raise subprocess.CalledProcessError(1, "kubectl")

    monkeypatch.setattr(shadow, "set_approved_model", lambda *args: changes.append(args))
    monkeypatch.setattr(shadow, "rollout", rollout)
    with pytest.raises(subprocess.CalledProcessError):
        shadow.deploy("ns", "old", "new", "run")
    assert changes == [("ns", "old", "new"), ("ns", "new", "old")]
    assert rollouts == ["run", "run-rollback"]


def test_rejected_candidate_does_not_retrigger_training_on_same_batch(monkeypatch):
    import retrain_data

    record = {
        "production": {"trained_until": "2026-12-01T00:00:00+00:00"},
        "candidate": None,
        "history": [{"status": "rejected", "trained_until": "2026-12-03T00:00:00+00:00"}],
    }
    papers = [
        {"title": "Already used", "created": "2026-12-03T00:00:00+00:00"},
        {"title": "Fresh upload", "created": "2026-12-04T00:00:00+00:00"},
    ]
    monkeypatch.setattr(retrain_data, "registry_state", lambda uri: record)
    monkeypatch.setattr(retrain_data, "list_uploads", lambda: [])
    monkeypatch.setattr(retrain_data, "find_new", lambda rec, uploads: papers)
    status = retrain_data.check(2, "registry")
    assert status["papers"] == ["Fresh upload"]
    assert not status["should_retrain"]
