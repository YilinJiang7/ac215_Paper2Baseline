"""Integration tests: the backend's Agent 4 step against the real Dataset Agent and Code Runner.

test_agent4_validation.py replaces both services with fake HTTP answers. Here the
Dataset Agent and the Code Runner run as real HTTP servers (uvicorn, each in its
own environment) and share one temporary DATA_ROOT with the backend, as the
services share /data in Compose and on GKE. A request to the backend's /pipeline
therefore goes through the real HTTP calls, the real dataset files, a real child
process running the generated code, the real result files and the real evaluator.

Only model calls are scripted: Agents 2 and 3 and the evaluator use FakeLLM in
this process, the Dataset Agent uses serve_dataset_agent.py, and Agent 1 is
skipped by answering the paper processor's /process call. No credentials are used.

These tests start two servers and create virtual environments, so they run only
when P2B_INTEGRATION=1 (the CI job "Integration"). Locally, from backend/:
    (cd ../dataset_agent && uv sync --frozen) && (cd ../runner && uv sync --frozen)
    P2B_INTEGRATION=1 uv run pytest tests/test_integration_agent4.py -v
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import time
import urllib.request
from pathlib import Path

import pytest
import requests

from conftest import FakeLLM, write_skill
from test_api import PDF, FakeResponse
from test_code_agent import bundle, review

pytestmark = pytest.mark.skipif(os.getenv("P2B_INTEGRATION") != "1",
                                reason="integration test: set P2B_INTEGRATION=1")

REPO = Path(__file__).resolve().parents[2]
TESTS = Path(__file__).resolve().parent

# What the scripted Dataset Agent model says the generated code reads.
REQUIREMENT = {
    "task": "text classification",
    "files": [
        {"path": name, "format": "csv", "split": split,
         "columns": [{"name": "text", "type": "text"},
                     {"name": "label", "type": "int", "role": "label"}]}
        for name, split in (("train.csv", "train"), ("test.csv", "test"))
    ],
}

# The generated codebase: standard library only, so the Runner installs nothing.
PROJECT = '[project]\nname = "baseline"\nversion = "0.1.0"\nrequires-python = ">=3.11"\ndependencies = []\n'
README = "uv sync --no-dev --no-install-project\nuv run --no-sync python main.py\n"
PROGRAM = """
import csv, json, os
from collections import Counter
from pathlib import Path

data = Path(os.environ["P2B_DATA_DIR"])

def rows(name):
    with open(data / name, newline="") as f:
        return list(csv.DictReader(f))

train, test = rows("train.csv"), rows("test.csv")
majority = Counter(row["{column}"] for row in train).most_common(1)[0][0]
accuracy = sum(row["{column}"] == majority for row in test) / len(test)
print(f"majority-class accuracy={{accuracy:.3f}} on {{len(test)}} rows")
Path("metrics.json").write_text(json.dumps({{"accuracy": accuracy, "n_test": len(test)}}))
"""


def generated(column: str, **extra) -> dict:
    return {**bundle(PROGRAM.format(column=column), project=PROJECT, readme=README),
            "metrics_expected": True, **extra}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_healthy(url: str, process: subprocess.Popen, log: Path, timeout_s: float = 120) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"{url} exited early:\n{log.read_text()}")
        try:
            with urllib.request.urlopen(url, timeout=2):
                return
        except OSError:
            time.sleep(0.5)
    raise RuntimeError(f"No answer from {url} within {timeout_s}s:\n{log.read_text()}")


@pytest.fixture
def services(data_root, tmp_path, monkeypatch):
    """Start the Dataset Agent and the Runner on free ports, sharing the backend's DATA_ROOT."""
    env = {**os.environ, "DATA_ROOT": str(data_root), "PYTHONUNBUFFERED": "1",
           # A missing file: any real Google call would fail at once instead of hanging.
           "GOOGLE_APPLICATION_CREDENTIALS": str(tmp_path / "no-credentials.json"),
           "P2B_FAKE_REQUIREMENT": json.dumps(REQUIREMENT),
           "DATASET_SYNTHETIC_ROWS": "40", "RUNNER_WORK_DIR": str(tmp_path / "runner-work")}
    env.pop("VIRTUAL_ENV", None)  # each service uses its own project environment
    ports = {"dataset": free_port(), "runner": free_port()}
    commands = {
        "dataset": (REPO / "dataset_agent",
                    ["uv", "run", "--frozen", "python", str(TESTS / "serve_dataset_agent.py"),
                     "--port", str(ports["dataset"])]),
        "runner": (REPO / "runner",
                   ["uv", "run", "--frozen", "uvicorn", "src.main:app",
                    "--host", "127.0.0.1", "--port", str(ports["runner"])]),
    }
    processes, logs = {}, {}
    try:
        for name, (cwd, command) in commands.items():
            logs[name] = tmp_path / f"{name}.log"
            processes[name] = subprocess.Popen(command, cwd=cwd, env=env, stdout=logs[name].open("w"),
                                               stderr=subprocess.STDOUT)
        urls = {name: f"http://127.0.0.1:{port}" for name, port in ports.items()}
        for name in processes:
            wait_healthy(f"{urls[name]}/health", processes[name], logs[name])
        monkeypatch.setenv("DATASET_AGENT_URL", urls["dataset"])
        monkeypatch.setenv("RUNNER_URL", urls["runner"])
        yield urls
    finally:
        for process in processes.values():
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
        # pytest shows captured output only for a failed test: the servers' side of it.
        for name, log in logs.items():
            print(f"----- {name} server log -----\n{log.read_text(errors='replace')[-4000:]}")


def run_pipeline(client, data_root, monkeypatch, agent_answers, judge):
    """POST /pipeline with Agent 1 skipped and every model call scripted."""
    from src import main, result_evaluator

    write_skill(data_root, "p1", {"method": "Majority-class baseline for text classification."})
    real_post = requests.post

    def post(url, *args, **kwargs):
        if url.endswith("/process"):  # the paper processor (Agent 1) is not part of this test
            return FakeResponse({"paper_id": "p1"})
        return real_post(url, *args, **kwargs)  # Dataset Agent and Runner: real HTTP

    monkeypatch.setattr(main.requests, "post", post)
    monkeypatch.setattr(main.CodeAgent, "discover_repositories", lambda *a: [])
    llm = FakeLLM([
        {"selected_resources": ["method"]}, {"decision": "relevant", "reason": "Same task"},
        {"papers": {"p1": ["method"]}}, *agent_answers,
    ])
    monkeypatch.setattr(main, "LLMClient", lambda: llm)
    monkeypatch.setattr(result_evaluator, "LLMClient", lambda: judge)
    response = client.post("/pipeline", data={"purpose": "Text classification baseline"}, files=[PDF])
    assert response.status_code == 200, response.text
    return response.json()["code_result"]


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_generated_code_runs_on_prepared_data_and_is_evaluated(client, data_root, monkeypatch, services):
    judge = FakeLLM([{"verdict": "ok", "reason": "Plausible for a majority-class baseline."}])
    result = run_pipeline(client, data_root, monkeypatch,
                          [generated("label"), {}, review()], judge)

    validation = result["validation"]
    assert validation["status"] == "succeeded", validation
    run_id = result["generated"]["run_id"]

    # Dataset Agent: a card from the real service and the files on the shared volume.
    card = validation["dataset"]
    assert card["run_id"] == run_id and card["mode"] == "synthetic"
    assert [f["path"] for f in card["files"]] == ["train.csv", "test.csv"]
    dataset_dir = data_root / "datasets" / run_id / card["dataset_id"]
    assert (dataset_dir / "train.csv").read_text().splitlines()[0] == "text,label"

    # Runner: the generated program really ran on that data and wrote metrics.
    [attempt] = validation["attempts"]
    execution = attempt["execution"]
    assert execution["status"] == "succeeded" and execution["dataset_id"] == card["dataset_id"]
    assert 0.0 <= execution["metrics_raw"]["accuracy"] <= 1.0
    assert execution["metrics_raw"]["n_test"] == card["files"][1]["rows"]
    execution_dir = data_root / "executions" / run_id / execution["execution_id"]
    assert read_json(execution_dir / "result.json")["status"] == "succeeded"

    # Evaluator: read the Runner's files and asked the model once, with the real metrics.
    report = attempt["evaluation_report"]
    assert report["verdict"] == "ok" and report["evaluated_by"] == "llm"
    assert report["metrics"]["accuracy"] == execution["metrics_raw"]["accuracy"]
    assert len(judge.calls) == 1 and '"accuracy"' in judge.calls[0][1]
    assert read_json(data_root / "evaluations" / run_id / f"{execution['execution_id']}.json")["verdict"] == "ok"


def test_failed_run_is_repaired_once_and_reuses_the_dataset(client, data_root, monkeypatch, services):
    judge = FakeLLM([{"verdict": "ok", "reason": "Plausible after the fix."}])
    revised = generated("label", changes=["Read the label column the dataset card lists"])
    result = run_pipeline(client, data_root, monkeypatch,
                          [generated("target"), {}, review(), revised], judge)

    validation = result["validation"]
    first, second = validation["attempts"]
    original_id, revised_id = first["execution"]["run_id"], validation["revised_run_id"]

    # The first program reads a column the data does not have: a real KeyError in the child process.
    assert first["execution"]["status"] == "failed"
    assert "target" in first["execution"]["error_summary"]
    assert first["evaluation_report"]["verdict"] == "failed"  # decided by rules, without the model

    # Agent 3's repair runs as a new run on the same prepared dataset, and passes.
    assert revised_id != original_id and result["generated"]["run_id"] == revised_id
    assert second["execution"]["status"] == "succeeded"
    assert second["execution"]["dataset_id"] == first["execution"]["dataset_id"]
    assert not (data_root / "datasets" / revised_id).exists()
    assert validation["status"] == "succeeded"
    assert len(judge.calls) == 1  # only the successful run needed the model
