"""Integration tests for the Agent Backend HTTP API (FastAPI TestClient)."""
from __future__ import annotations

import io
import zipfile

import requests

from conftest import FakeLLM, write_skill


class FakeResponse:
    def __init__(self, payload: dict, status: int = 200) -> None:
        self.payload = payload
        self.status_code = status
        self.text = str(payload)

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            err = requests.HTTPError("processor error")
            err.response = self
            raise err

    def json(self) -> dict:
        return self.payload


PDF = ("files", ("paper.pdf", b"%PDF-1.4 fake", "application/pdf"))


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_skills_empty_then_lists_manifest(client, data_root):
    assert client.get("/skills").json() == []
    write_skill(data_root, "p1", {"method": "m"})
    assert [m["paper_id"] for m in client.get("/skills").json()] == ["p1"]


def test_pipeline_requires_purpose(client):
    r = client.post("/pipeline", data={"purpose": "   "}, files=[PDF])
    assert r.status_code == 400


def test_pipeline_requires_files(client):
    r = client.post("/pipeline", data={"purpose": "classify images"})
    assert r.status_code == 422  # FastAPI validation: files is required


def test_pipeline_processor_failure_is_502(client, monkeypatch):
    from src import main

    monkeypatch.setattr(main.requests, "post", lambda *a, **k: FakeResponse({}, status=502))
    r = client.post("/pipeline", data={"purpose": "classify images"}, files=[PDF])
    assert r.status_code == 502
    assert "Paper processing failed" in r.json()["detail"]


def test_pipeline_llm_failure_is_500(client, data_root, monkeypatch):
    from src import main

    write_skill(data_root, "p1", {"method": "m"})
    monkeypatch.setattr(main.requests, "post", lambda *a, **k: FakeResponse({"paper_id": "p1"}))

    def broken_llm():
        raise RuntimeError("no credentials")

    monkeypatch.setattr(main, "LLMClient", broken_llm)
    r = client.post("/pipeline", data={"purpose": "classify images"}, files=[PDF])
    assert r.status_code == 500
    assert "Purpose matching failed" in r.json()["detail"]


def test_pipeline_not_relevant_skips_code_agent(client, data_root, monkeypatch):
    from src import main

    write_skill(data_root, "p1", {"method": "m", "experiments": "e"})
    monkeypatch.setattr(main.requests, "post", lambda *a, **k: FakeResponse({"paper_id": "p1"}))
    fake = FakeLLM([
        {"selected_resources": ["method"]},
        {"decision": "not_relevant", "reason": "different task"},
    ])
    monkeypatch.setattr(main, "LLMClient", lambda: fake)

    r = client.post("/pipeline", data={"purpose": "classify images"}, files=[PDF])
    body = r.json()
    assert r.status_code == 200
    assert body["purpose_matches"][0]["decision"] == "not_relevant"
    assert body["selected_paper_ids"] == []
    assert body["code_result"] is None
    assert len(fake.calls) == 2  # Agent 3 never called


def test_download_generated_run(client, data_root):
    run_dir = data_root / "generated" / "abc123"
    run_dir.mkdir(parents=True)
    (run_dir / "train.py").write_text("print('hi')")

    r = client.get("/generated/abc123/download")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/zip"
    assert zipfile.ZipFile(io.BytesIO(r.content)).namelist() == ["train.py"]


def test_download_unknown_or_unsafe_run_is_404(client, data_root):
    (data_root / "skills").mkdir()
    assert client.get("/generated/nope/download").status_code == 404
    # ".." must not let the endpoint zip the whole data folder.
    assert client.get("/generated/../download").status_code == 404
    assert client.get("/generated/%2E%2E/download").status_code == 404
