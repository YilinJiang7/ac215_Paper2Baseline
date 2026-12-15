"""Exercise the Agent 3/4 handoff with fake services and model responses."""
import io
import json
import zipfile

import pytest

from conftest import FakeLLM, write_skill
from test_api import FakeResponse, PDF
from test_code_agent import bundle, review


@pytest.mark.parametrize(("first_status", "second_status", "expected"), [
    ("succeeded", None, "succeeded"),
    ("failed", "succeeded", "succeeded"),
    ("suspicious", "suspicious", "suspicious"),
    ("invalid_metrics", "failed", "failed"),
    ("failed", "invalid_repair", "error"),
    ("invalid_metrics", "metrics_downgrade", "error"),
    ("failed", "service_error", "error"),
    ("error", None, "error"),
])
def test_pipeline_evaluates_at_most_twice(
    client, data_root, monkeypatch, first_status, second_status, expected,
):
    from src import main, result_evaluator

    write_skill(data_root, "p1", {"method": "Paper method"})
    monkeypatch.setenv("DATASET_AGENT_URL", "http://dataset")
    monkeypatch.setenv("RUNNER_URL", "http://runner")
    monkeypatch.setattr(main.CodeAgent, "discover_repositories", lambda *a: [])

    draft = {**bundle("print('first version')"), "metrics_expected": True}
    revised = {
        **bundle("print('reads target')"),
        "metrics_expected": True,
        "changes": ["Read target column"],
    }
    if second_status == "invalid_repair":
        revised["entry_command"] = "not argv"
    if second_status == "metrics_downgrade":
        revised["metrics_expected"] = False
    llm = FakeLLM([
        {"selected_resources": ["method"]}, {"decision": "relevant", "reason": "Matches"},
        {"papers": {"p1": ["method"]}}, draft, {}, review(), revised,
    ])
    monkeypatch.setattr(main, "LLMClient", lambda: llm)

    judge = FakeLLM([
        {"verdict": "suspicious", "reason": "Accuracy is close to baseline.",
         "suggestions": ["Check label mapping."]},
        {"verdict": "suspicious", "reason": "Accuracy is still close to baseline."},
    ])
    monkeypatch.setattr(result_evaluator, "LLMClient", lambda: judge)

    datasets = []
    executions = []

    def post(url, **kwargs):
        if url.endswith("/process"):
            return FakeResponse({"paper_id": "p1"})
        payload = kwargs["json"]
        run_id = payload["run_id"]
        if url == "http://dataset/datasets":
            datasets.append(payload)
            return FakeResponse({
                "run_id": run_id, "dataset_id": "same_data", "mode": "synthetic",
                "files": [{"path": "test.csv", "format": "csv", "split": "test",
                           "columns": ["text", "target"]}],
            })
        assert url == "http://runner/executions"
        executions.append(payload)
        status = first_status if len(executions) == 1 else second_status
        if status == "service_error":
            return FakeResponse({}, status=503)
        execution = {
            "run_id": run_id, "execution_id": f"e{len(executions)}", "dataset_id": "same_data",
            "status": "succeeded" if status in {"invalid_metrics", "suspicious"} else status,
            "spec": {"command": ["python", "main.py"]},
            "error_summary": "KeyError: label" if status == "failed" else "",
            "metrics_raw": {"accuracy": 0.51} if status == "suspicious" else
                           {"accuracy": 0.7} if status == "succeeded" else None,
            "metrics_error": "metrics.json was not written" if status == "invalid_metrics" else "",
        }
        if status == "suspicious":
            directory = data_root / "executions" / run_id / execution["execution_id"]
            directory.mkdir(parents=True)
            (directory / "result.json").write_text(json.dumps(execution))
        return FakeResponse(execution)

    monkeypatch.setattr(main.requests, "post", post)
    response = client.post("/pipeline", data={"purpose": "Evaluate"}, files=[PDF])
    assert response.status_code == 200
    result = response.json()["code_result"]
    validation = result["validation"]
    assert validation["status"] == expected
    if first_status == "suspicious":
        assert len(judge.calls) == 2
        assert [attempt["evaluation_report"]["verdict"] for attempt in validation["attempts"]] == [
            "suspicious", "suspicious",
        ]
    else:
        assert validation["attempts"][0]["evaluation_error"]
        assert not judge.calls
    original_id = executions[0]["run_id"]
    assert datasets == [{"run_id": original_id}]
    assert executions[0] == {"run_id": original_id, "dataset_id": "same_data", "wait": True}

    original = client.get(f"/generated/{original_id}/download")
    with zipfile.ZipFile(io.BytesIO(original.content)) as archive:
        assert archive.read("main.py") == b"print('first version')"
    assert len(llm.calls) == (6 if second_status is None else 7)
    if second_status is not None:
        repair_context = json.loads(llm.calls[-1][1])
        assert repair_context["draft"]["files"][-1]["content"] == "print('first version')"
        assert repair_context["paper_evidence"]["p1"]["resources"] == {"method": "Paper method"}
        assert repair_context["dataset_card"]["files"][0]["columns"] == ["text", "target"]
        assert repair_context["dataset_card"]["files"][0]["path"] == "test.csv"
        assert repair_context["execution_result"]["execution_id"] == "e1"
        assert repair_context["execution_result"]["validation_outcome"] == first_status
        assert repair_context["execution_result"]["spec"]["command"] == ["python", "main.py"]
        if first_status == "suspicious":
            assert repair_context["evaluation_report"]["suggestions"] == ["Check label mapping."]
        else:
            assert repair_context["evaluation_report"] is None
        if first_status == "failed":
            assert repair_context["execution_result"]["error_summary"] == "KeyError: label"

    if second_status in {"succeeded", "failed", "suspicious", "service_error"}:
        revised_id = validation["revised_run_id"]
        assert executions[1] == {
            "run_id": revised_id, "dataset_id": "same_data", "dataset_run_id": original_id, "wait": True,
        }
        assert revised_id != original_id
        download = client.get(f"/generated/{revised_id}/download")
        with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
            metadata = json.loads(archive.read("_generation_metadata.json"))
            assert archive.read("main.py") == b"print('reads target')"
            assert b"def dataset_path(" in archive.read("_p2b_data.py")
        assert metadata["experiment_id"] == metadata["parent_run_id"] == original_id
        assert metadata["feedback_execution_id"] == "e1"
        assert metadata["code_revision"] == 1
        assert metadata["review"]["status"] == "static_checked"
    else:
        assert len(executions) == 1

    if second_status in {"succeeded", "failed", "suspicious"}:
        assert len(validation["attempts"]) == 2
        assert result["generated"]["run_id"] == validation["revised_run_id"]
    else:
        assert len(validation["attempts"]) == 1
        assert result["generated"]["run_id"] == original_id


def test_dataset_without_external_files_is_not_mounted(monkeypatch):
    from src import validation

    def post(url, payload):
        if url.endswith("/datasets"):
            return {"run_id": "initial", "dataset_id": "empty", "mode": "none"}
        assert payload == {"run_id": "initial", "wait": True}
        return {"run_id": "initial", "execution_id": "e1", "status": "succeeded",
                "metrics_error": "metrics.json was not written"}

    monkeypatch.setattr(validation, "_post", post)
    result = {"generated": {"run_id": "initial", "files": [], "metrics_expected": False}}
    validation.validate_generated(None, result, "http://dataset", "http://runner")
    assert result["validation"]["status"] == "succeeded"


def test_bundle_with_invalid_entry_command_does_not_run(monkeypatch):
    from src import validation

    def post(*args):
        pytest.fail("A bundle with an invalid entry command should not reach Agent 4")

    monkeypatch.setattr(validation, "_post", post)
    result = {"generated": {
        "run_id": "initial",
        "review": {"artifact_errors": ["entry_command must use the experiment path without --demo"]},
    }}
    validation.validate_generated(None, result, "http://dataset", "http://runner")
    assert result["validation"]["stage"] == "artifact"
    assert result["validation"]["attempts"] == []
