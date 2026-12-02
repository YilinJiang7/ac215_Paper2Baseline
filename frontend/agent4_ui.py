"""Render Agent 4 records returned by /pipeline; no direct private-service calls."""
from __future__ import annotations

import json
import shlex

import streamlit as st


def download_json(label: str, record: dict, name: str, key: str) -> None:
    st.download_button(label, json.dumps(record, indent=2, ensure_ascii=False),
                       file_name=name, mime="application/json", key=key)


def render_dataset(card: dict | None) -> None:
    if not card:
        st.info("No dataset card was returned. Dataset preparation may not have completed.")
        return
    st.write("**Dataset used for validation**")
    st.write(f"Mode: {card.get('mode', 'unknown')} · Source: {card.get('source') or 'Not specified'}")
    st.caption(f"Dataset ID: {card.get('dataset_id', 'unknown')} · Owner run: {card.get('run_id', 'unknown')}")
    if card.get("mode") == "none":
        st.info("No external dataset was prepared. The program may generate its own data or need no data.")
    elif card.get("mode") == "synthetic":
        st.warning("Synthetic data checks program behavior; it does not establish reproduction of the paper's results.")
    files = card.get("files") or []
    if files:
        st.dataframe([{
            "File": f.get("path", ""), "Format": f.get("format", ""),
            "Split": f.get("split", ""), "Rows": f.get("rows"),
            "Columns": ", ".join(f.get("columns") or []),
        } for f in files], hide_index=True, width="stretch")
    for note in card.get("notes") or []:
        st.write(f"• {note}")
    with st.expander("Full dataset card"):
        st.json(card)
        download_json("Download dataset card", card, "dataset_card.json", "dataset_card_download")


def render_report(report: dict | None, error: str | None, key: str) -> None:
    if not report:
        if error:
            st.warning("Evaluation unavailable. Execution results alone do not establish evaluation approval.")
            with st.expander("Evaluation error details"):
                st.text(error)
        else:
            st.info("No evaluation report is available for this attempt.")
        return
    verdict = report.get("verdict", "unknown")
    message = f"Evaluation: {verdict} — {report.get('reason') or 'No explanation provided.'}"
    if verdict == "ok":
        st.success(message)
    elif verdict == "failed":
        st.error(message)
    else:
        st.warning(message)
    comparison = report.get("comparability", "unknown")
    st.write(f"**Comparison with paper:** {comparison.replace('_', ' ')}")
    if comparison != "comparable":
        st.caption("This report does not establish that the paper's reported results were reproduced.")
    if report.get("needs_repair") is True:
        st.write("**Repair recommended by evaluator**")
    if report.get("failed_stage"):
        st.write(f"Failed stage: {report['failed_stage']}")
    if report.get("suggestions"):
        st.write("**Suggested changes**")
        for suggestion in report["suggestions"]:
            st.write(f"• {suggestion}")
    if report.get("invalid_metrics"):
        st.warning("Invalid metrics: " + ", ".join(map(str, report["invalid_metrics"])))
    if report.get("baseline"):
        st.write("**Reference baseline**")
        st.json(report["baseline"])
    if report.get("paper_reported"):
        st.write("**Paper-reported results (context)**")
        st.json(report["paper_reported"])
    with st.expander("Full evaluation report"):
        st.json(report)
        download_json("Download evaluation report", report, "evaluation_report.json", f"report_{key}")


def render_attempt(attempt: dict, index: int) -> None:
    execution = attempt.get("execution") or {}
    key = f"{index}_{execution.get('execution_id', 'unknown')}"
    run_id = execution.get("run_id", "unknown")
    st.caption(f"Code run: {run_id} · Execution: {execution.get('execution_id', 'unknown')}")
    status = execution.get("status", "unknown")
    if status == "succeeded":
        st.success("Execution succeeded — the program exited successfully. See the separate evaluation below.")
    elif status in {"failed", "install_failed", "timeout", "invalid_spec", "error"}:
        st.error(f"Execution: {status.replace('_', ' ')}")
    else:
        st.info(f"Execution: {status}")
    if execution.get("error_summary") or execution.get("message"):
        st.text(execution.get("error_summary") or execution["message"])
    command = (execution.get("spec") or {}).get("command")
    if command:
        st.write("**Entry command**")
        st.code(shlex.join(command) if isinstance(command, list) else str(command), language="bash")
    metrics = execution.get("metrics_raw")
    st.write("**Computed metrics**")
    if metrics is not None and metrics != {}:
        st.json(metrics)
    elif (attempt.get("evaluation_report") or {}).get("metrics_expected") is False:
        st.info("This program is declared not to require metrics.")
    else:
        st.info("No metrics were returned.")
    if execution.get("metrics_error"):
        st.warning(execution["metrics_error"])
    render_report(attempt.get("evaluation_report"), attempt.get("evaluation_error"), key)
    with st.expander("Installation & execution logs"):
        st.caption("Log excerpts returned by the Runner (up to the last 4,000 bytes per stream). Full logs are not fetched here.")
        found_logs = False
        for phase in execution.get("phases") or []:
            st.write(f"**{phase.get('name', 'Phase').title()}**")
            st.caption(f"Exit code: {phase.get('exit_code')} · Duration: {phase.get('duration_s', 0):g}s")
            if phase.get("timed_out"):
                st.warning(f"Timed out after {phase.get('timeout_s', 'unknown')} seconds.")
            for stream, content in (phase.get("tails") or {}).items():
                if content:
                    found_logs = True
                    st.write(stream)
                    st.code(str(content), language="text")
                if (phase.get("truncated") or {}).get(stream):
                    st.warning(f"{stream}: the Runner truncated the recorded log at its size limit.")
        if not found_logs:
            st.info("No log excerpts are available for this attempt.")
    with st.expander("Full execution record"):
        st.json(execution)
        download_json("Download execution record", execution, "execution_result.json", f"execution_{key}")


def render_validation(code_result: dict | None) -> None:
    st.subheader("Run & evaluation")
    if not code_result:
        st.info("No code was selected or generated, so Agent 4 did not run.")
        return
    if code_result.get("mode") == "existing_repository":
        st.info("An existing repository was recommended. This pipeline does not execute or evaluate that repository.")
        return
    validation = code_result.get("validation")
    if not validation:
        st.info("No Agent 4 validation was returned. Generated code has not been verified by execution here.")
        return
    attempts = validation.get("attempts") or []
    last = attempts[-1] if attempts else {}
    report = last.get("evaluation_report") or {}
    execution_status = (last.get("execution") or {}).get("status", "Not run")
    left, middle, right = st.columns(3)
    left.metric("Latest execution", execution_status.replace("_", " ").title())
    middle.metric("Latest evaluation", report.get("verdict", "Unavailable" if last.get("evaluation_error") else "Not assessed").title())
    right.metric("Execution attempts", len(attempts))
    status = validation.get("status", "unknown")
    if status == "succeeded" and report.get("verdict") == "ok":
        st.success("Execution and evaluation checks passed for this small-scale run.")
    elif status == "error":
        st.error(f"Validation could not finish · Stage: {validation.get('stage', 'unknown')}")
    elif report.get("verdict") == "suspicious":
        st.warning("Execution completed, but the results need investigation. This baseline is not evaluation-approved.")
    elif status == "succeeded":
        st.warning("Execution checks passed; evaluation approval is unavailable.")
    else:
        st.warning(f"Validation outcome: {status.replace('_', ' ')}")
    if validation.get("message"):
        st.text(validation["message"])
    if len(attempts) > 1:
        st.caption("One automatic repair was attempted. Each code version has its own run ID and reuses the prepared dataset, when present.")
    elif validation.get("stage") == "writer_repair":
        st.caption("The repair failed before a second execution could complete.")
    render_dataset(validation.get("dataset"))
    if attempts:
        labels = [f"Attempt {i + 1} · {'Original' if i == 0 else 'Repaired'}" for i in range(len(attempts))]
        for panel, (i, attempt) in zip(st.tabs(labels), enumerate(attempts)):
            with panel:
                render_attempt(attempt, i)
    else:
        st.info("No execution record is available. Check the validation stage and message above.")
    download_json("Download validation bundle", validation, "agent4_validation.json", "validation_download")
