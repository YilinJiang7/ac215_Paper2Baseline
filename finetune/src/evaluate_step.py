"""Pipeline evaluation step: run the existing evaluation scripts on a model and upload the results.

Runs evaluate.py (base vs tuned on the fixed 61-unit test set of finetune-v1) and
then judge_evaluation.py on the same directory, exactly as a manual run does
(docs/hezi_evaluation.md), and uploads the directory to GCS for the gate step.

    python src/evaluate_step.py --tune-result /tmp/inputs/result.json --out-uri gs://.../evaluations/<run>
    python src/evaluate_step.py --tuned-model projects/.../endpoints/... --out-root gs://.../evaluations

The test set stays the finetune-v1 test split even when the model was trained on
a newer dataset, so every candidate is scored on the same units. A model that
fails some predictions or judgments is not an error here: each script is
resumed once to retry transient failures, and what still fails is counted by the
gate (success_rate, judge_errors). Only missing outputs fail the step.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from pipeline_steps import ROOT, read_text, upload_dir

TEST_DATASET = "gs://paper2baseline-data-2026/datasets/finetune-v1"


def json_arg(value: str) -> dict:
    """A JSON object given inline (pipeline parameter) or as a file path."""
    value = value.strip()
    return json.loads(value if value.startswith("{") else Path(value).read_text())


def tuned_model_from(result: str) -> str:
    """The endpoint written by tune.py --output (inline JSON or file)."""
    result = json_arg(result)
    if result.get("state") != "JOB_STATE_SUCCEEDED" or not result.get("endpoint"):
        raise SystemExit(f"tuning result has no usable endpoint: {result}")
    return result["endpoint"]


def run_name(tuned_model: str) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return f"{stamp}-{tuned_model.rstrip('/').rsplit('/', 1)[-1]}"


def _script(args: list[str]) -> int:
    print("$", " ".join(args), flush=True)
    return subprocess.run([sys.executable, *args], cwd=ROOT).returncode


def evaluate(tuned_model: str, out_dir: Path, split_file: Path, test_dataset: str = TEST_DATASET,
             workers: int = 4, judge_workers: int = 8) -> None:
    common = ["--dataset", "test", "--tuned-model", tuned_model, "--split", str(split_file),
              "--labels", f"{test_dataset}/labels/unit_v1", "--units", f"{test_dataset}/units/outline_v1",
              "--workers", str(workers), "--out", str(out_dir)]
    if _script(["src/evaluate.py", *common]) != 0 and (out_dir / "config.json").exists():
        _script(["src/evaluate.py", *common, "--resume"])  # retry failed predictions once
    if not (out_dir / "summary.json").exists():
        raise SystemExit("evaluate.py wrote no summary.json")

    judge = ["src/judge_evaluation.py", "--evaluation", str(out_dir), "--workers", str(judge_workers)]
    if _script(judge) != 0:
        _script(judge)  # rerunning retries failed judgments and keeps the successful ones
    if not (out_dir / "judge_summary.json").exists():
        raise SystemExit("judge_evaluation.py wrote no judge_summary.json")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser()
    model = ap.add_mutually_exclusive_group(required=True)
    model.add_argument("--tune-result", help="result written by the tune step (JSON text or file)")
    model.add_argument("--tuned-model", help="evaluate this endpoint instead (no tuning run)")
    out = ap.add_mutually_exclusive_group(required=True)
    out.add_argument("--out-uri", help="gs:// prefix for the evaluation directory")
    out.add_argument("--out-root", help="gs:// folder; the run goes in <root>/<UTC stamp>-<endpoint id>")
    ap.add_argument("--test-dataset", default=TEST_DATASET)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--judge-workers", type=int, default=8)
    ap.add_argument("--eval-uri-output", help="pipeline output file: the gs:// prefix of the results")
    a = ap.parse_args(argv)

    tuned = a.tuned_model or tuned_model_from(a.tune_result)
    out_uri = a.out_uri or f"{a.out_root.rstrip('/')}/{run_name(tuned)}"
    split_text = read_text(f"{a.test_dataset}/split.json")
    if split_text is None:
        raise SystemExit(f"no split.json in {a.test_dataset}")
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "split.json").write_text(split_text)
        out_dir = tmp / "evaluation"
        evaluate(tuned, out_dir, tmp / "split.json", a.test_dataset, a.workers, a.judge_workers)
        n = upload_dir(out_dir, out_uri)
    print(f"uploaded {n} files to {out_uri}")
    if a.eval_uri_output:
        Path(a.eval_uri_output).parent.mkdir(parents=True, exist_ok=True)
        Path(a.eval_uri_output).write_text(out_uri)


if __name__ == "__main__":
    main()
