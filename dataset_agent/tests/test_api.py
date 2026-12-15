"""Integration tests for the Dataset Agent HTTP API (FastAPI TestClient)."""
from __future__ import annotations

from conftest import HUB_PLAN, TEXT_REQUIREMENT, FakeLLM


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_unknown_run_and_bad_ids(client):
    assert client.post("/datasets", json={"run_id": "missing"}).status_code == 404
    assert client.post("/datasets", json={"run_id": "../x"}).status_code == 422
    assert client.get("/datasets/missing").status_code == 404
    assert client.get("/datasets/bad.id").status_code == 422


def test_create_then_get_latest(client, run_dir):
    r = client.post("/datasets", json={"run_id": "text_clf", "requirement": TEXT_REQUIREMENT, "synthetic_only": True})
    assert r.status_code == 200
    card = r.json()
    assert card["mode"] == "synthetic" and [f["path"] for f in card["files"]] == ["train.csv", "test.csv"]
    assert client.get("/datasets/text_clf").json()["dataset_id"] == card["dataset_id"]

    again = client.post("/datasets", json={"run_id": "text_clf"}).json()
    assert again["dataset_id"] == card["dataset_id"]


def test_model_is_used_when_no_requirement_is_sent(client, run_dir, hub, monkeypatch):
    from src import main

    fake = FakeLLM([TEXT_REQUIREMENT, HUB_PLAN])
    monkeypatch.setattr(main, "LLMClient", lambda: fake)
    card = client.post("/datasets", json={"run_id": "text_clf"}).json()
    assert card["mode"] == "paper_dataset_subset" and len(fake.calls) == 2


def test_invalid_requirement_is_422(client, run_dir, monkeypatch):
    from src import main

    bad_format = {"files": [{"path": "a.xlsx", "format": "xlsx"}]}
    assert client.post("/datasets", json={"run_id": "text_clf", "requirement": bad_format}).status_code == 422

    monkeypatch.setattr(main, "LLMClient", lambda: FakeLLM([{"files": [{"path": "../a.csv"}]}]))
    r = client.post("/datasets", json={"run_id": "text_clf"})
    assert r.status_code == 422 and "inside the data folder" in r.json()["detail"]


def test_model_failure_is_502(client, run_dir, monkeypatch):
    from src import main

    monkeypatch.setattr(main, "LLMClient", lambda: FakeLLM([RuntimeError("quota")]))
    r = client.post("/datasets", json={"run_id": "text_clf"})
    assert r.status_code == 502 and "Dataset preparation failed" in r.json()["detail"]
