"""API error paths and contracts of the Agent Backend that the main API tests do not reach.

Covers: Agent 3 failure on /pipeline, several uploaded papers, the existing
repository path skipping Agent 4, unexpected errors and heartbeats on
/pipeline/stream, the download file name, and the routes the frontend relies on.
No real model, GitHub or remote service is called.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

from conftest import FakeLLM, write_skill
from test_api import PDF, FakeResponse

RELEVANT = [
    {"selected_resources": ["method"]},
    {"decision": "relevant", "reason": "same task"},
]


def stream_events(response) -> list[dict]:
    return [json.loads(line) for line in response.text.splitlines() if line]


class FailingCodeAgent:
    def __init__(self, llm) -> None:
        self.progress = lambda *args: None

    def run(self, purpose, paper_ids):
        raise RuntimeError("writer crashed")


class RepositoryCodeAgent:
    """Agent 3 that finds an existing repository instead of generating code."""

    def __init__(self, llm) -> None:
        self.progress = lambda *args: None

    def run(self, purpose, paper_ids):
        return {
            "mode": "existing_repository",
            "repository_search": {"suitable": True, "repositories": [
                {"html_url": "https://github.com/example/repo", "confidence": 0.9, "reason": "official"}]},
            "generated": None,
        }


def relevant_paper(data_root, monkeypatch):
    from src import main

    write_skill(data_root, "p1", {"method": "m"})
    monkeypatch.setattr(main.requests, "post", lambda *a, **k: FakeResponse({"paper_id": "p1"}))
    monkeypatch.setattr(main, "LLMClient", lambda: FakeLLM(list(RELEVANT)))
    return main


def test_pipeline_code_agent_failure_is_500(client, data_root, monkeypatch):
    main = relevant_paper(data_root, monkeypatch)
    monkeypatch.setattr(main, "CodeAgent", FailingCodeAgent)

    r = client.post("/pipeline", data={"purpose": "classify text"}, files=[PDF])
    assert r.status_code == 500
    assert r.json()["detail"] == "Code agent failed: writer crashed"


def test_pipeline_sends_every_uploaded_paper_to_the_processor(client, data_root, monkeypatch):
    from src import main

    write_skill(data_root, "p1", {"method": "m"})
    write_skill(data_root, "p2", {"method": "m"})
    sent = []

    def processor(url, files, timeout):
        name, content, content_type = files["file"]
        sent.append((url, name, content, content_type))
        return FakeResponse({"paper_id": "p1" if name == "first.pdf" else "p2"})

    monkeypatch.setattr(main.requests, "post", processor)
    monkeypatch.setattr(main, "LLMClient", lambda: FakeLLM([
        {"selected_resources": ["method"]}, {"decision": "not_relevant", "reason": "other task"},
        {"selected_resources": ["method"]}, {"decision": "not_relevant", "reason": "other task"},
    ]))

    r = client.post("/pipeline", data={"purpose": "classify text"}, files=[
        ("files", ("first.pdf", b"%PDF-1 first", "application/pdf")),
        ("files", ("second.pdf", b"%PDF-1 second", "application/pdf")),
    ])
    assert r.status_code == 200
    assert [(name, content) for _, name, content, _ in sent] == [
        ("first.pdf", b"%PDF-1 first"), ("second.pdf", b"%PDF-1 second")]
    assert all(url.endswith("/process") and kind == "application/pdf" for url, _, _, kind in sent)
    body = r.json()
    assert [p["paper_id"] for p in body["papers"]] == ["p1", "p2"]
    assert [m["paper_id"] for m in body["purpose_matches"]] == ["p1", "p2"]


def test_existing_repository_is_not_sent_to_agent4(client, data_root, monkeypatch):
    main = relevant_paper(data_root, monkeypatch)
    monkeypatch.setattr(main, "CodeAgent", RepositoryCodeAgent)
    monkeypatch.setenv("DATASET_AGENT_URL", "http://dataset-agent:8003")
    monkeypatch.setenv("RUNNER_URL", "http://runner:8002")

    def must_not_run(*args, **kwargs):
        raise AssertionError("Agent 4 must not run for a recommended repository")

    monkeypatch.setattr(main, "validate_generated", must_not_run)

    r = client.post("/pipeline/stream", data={"purpose": "classify text"}, files=[PDF])
    events = stream_events(r)
    assert {"type": "progress", "stage": "validation", "state": "skipped",
            "message": "Repository recommendation only"} in events
    result = events[-1]["result"]
    assert result["code_result"]["mode"] == "existing_repository"
    assert "validation" not in result["code_result"]


def test_stream_hides_unexpected_error_details(client, monkeypatch):
    from src import main

    def crash(*args, **kwargs):
        raise KeyError("internal detail that must not reach the browser")

    monkeypatch.setattr(main, "run_pipeline", crash)
    r = client.post("/pipeline/stream", data={"purpose": "classify text"}, files=[PDF])
    assert r.status_code == 200  # the stream has started; the error is an event
    events = stream_events(r)
    assert events == [{"type": "error", "status_code": 500,
                       "message": "Pipeline failed; see backend logs."}]
    assert "internal detail" not in r.text


def test_stream_sends_heartbeat_while_a_stage_is_running(client, monkeypatch):
    from src import main

    real_asyncio = main.asyncio
    timeouts = {"left": 1}

    async def wait_for(awaitable, timeout):
        # The first wait behaves as if 10 seconds passed without an event.
        if timeouts["left"]:
            timeouts["left"] -= 1
            awaitable.close()
            raise real_asyncio.TimeoutError
        return await real_asyncio.wait_for(awaitable, timeout)

    # Replace wait_for only as seen from main, not for the whole event loop.
    fake_asyncio = SimpleNamespace(**{name: getattr(real_asyncio, name) for name in (
        "Queue", "TimeoutError", "create_task", "gather", "get_running_loop")}, wait_for=wait_for)
    monkeypatch.setattr(main, "asyncio", fake_asyncio)
    monkeypatch.setattr(main, "run_pipeline", lambda purpose, uploads, progress: {"papers": []})

    events = stream_events(client.post("/pipeline/stream", data={"purpose": "x"}, files=[PDF]))
    assert events == [{"type": "heartbeat"}, {"type": "result", "result": {"papers": []}}]


def test_download_names_the_zip_after_the_run(client, data_root):
    (data_root / "generated" / "run_7").mkdir(parents=True)
    (data_root / "generated" / "run_7" / "main.py").write_text("print(1)")
    r = client.get("/generated/run_7/download")
    assert r.headers["content-disposition"] == 'attachment; filename="generated_code_run_7.zip"'


def test_openapi_lists_the_routes_the_frontend_uses(client):
    paths = client.get("/openapi.json").json()["paths"]
    assert {"post"} <= set(paths["/pipeline"])
    assert {"post"} <= set(paths["/pipeline/stream"])
    assert {"get"} <= set(paths["/generated/{run_id}/download"])
    assert {"post"} <= set(paths["/evaluations"])
    assert {"get"} <= set(paths["/health"])
    # Form fields the frontend sends: "purpose" and one or more "files".
    form = paths["/pipeline/stream"]["post"]["requestBody"]["content"]["multipart/form-data"]["schema"]
    schema = client.get("/openapi.json").json()["components"]["schemas"][form["$ref"].split("/")[-1]]
    assert set(schema["required"]) == {"purpose", "files"}
    assert schema["properties"]["files"]["type"] == "array"

