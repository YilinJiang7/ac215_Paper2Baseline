"""Agent 4, evaluation step: decide what one execution of the generated code means.

The Code Runner executes Agent 3's code and records what happened in
`executions/<run_id>/<execution_id>/result.json`. It does not judge. Next to the
result it keeps a copy of the card that describes the data it used,
`dataset_card.json`. This module reads both from the shared data folder,
together with the Paper Skill, and writes one evaluation report:

    DATA_ROOT/evaluations/<run_id>/<execution_id>.json

The report says whether the run counts as working (`verdict`), whether Agent 3
should revise the code (`needs_repair`) and what to change (`suggestions`).

Order of checks:
1. Rules, no model call: an execution that did not succeed, or that wrote no
   usable metrics, is decided from the runner's record alone. A codebase whose
   generation metadata says `metrics_expected: false` may finish without metrics.
2. Rules: how far the metrics can be compared with the paper follows from the
   dataset card's `mode`; a trivial baseline is computed from its label counts.
3. One model call, only for a run that succeeded with metrics: are the numbers
   plausible? Which facts of the paper report the matching numbers?

The report is not written into `generated/<run_id>/`: the runner copies that
folder into the sandbox and hashes it, so an extra file would change the code hash.
"""
from __future__ import annotations

import json
import logging
import math
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import skills
from .llm import LLMClient

logger = logging.getLogger(__name__)

SCHEMA_VERSION = "evaluation_v1"
PROMPT_VERSION = "result_eval_v1"
PROMPTS_DIR = Path(__file__).resolve().parent / "prompts" / "evaluation"
ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")

# Runner statuses (runner/src/result.py, schema execution_v1).
UNFINISHED = {"queued", "installing", "running"}
# status -> (stage that failed, reason, suggestion for Agent 3)
FAILURES: dict[str, tuple[str, str, str]] = {
    "failed": (
        "run",
        "The program exited with an error.",
        "Fix the runtime error shown in error_summary.",
    ),
    "timeout": (
        "run",
        "The program did not finish within the time limit.",
        "Make the default run finish quickly on a CPU: fewer epochs or steps, smaller model or batch count.",
    ),
    "install_failed": (
        "install",
        "The dependencies could not be installed.",
        "Fix the dependency list: check package names and version pins against error_summary.",
    ),
    "invalid_spec": (
        "spec",
        "The runner found no way to start the program.",
        "Provide an entry command in _generation_metadata.json or a main.py at the root of the codebase.",
    ),
}
COMPARABILITY = {
    "paper_dataset_subset": "same_dataset_subset",
    "substitute_dataset": "substitute_dataset",
    "synthetic": "not_comparable",
}
PAPER_RESOURCES = ("results", "experiments")  # where a Paper Skill keeps reported numbers
SPLIT_PRIORITY = ("test", "validation", "train")
MAX_SUGGESTIONS = 5
MAX_PAPER_FACTS = 5
MAX_OUTPUT_CHARS = 1500


class ExecutionNotFinished(RuntimeError):
    """The execution exists but the runner has not written its result yet."""


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _check_id(value: str, name: str) -> None:
    if not ID_PATTERN.match(value or ""):
        raise ValueError(f"{name} may only contain letters, digits, '_' and '-'")


# ------------------------------------------------------------------ inputs
def load_execution(run_id: str, execution_id: str | None = None) -> dict[str, Any]:
    """The runner's result for one execution; the newest one when no id is given."""
    _check_id(run_id, "run_id")
    run_dir = skills.DATA_ROOT / "executions" / run_id
    if execution_id is None:
        # Execution ids start with a UTC timestamp, so the last name is the newest.
        names = sorted(p.name for p in run_dir.iterdir() if p.is_dir()) if run_dir.is_dir() else []
        if not names:
            raise FileNotFoundError(f"No execution for run {run_id}")
        execution_id = names[-1]
    _check_id(execution_id, "execution_id")
    exec_dir = run_dir / execution_id
    result = _read_json(exec_dir / "result.json")
    if result is None:
        if (exec_dir / "status.json").is_file():
            raise ExecutionNotFinished(f"Execution {execution_id} of run {run_id} has not finished")
        raise FileNotFoundError(f"Unknown execution {execution_id} of run {run_id}")
    if result.get("status") in UNFINISHED:
        raise ExecutionNotFinished(f"Execution {execution_id} of run {run_id} has not finished")
    return result


def load_dataset_card(run_id: str, execution_id: str, dataset_id: str | None) -> dict[str, Any] | None:
    """The card of the dataset this execution used.

    The runner copies the card into the execution folder. That copy is read first:
    a revised codebase gets a new run_id while its dataset stays under the first
    run of the experiment, so `datasets/<run_id>/` of a revision is empty.
    Executions written before the runner made the copy fall back to that folder.
    """
    card = _read_json(skills.DATA_ROOT / "executions" / run_id / execution_id / "dataset_card.json")
    if card is not None:
        return card
    if not dataset_id or not ID_PATTERN.match(dataset_id):
        return None
    return _read_json(skills.DATA_ROOT / "datasets" / run_id / dataset_id / "dataset_card.json")


def load_generation_metadata(run_id: str) -> dict[str, Any]:
    return _read_json(skills.DATA_ROOT / "generated" / run_id / "_generation_metadata.json") or {}


def paper_evidence(paper_ids: list[str]) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """What the papers report, in the form shown to the model, plus an index of the facts.

    Every fact gets an id `<paper_id>:<resource>:<unit_id>:<n>`. The model cites
    ids; the index maps an id back to the fact text and the paper's own quote.
    """
    papers: list[dict[str, Any]] = []
    index: dict[str, dict[str, Any]] = {}
    for paper_id in paper_ids:
        try:
            manifest = skills.get_manifest(paper_id)
            resources = skills.load_resource_units(paper_id, list(PAPER_RESOURCES))
        except FileNotFoundError:
            logger.warning("Evaluation: Paper Skill %s not found, continuing without it", paper_id)
            continue
        sections, seen = [], set()
        for resource, units in resources.items():
            for unit in units:
                unit_id = str(unit.get("unit_id", ""))
                section = " > ".join(str(p) for p in unit.get("path", []))
                facts = []
                for n, fact in enumerate(unit.get("facts") or []):
                    text = fact.get("text") if isinstance(fact, dict) else None
                    if not text or (unit_id, text) in seen:  # a unit can appear under both resources
                        continue
                    seen.add((unit_id, text))
                    fact_id = f"{paper_id}:{resource}:{unit_id}:{n}"
                    index[fact_id] = {"paper_id": paper_id, "resource": resource, "section": section,
                                      "text": text, "quote": fact.get("quote", "")}
                    facts.append({"id": fact_id, "type": fact.get("type", ""), "text": text})
                if facts or unit.get("summary"):
                    sections.append({"resource": resource, "section": section,
                                     "summary": unit.get("summary", ""), "facts": facts})
        papers.append({"paper_id": paper_id, "title": manifest.get("title", ""), "sections": sections})
    return papers, index


# ------------------------------------------------------------------ rules
def numeric_metrics(raw: Any, prefix: str = "") -> tuple[dict[str, float], list[str]]:
    """Flatten the program's metrics file into name -> finite number.

    Returns the usable metrics and the names whose value is NaN, infinite or null.
    Nested objects become dotted names; strings, booleans and lists are ignored.
    """
    metrics: dict[str, float] = {}
    invalid: list[str] = []
    if not isinstance(raw, dict):
        return metrics, invalid
    for key, value in raw.items():
        name = f"{prefix}{key}"
        if isinstance(value, dict):
            nested, nested_invalid = numeric_metrics(value, f"{name}.")
            metrics.update(nested)
            invalid.extend(nested_invalid)
        elif value is None:
            invalid.append(name)
        elif isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        elif math.isfinite(value):
            metrics[name] = value
        else:
            invalid.append(name)
    return metrics, invalid


def comparability(card: dict[str, Any] | None) -> str:
    """How far the metrics can be compared with the paper, from the dataset card's mode."""
    return COMPARABILITY.get((card or {}).get("mode", ""), "unknown")


def trivial_baseline(card: dict[str, Any] | None) -> dict[str, Any] | None:
    """What a predictor that ignores the inputs scores, from the card's label statistics.

    Uses the test split when the card has one. For class labels: the share of the
    largest class (always predict it) and 1/number of classes. For a numeric
    target: its variance, which is the mean squared error of predicting the mean.
    """
    files = [f for f in (card or {}).get("files", []) if isinstance(f, dict) and f.get("label_stats")]
    files.sort(key=lambda f: SPLIT_PRIORITY.index(f.get("split")) if f.get("split") in SPLIT_PRIORITY
               else len(SPLIT_PRIORITY))
    for info in files:
        for label, stats in info["label_stats"].items():
            if not isinstance(stats, dict):
                continue
            base = {"file": info.get("path", ""), "split": info.get("split", ""), "label": label}
            counts = stats.get("counts")
            if stats.get("kind") == "classes" and isinstance(counts, dict) and sum(counts.values()) > 0:
                total = sum(counts.values())
                return {**base, "kind": "classes", "n_classes": len(counts),
                        "majority_accuracy": round(max(counts.values()) / total, 4),
                        "chance_accuracy": round(1 / len(counts), 4)}
            if stats.get("kind") == "numeric" and isinstance(stats.get("variance"), (int, float)):
                return {**base, "kind": "numeric", "target_mean": stats.get("mean"),
                        "mse_of_predicting_mean": stats["variance"]}
    return None


def dataset_summary(card: dict[str, Any] | None) -> dict[str, Any] | None:
    """The part of the dataset card that Agent 3 needs to read the data correctly."""
    if not card:
        return None
    requirement = card.get("requirement") if isinstance(card.get("requirement"), dict) else {}
    return {
        "dataset_id": card.get("dataset_id"),
        "mode": card.get("mode"),
        "source": card.get("source", ""),
        "task": requirement.get("task", ""),
        "files": [{"path": f.get("path"), "format": f.get("format"), "split": f.get("split"),
                   "rows": f.get("rows"), "columns": f.get("columns", [])}
                  for f in card.get("files", []) if isinstance(f, dict)],
        "notes": card.get("notes", []),
    }


def _run_phase(result: dict[str, Any]) -> dict[str, Any]:
    return next((p for p in result.get("phases", []) if isinstance(p, dict) and p.get("name") == "run"), {})


# ------------------------------------------------------------------ model
def _judge(llm: LLMClient, purpose: str, result: dict[str, Any], metrics: dict[str, float],
           dataset: dict[str, Any] | None, compare: str, baseline: dict[str, Any] | None,
           papers: list[dict[str, Any]], index: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """One model call for a run that succeeded with metrics; the answer is checked before use."""
    phase = _run_phase(result)
    user = json.dumps(
        {
            "experiment_purpose": purpose,
            "execution": {
                "command": phase.get("command"),
                "duration_s": phase.get("duration_s"),
                "output_tail": str((phase.get("tails") or {}).get("stdout", ""))[-MAX_OUTPUT_CHARS:],
            },
            "metrics": metrics,
            "dataset": dataset,
            "comparability": compare,
            "baseline": baseline,
            "paper": papers,
        },
        ensure_ascii=False,
    )
    system = (PROMPTS_DIR / f"{PROMPT_VERSION}.txt").read_text(encoding="utf-8")
    answer = llm.json(system, user, temperature=0.0)

    verdict = answer.get("verdict")
    if verdict not in {"ok", "suspicious"}:
        verdict = "suspicious"  # an answer we cannot read is not a pass
    suggestions = []
    if verdict == "suspicious" and isinstance(answer.get("suggestions"), list):
        suggestions = [s.strip() for s in answer["suggestions"] if isinstance(s, str) and s.strip()]
    reported = []
    for item in answer.get("paper_reported") or []:
        # Keep only facts that exist in the Paper Skill; attach the paper's own quote.
        fact = index.get(item.get("fact_id")) if isinstance(item, dict) else None
        if fact is None or any(r["fact_id"] == item["fact_id"] for r in reported):
            continue
        reported.append({"fact_id": item["fact_id"], "metric": str(item.get("metric", "")),
                         "value": str(item.get("value", "")), **fact})
    reason = answer.get("reason")
    return {
        "verdict": verdict,
        "reason": reason.strip() if isinstance(reason, str) else "",
        "suggestions": suggestions[:MAX_SUGGESTIONS],
        "paper_reported": reported[:MAX_PAPER_FACTS],
    }


# ------------------------------------------------------------------ entry point
def evaluate_execution(run_id: str, execution_id: str | None = None,
                       llm: LLMClient | None = None) -> dict[str, Any]:
    """Evaluate one finished execution, save the report and return it.

    Raises FileNotFoundError for an unknown run or execution, ExecutionNotFinished
    while the runner is still working, ValueError for an unsafe id.
    """
    result = load_execution(run_id, execution_id)
    execution_id = str(result.get("execution_id") or execution_id)
    _check_id(execution_id, "execution_id")
    status = str(result.get("status", ""))
    card = load_dataset_card(run_id, execution_id, result.get("dataset_id"))
    metadata = load_generation_metadata(run_id)
    dataset = dataset_summary(card)

    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "execution_id": execution_id,
        "code_sha256": result.get("code_sha256"),
        "code_revision": result.get("code_revision"),
        "execution_status": status,
        "verdict": "inconclusive",
        "needs_repair": False,
        "failed_stage": None,
        "reason": "",
        "suggestions": [],
        "error_summary": result.get("error_summary", ""),
        "metrics": {},
        "invalid_metrics": [],
        "metrics_expected": metadata.get("metrics_expected"),
        "comparability": comparability(card),
        "baseline": trivial_baseline(card),
        "paper_reported": [],
        "dataset": dataset,
        "evaluated_by": "rules",
        "prompt_version": None,
        "model": None,
    }

    if status in FAILURES:
        stage, reason, suggestion = FAILURES[status]
        message = str(result.get("message", "")).strip()
        report.update(verdict="failed", failed_stage=stage, suggestions=[suggestion],
                      reason=f"{reason} ({message})" if message else reason)
        if stage == "run" and dataset and dataset["files"]:
            listing = "; ".join(f"{f['path']} with columns {f['columns']}" for f in dataset["files"])
            report["suggestions"].append(f"The data folder holds exactly these files: {listing}.")
    elif status != "succeeded":
        # "error" means the runner itself broke. That says nothing about the code,
        # so Agent 3 is not asked to change it.
        report.update(failed_stage="runner",
                      reason=f"The runner could not complete this execution ({result.get('message', '')}).")
    else:
        metrics, invalid = numeric_metrics(result.get("metrics_raw"))
        report.update(metrics=metrics, invalid_metrics=invalid)
        if invalid:
            report.update(
                verdict="suspicious",
                reason=f"These metrics are not finite numbers: {', '.join(invalid)}.",
                suggestions=[("Find where the value becomes NaN or infinite: learning rate, loss terms, "
                              "division by zero or an empty data split.")],
            )
        elif not metrics and metadata.get("metrics_expected") is False:
            # Agent 3 declared that this codebase does not evaluate anything (for
            # example a utility), so a clean exit without metrics is the expected outcome.
            report.update(
                verdict="ok",
                reason="The program finished. Its metadata says metrics_expected is false, "
                       "so no metrics file is required.",
            )
        elif not metrics:
            detail = result.get("metrics_error") or "no numeric values in the metrics file"
            path = (result.get("spec") or {}).get("metrics_path", "metrics.json")
            report.update(
                verdict="suspicious",
                reason=f"The program finished but reported no numeric metrics ({detail}).",
                suggestions=[(f"Write the final metrics as a JSON object of numbers to {path} "
                              "in the working directory.")],
            )
        else:
            llm = llm or LLMClient()
            papers, index = paper_evidence(metadata.get("paper_ids") or [])
            judged = _judge(llm, metadata.get("experiment_purpose", ""), result, metrics, dataset,
                            report["comparability"], report["baseline"], papers, index)
            report.update(judged, evaluated_by="llm", prompt_version=PROMPT_VERSION,
                          model=getattr(llm, "model", None))

    report["needs_repair"] = report["verdict"] in {"failed", "suspicious"}
    report["created_at"] = datetime.now(timezone.utc).isoformat()

    out_path = skills.DATA_ROOT / "evaluations" / run_id / f"{execution_id}.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    logger.info(
        "Evaluation run=%s execution=%s status=%s verdict=%s evaluated_by=%s prompt=%s",
        run_id, execution_id, status, report["verdict"], report["evaluated_by"], report["prompt_version"],
    )
    return report
