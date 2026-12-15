"""Integration tests for the Code Runner HTTP API (FastAPI TestClient)."""
from __future__ import annotations

import time

from conftest import needs_uv


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_unknown_run_is_404(client):
    r = client.post("/executions", json={"run_id": "missing"})
    assert r.status_code == 404
    assert r.json()["detail"] == "Generated run not found."


def test_bad_ids_are_rejected(client, make_run):
    make_run("ok_metrics")
    assert client.post("/executions", json={"run_id": "../ok_metrics"}).status_code == 422
    assert client.post("/executions", json={"run_id": "ok_metrics", "dataset_id": "../x"}).status_code == 422
    assert client.post("/executions", json={"run_id": "ok_metrics", "run_timeout": 0}).status_code == 422
    assert client.get("/executions/ok_metrics/bad.id").status_code == 422
    assert client.get("/executions/ok_metrics/unknown").status_code == 404
    assert client.get("/executions/ok_metrics/unknown/logs").status_code == 404


def test_unknown_dataset_is_404(client, make_run):
    make_run("ok_metrics")
    r = client.post("/executions", json={"run_id": "ok_metrics", "dataset_id": "nope"})
    assert r.status_code == 404
    assert r.json()["detail"] == "Dataset not found."


@needs_uv
def test_wait_returns_the_full_result(client, make_run, make_dataset):
    make_run("ok_metrics")
    make_dataset("ok_metrics", "ds1")
    r = client.post("/executions", json={"run_id": "ok_metrics", "dataset_id": "ds1", "wait": True})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "succeeded"
    assert body["metrics_raw"]["accuracy"] == 0.75
    assert body["dataset_id"] == "ds1"

    same = client.get(f"/executions/ok_metrics/{body['execution_id']}").json()
    assert same["code_sha256"] == body["code_sha256"]
    assert [e["execution_id"] for e in client.get("/executions/ok_metrics").json()] == [body["execution_id"]]


@needs_uv
def test_async_start_then_poll_status_and_logs(client, make_run):
    make_run("crash")
    r = client.post("/executions", json={"run_id": "crash"})
    assert r.status_code == 202
    queued = r.json()
    assert queued["status"] == "queued"
    url = f"/executions/crash/{queued['execution_id']}"

    for _ in range(300):
        body = client.get(url).json()
        if body["status"] not in {"queued", "installing", "running"}:
            break
        time.sleep(0.1)
    assert body["status"] == "failed"
    assert "ValueError" in body["error_summary"]

    first = client.get(f"{url}/logs", params={"stream": "stdout", "limit": 7}).json()
    assert first["text"] == "loading" and first["finished"] is True
    rest = client.get(f"{url}/logs", params={"stream": "stdout", "offset": first["next_offset"]}).json()
    assert rest["text"] == " data\n"
    assert "Traceback" in client.get(f"{url}/logs", params={"stream": "stderr"}).json()["text"]
    assert client.get(f"{url}/logs", params={"stream": "other"}).status_code == 422


def test_logs_are_finished_once_the_result_exists(client, data_root):
    """result.json is written before the last status.json; both endpoints must agree in between."""
    import json

    from src import store
    from src.result import Status

    exec_dir = store.execution_dir(data_root / "executions", "r1", "e1")
    store.write_status(exec_dir, "r1", "e1", Status.running)
    assert client.get("/executions/r1/e1/logs").json()["finished"] is False
    (exec_dir / "result.json").write_text(json.dumps({"status": "failed"}))
    assert client.get("/executions/r1/e1").json()["status"] == "failed"
    assert client.get("/executions/r1/e1/logs").json()["finished"] is True


@needs_uv
def test_spec_in_request_overrides_entry(client, make_run):
    make_run("ok_metrics")
    r = client.post("/executions", json={"run_id": "ok_metrics", "wait": True,
                                         "spec": {"command": "python -c \"print('custom')\""}})
    body = r.json()
    assert body["spec"]["source"] == "request"
    assert "custom" in body["phases"][-1]["tails"]["stdout"]


def test_revised_run_can_use_its_parents_dataset(client, make_run, make_dataset, monkeypatch):
    import json
    from types import SimpleNamespace

    from src import main

    parent = make_run("ok_metrics")
    child = make_run("with_metadata")
    metadata_path = child / "_generation_metadata.json"
    metadata = json.loads(metadata_path.read_text())
    metadata["parent_run_id"] = parent.name
    metadata_path.write_text(json.dumps(metadata))
    dataset = make_dataset(parent.name, "ds1")
    calls = []
    monkeypatch.setattr(main, "_pool", SimpleNamespace(submit=lambda *a, **kw: calls.append(kw)))

    response = client.post("/executions", json={
        "run_id": child.name, "dataset_run_id": parent.name, "dataset_id": "ds1",
    })
    assert response.status_code == 202
    assert calls[0]["data_dir"] == dataset

    for owner in ("../" + parent.name, "unrelated"):
        response = client.post("/executions", json={
            "run_id": child.name, "dataset_run_id": owner, "dataset_id": "ds1",
        })
        assert response.status_code == 422
    assert len(calls) == 1


def test_later_revision_can_use_the_datasets_of_its_experiment(client, make_run, make_dataset, monkeypatch):
    """After two repairs the parent is the first repair, but the dataset is still with the first run."""
    import json
    from types import SimpleNamespace

    from src import main

    first = make_run("ok_metrics")
    second_repair = make_run("with_metadata")
    metadata_path = second_repair / "_generation_metadata.json"
    metadata = json.loads(metadata_path.read_text())
    metadata.update(parent_run_id="first_repair", experiment_id=first.name)
    metadata_path.write_text(json.dumps(metadata))
    dataset = make_dataset(first.name, "ds1")
    calls = []
    monkeypatch.setattr(main, "_pool", SimpleNamespace(submit=lambda *a, **kw: calls.append(kw)))

    body = {"run_id": second_repair.name, "dataset_run_id": first.name, "dataset_id": "ds1"}
    assert client.post("/executions", json=body).status_code == 202
    assert calls[0]["data_dir"] == dataset
    assert client.post("/executions", json={**body, "dataset_run_id": "unrelated"}).status_code == 422
