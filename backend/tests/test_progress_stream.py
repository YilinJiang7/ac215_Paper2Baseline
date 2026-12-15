"""Progress reaches a real HTTP client before the experiment finishes."""
import json
import socket
import threading
import time
from unittest.mock import Mock

import requests
import uvicorn

from conftest import FakeLLM, write_skill
from test_api import FakeResponse, PDF


def test_skipped_stages_and_final_result(client, data_root, monkeypatch):
    from src import main

    write_skill(data_root, "p1", {"method": "method"})
    monkeypatch.setattr(main.requests, "post", lambda *a, **k: FakeResponse({"paper_id": "p1"}))
    monkeypatch.setattr(main, "LLMClient", lambda: FakeLLM([
        {"selected_resources": ["method"]}, {"decision": "not_relevant", "reason": "Other task"},
    ]))
    response = client.post("/pipeline/stream", data={"purpose": "test"}, files=[PDF])
    events = [json.loads(line) for line in response.text.splitlines()]
    assert response.headers["content-type"].startswith("application/x-ndjson")
    assert [(e["stage"], e["state"]) for e in events if e["type"] == "progress"] == [
        ("papers", "running"), ("papers", "done"),
        ("matching", "running"), ("matching", "done"),
        ("code", "skipped"), ("validation", "skipped"),
    ]
    assert events[-1]["type"] == "result"
    assert events[-1]["result"]["code_result"] is None


def test_processing_failure_emits_terminal_error(client, monkeypatch):
    from src import main

    monkeypatch.setattr(main.requests, "post", lambda *a, **k: FakeResponse({}, status=502))
    response = client.post("/pipeline/stream", data={"purpose": "test"}, files=[PDF])
    events = [json.loads(line) for line in response.text.splitlines()]
    assert events[-1]["type"] == "error"
    assert events[-1]["status_code"] == 502
    assert not any(e["type"] == "result" for e in events)
    assert client.post("/pipeline/stream", data={"purpose": " "}, files=[PDF]).status_code == 400


def test_model_format_retry_is_streamed_without_restarting_pipeline(client, data_root, monkeypatch):
    from src import main
    from src.llm import LLMClient

    write_skill(data_root, "p1", {"method": "method"})
    processor = Mock(return_value=FakeResponse({"paper_id": "p1"}))
    monkeypatch.setattr(main.requests, "post", processor)
    llm = LLMClient.__new__(LLMClient)
    llm.provider, llm.model = "vertex", "test-model"
    llm._vertex = Mock(side_effect=[
        ("invalid response", {}),
        ('{"selected_resources": ["method"]}', {}),
        ('{"decision": "not_relevant", "reason": "Other task"}', {}),
    ])
    monkeypatch.setattr(main, "LLMClient", lambda: llm)
    response = client.post("/pipeline/stream", data={"purpose": "test"}, files=[PDF])
    events = [json.loads(line) for line in response.text.splitlines()]
    retries = [e for e in events if e.get("stage") == "model_response"]
    assert [e["state"] for e in retries] == ["running", "done"]
    assert "2/3" in retries[0]["message"]
    assert events[-1]["type"] == "result"
    processor.assert_called_once()
    assert llm._vertex.call_count == 3


def test_first_event_is_not_buffered_until_completion(data_root, monkeypatch):
    from src import main

    release = threading.Event()
    finished = threading.Event()

    def run(purpose, uploads, progress):
        progress("code", "running", "Generating code")
        assert release.wait(timeout=10)
        finished.set()
        return {"papers": [], "purpose_matches": [], "code_result": None}

    monkeypatch.setattr(main, "run_pipeline", run)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    url = f"http://127.0.0.1:{sock.getsockname()[1]}/pipeline/stream"
    server = uvicorn.Server(uvicorn.Config(main.app, log_level="error"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 5
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.01)
        assert server.started
        with requests.post(url, data={"purpose": "test"},
                           files={"files": ("paper.pdf", b"%PDF")}, stream=True, timeout=5) as response:
            lines = response.iter_lines(chunk_size=1)
            assert json.loads(next(lines))["stage"] == "code"
            assert not finished.is_set()
            release.set()
            assert json.loads(next(lines))["type"] == "result"
    finally:
        release.set()
        server.should_exit = True
        thread.join(timeout=5)
        sock.close()


def test_validation_progress_includes_repair(data_root, monkeypatch):
    from src import validation

    def post(url, payload):
        if url.endswith("/datasets"):
            return {"run_id": "original", "dataset_id": "data1", "mode": "none"}
        return {"run_id": payload["run_id"], "execution_id": "exec_" + payload["run_id"],
                "status": "succeeded", "metrics_raw": {"loss": 1}}

    monkeypatch.setattr(validation, "_post", post)
    monkeypatch.setattr(validation, "evaluate_execution", lambda run, execution: {
        "verdict": "suspicious" if run == "original" else "ok", "needs_repair": run == "original",
    })

    class Agent:
        def revise_after_execution(self, *args, **kwargs):
            return {"run_id": "repaired", "files": ["main.py"], "metrics_expected": True}

    result = {"generated": {"run_id": "original", "files": ["main.py"], "metrics_expected": True}}
    events = []
    validation.validate_generated(Agent(), result, "http://dataset", "http://runner",
                                  progress=lambda *event: events.append(event))
    assert [stage for stage, state, message in events if state == "running"] == [
        "dataset", "execution", "evaluation", "repair", "reexecution", "reevaluation",
    ]
    assert result["validation"]["status"] == "succeeded"
