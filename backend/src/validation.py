"""Run Agent 4 validation with at most one Writer repair."""
from __future__ import annotations

import logging
import os
from typing import Any

import requests

from .code_agent import CodeAgent
from .result_evaluator import evaluate_execution

logger = logging.getLogger(__name__)
REPAIRABLE = {"failed", "install_failed", "invalid_spec", "timeout"}
TERMINAL = REPAIRABLE | {"succeeded", "error"}


def _post(url: str, payload: dict[str, Any]) -> dict[str, Any]:
    headers = {}
    if os.getenv("AGENT4_GOOGLE_AUTH", "").lower() == "true":
        from urllib.parse import urlsplit

        from google.auth.transport.requests import Request
        from google.oauth2.id_token import fetch_id_token

        target = urlsplit(url)
        audience = f"{target.scheme}://{target.netloc}"
        headers["Authorization"] = f"Bearer {fetch_id_token(Request(), audience)}"
    response = requests.post(
        url, json=payload, headers=headers,
        timeout=(10, float(os.getenv("AGENT4_REQUEST_TIMEOUT", "1200")))
    )
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict):
        raise ValueError("Agent 4 returned an invalid response")
    return data


def _execute(
    runner_url: str, artifact: dict[str, Any], dataset: dict[str, Any],
) -> dict[str, Any]:
    run_id = artifact["run_id"]
    payload = {"run_id": run_id, "wait": True}
    if dataset["mode"] != "none":
        payload["dataset_id"] = dataset["dataset_id"]
        if dataset["run_id"] != run_id:
            payload["dataset_run_id"] = dataset["run_id"]
    result = _post(f"{runner_url}/executions", payload)
    if (
        result.get("run_id") != run_id
        or not result.get("execution_id")
        or result.get("status") not in TERMINAL
        or (dataset["mode"] != "none" and result.get("dataset_id") != dataset["dataset_id"]
            and result["status"] == "succeeded")
    ):
        raise ValueError("Runner returned a result that does not match the requested execution")
    return result


def _outcome(artifact: dict[str, Any], execution: dict[str, Any]) -> str:
    if execution["status"] != "succeeded":
        return execution["status"]
    metrics = execution.get("metrics_raw")
    if artifact["metrics_expected"] and (
        execution.get("metrics_error") or not isinstance(metrics, dict) or not metrics
    ):
        return "invalid_metrics"
    return "succeeded"


def _evaluate_attempt(artifact: dict[str, Any], execution: dict[str, Any]) -> tuple[dict, bool]:
    outcome = _outcome(artifact, execution)
    attempt = {"outcome": outcome, "execution": execution}
    needs_repair = outcome in REPAIRABLE or outcome == "invalid_metrics"
    try:
        report = evaluate_execution(artifact["run_id"], execution["execution_id"])
    except Exception as exc:
        logger.exception("Evaluation failed for execution %s", execution["execution_id"])
        attempt["evaluation_error"] = str(exc)
    else:
        attempt["evaluation_report"] = report
        if outcome == "succeeded":
            needs_repair = report["needs_repair"]
            if report["verdict"] != "ok":
                attempt["outcome"] = report["verdict"]
    return attempt, needs_repair


def validate_generated(
    agent: CodeAgent, code_result: dict[str, Any], dataset_url: str, runner_url: str, *, progress=None,
) -> None:
    emit = progress or (lambda *args: None)
    current = code_result["generated"]
    validation = {"attempts": []}
    code_result["validation"] = validation
    stage = "artifact"
    try:
        artifact_errors = current.get("review", {}).get("artifact_errors", [])
        if artifact_errors:
            raise ValueError("Generated bundle failed artifact checks: " + "; ".join(artifact_errors))
        if "metrics.json" in current["files"]:
            raise ValueError("Generated bundle contains a precomputed metrics.json")

        stage = "dataset"
        emit("dataset", "running", "Preparing a small dataset matched to the code")
        dataset = _post(f"{dataset_url}/datasets", {"run_id": current["run_id"]})
        if dataset.get("run_id") != current["run_id"] or not dataset.get("dataset_id") or not dataset.get("mode"):
            raise ValueError("Dataset Agent returned a card that does not match the generated run")
        validation["dataset"] = dataset
        emit("dataset", "done", f"Dataset preparation completed ({dataset['mode']})")

        stage = "execution"
        emit("execution", "running", "Installing dependencies and executing the original code")
        execution = _execute(runner_url, current, dataset)
        emit("execution", "done", f"Original execution finished: {execution['status']}")
        emit("evaluation", "running", "Evaluating actual metrics")
        attempt, needs_repair = _evaluate_attempt(current, execution)
        validation["attempts"].append(attempt)
        emit("evaluation", "done", f"Evaluation finished: {attempt['outcome']}")

        if needs_repair:
            stage = "writer_repair"
            emit("repair", "running", "Repairing code from execution and evaluator feedback")
            revised = agent.revise_after_execution(
                current, dataset, {**execution, "validation_outcome": attempt["outcome"]},
                evaluation_report=attempt.get("evaluation_report"),
            )
            validation["revised_run_id"] = revised["run_id"]
            emit("repair", "done", "Repaired code saved with a new run ID")
            stage = "execution"
            emit("reexecution", "running", "Installing dependencies and executing repaired code")
            execution = _execute(runner_url, revised, dataset)
            emit("reexecution", "done", f"Repaired execution finished: {execution['status']}")
            emit("reevaluation", "running", "Evaluating repaired results")
            attempt, _ = _evaluate_attempt(revised, execution)
            validation["attempts"].append(attempt)
            emit("reevaluation", "done", f"Re-evaluation finished: {attempt['outcome']}")
            code_result["generated"] = revised

        validation["status"] = attempt["outcome"]
    except Exception as exc:
        logger.exception("Agent 4 validation failed at %s run_id=%s", stage, current["run_id"])
        validation.update(status="error", stage=stage, message=str(exc))
        emit(stage if stage != "writer_repair" else "repair", "error", f"Validation stopped at {stage}: {exc}")
