"""Quality gate for a retrained unit summarizer: deploy only if it passes every check.

Reads the two files written by the evaluation step on the fixed 61-unit test set
(evaluate.py -> summary.json, judge_evaluation.py -> judge_summary.json) and
compares the tuned model with fixed thresholds and with the base model of the
same run. The thresholds were set from the evaluated v1 model so that v1 passes
with a margin and a clear regression does not (docs/ML_WORKFLOW.md).

    python src/gate.py --evaluation data/evaluation/test-new
    python src/gate.py --evaluation gs://.../evaluations/<run> --out gate.json
    python src/gate.py --evaluation ... --override summary_faithfulness_mean=4.95   # demo: block v1

The gate always exits 0 when it could read the files; the decision is in
gate.json and in --passed-output ("true"/"false"), which the pipeline branches on.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

# name -> (summary file, group, metric, comparison, threshold)
# group: all_attempts / all_candidates count every unit (a failure counts against
# the model); paired_successes compares only units where both models answered.
# threshold "base" means: at least the base model's value in the same run.
CHECKS: dict[str, tuple[str, str, str, str, float | str]] = {
    "success_rate": ("summary", "all_attempts", "success_rate", ">=", 0.95),
    "fact_quote_valid_rate": ("summary", "paired_successes", "fact_quote_valid_rate", ">=", 0.75),
    "fact_support_rate": ("judge", "paired_successes", "fact_support_rate", ">=", 0.93),
    "summary_faithfulness_mean": ("judge", "paired_successes", "summary_faithfulness_mean", ">=", 4.5),
    "key_detail_coverage_mean": ("judge", "paired_successes", "key_detail_coverage_mean", ">=", "base"),
    "teacher_tag_f1_micro": ("summary", "paired_successes", "teacher_tag_f1_micro", ">=", "base"),
    "judge_errors": ("judge", "all_candidates", "judge_errors", "==", 0),
}


def _metrics(summary: dict, judge: dict, source: str, group: str) -> dict[str, dict]:
    if source == "summary":
        return summary["deterministic"][group] if "deterministic" in summary else summary[group]
    return judge[group]


def check(summary: dict, judge: dict | None, overrides: dict[str, float] | None = None) -> dict:
    """Apply every check; a missing value fails its check instead of passing silently."""
    overrides = overrides or {}
    unknown = set(overrides) - set(CHECKS)
    if unknown:
        raise ValueError(f"unknown checks in overrides: {sorted(unknown)}")
    results = []
    for name, (source, group, metric, op, threshold) in CHECKS.items():
        threshold = overrides.get(name, threshold)
        value = base = None
        if source == "summary" or judge is not None:
            try:
                variants = _metrics(summary, judge or {}, source, group)
                value = variants["tuned"].get(metric)
                base = variants["base"].get(metric)
            except KeyError:
                pass
        limit = base if threshold == "base" else threshold
        if value is None or limit is None:
            passed = False
        elif op == ">=":
            passed = value >= limit
        else:
            passed = value == limit
        results.append({"check": name, "metric": f"{group}.tuned.{metric}", "value": value, "op": op,
                        "threshold": threshold, "limit": limit, "base_value": base, "passed": passed})
    return {
        "passed": all(r["passed"] for r in results),
        "checks": results,
        "overrides": overrides,
        "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def _read(location: str, name: str) -> dict | None:
    if location.startswith("gs://"):
        from pipeline_steps import read_text
        text = read_text(f"{location.rstrip('/')}/{name}")
    else:
        path = Path(location) / name
        text = path.read_text(encoding="utf-8") if path.exists() else None
    return json.loads(text) if text else None


def _override(s: str) -> tuple[str, float]:
    name, _, value = s.partition("=")
    if not value:
        raise argparse.ArgumentTypeError(f"expected name=value, got {s!r}")
    return name.strip(), float(value)


def parse_overrides(items: list[str]) -> dict[str, float]:
    """Accepts name=value items; an item may also be a JSON object (pipeline parameter)."""
    out: dict[str, float] = {}
    for item in items:
        item = item.strip()
        if not item:
            continue
        if item.startswith("{"):
            out.update({k: float(v) for k, v in json.loads(item).items()})
        else:
            name, value = _override(item)
            out[name] = value
    return out


def report(result: dict) -> str:
    lines = [f"gate: {'PASSED' if result['passed'] else 'BLOCKED'}"]
    for r in result["checks"]:
        limit = "missing" if r["limit"] is None else f"{r['limit']:.3f}"
        value = "missing" if r["value"] is None else f"{r['value']:.3f}"
        lines.append(f"  {'ok  ' if r['passed'] else 'FAIL'} {r['check']:<26} {value} {r['op']} {limit}"
                     + ("  (base)" if r["threshold"] == "base" else ""))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--evaluation", required=True, help="local directory or gs:// prefix of an evaluation run")
    ap.add_argument("--override", action="append", default=[], help="name=value, e.g. summary_faithfulness_mean=4.95")
    ap.add_argument("--out", help="write the decision here (local path or gs:// URI); "
                                  "default for a gs:// evaluation: <evaluation>/gate.json")
    ap.add_argument("--passed-output", help="pipeline output file: 'true' or 'false'")
    ap.add_argument("--gate-uri-output", help="pipeline output file: where the decision was written")
    a = ap.parse_args(argv)

    summary = _read(a.evaluation, "summary.json")
    if summary is None:
        print(f"no summary.json in {a.evaluation}", file=sys.stderr)
        return 2
    result = check(summary, _read(a.evaluation, "judge_summary.json"), parse_overrides(a.override))
    result["evaluation"] = a.evaluation
    result["tuned_model"] = summary.get("tuned_model") or (_read(a.evaluation, "config.json") or {}).get("tuned_model")
    print(report(result))

    text = json.dumps(result, indent=2) + "\n"
    if not a.out and a.evaluation.startswith("gs://"):
        a.out = f"{a.evaluation.rstrip('/')}/gate.json"  # next to the results it judged
    if a.out and a.out.startswith("gs://"):
        from pipeline_steps import _bucket, _split
        _bucket(a.out).blob(_split(a.out)[1]).upload_from_string(text, content_type="application/json")
    elif a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(text)
    if a.gate_uri_output:
        Path(a.gate_uri_output).parent.mkdir(parents=True, exist_ok=True)
        Path(a.gate_uri_output).write_text(a.out or "")
    if a.passed_output:
        Path(a.passed_output).parent.mkdir(parents=True, exist_ok=True)
        Path(a.passed_output).write_text("true" if result["passed"] else "false")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
