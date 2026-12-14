"""Evaluate a candidate on fresh uploads and promote it after a passing shadow test."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path

from model_registry import REGISTRY_URI, _blob, load, now, save
from retrain_data import UPLOADS_URI, list_uploads, select_new

PAPER_COUNT = 10
MIN_IMPROVEMENTS = {
    "summary_faithfulness_mean": Fraction("0.2"),
    "key_detail_coverage_mean": Fraction("0.2"),
    "fact_support_rate": Fraction("0.05"),
    "success_rate": Fraction("0.05"),
}
VARIANTS = ("production", "candidate")
JUDGE_MODEL = "gemini-3.8-flash"
RUBRIC_VERSION = "eval_shadow_judge_v1"


def paper_scores(rows: list[dict]) -> dict:
    """Keep integer counts so equality and threshold comparisons are exact."""
    return {
        "attempted": len(rows),
        "succeeded": sum(row["success"] for row in rows),
        "judged": sum("summary_faithfulness" in row for row in rows),
        "faithfulness": sum(row.get("summary_faithfulness", 0) for row in rows),
        "coverage": sum(row.get("key_detail_coverage", 0) for row in rows),
        "facts": sum(len(row.get("fact_checks", [])) for row in rows),
        "supported": sum(check["supported"] for row in rows for check in row.get("fact_checks", [])),
    }


def compare(papers: list[dict]) -> dict:
    """Score semantic quality on paired outputs and success on all attempts."""
    def metrics(variant: str) -> dict:
        scores = [paper[variant] for paper in papers]
        judged = sum(row["judged"] for row in scores)
        facts = sum(row["facts"] for row in scores)
        return {
            "summary_faithfulness_mean": Fraction(sum(row["faithfulness"] for row in scores), judged) if judged else None,
            "key_detail_coverage_mean": Fraction(sum(row["coverage"] for row in scores), judged) if judged else None,
            "fact_support_rate": Fraction(sum(row["supported"] for row in scores), facts) if facts else None,
            "success_rate": Fraction(sum(Fraction(row["succeeded"], row["attempted"]) for row in scores), len(scores)),
        }

    old, new = (metrics(variant) for variant in VARIANTS)
    checks = {}
    for metric, threshold in MIN_IMPROVEMENTS.items():
        before, after = old[metric], new[metric]
        delta = None if before is None or after is None else after - before
        checks[metric] = {
            "production": None if before is None else float(before),
            "candidate": None if after is None else float(after),
            "delta": None if delta is None else float(delta),
            "min_improvement": float(threshold),
            "non_regression": delta is not None and delta >= 0,
            "improved": delta is not None and delta >= threshold,
        }
    return {
        "passed": all(check["non_regression"] for check in checks.values())
        and any(check["improved"] for check in checks.values()),
        "metrics": checks,
    }


def evaluate_paper(paper_id: str, models: dict) -> dict:
    import pymupdf
    from agent1.run import UNIT_THINKING, step1, step2
    from agent1.unit_prompt import build_unit_prompt, paper_context

    from judge_evaluation import judge_one

    pdf = _blob(f"{UPLOADS_URI}/{paper_id}.pdf").download_as_bytes()
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        title, _, units = step1(doc, paper_id)
    context = paper_context(units, title)
    units = [unit for unit in units if not unit["skip"]]
    if not units:
        raise RuntimeError(f"No summarizable units in {paper_id}")

    outputs = {variant: step2(units, context, models[variant], UNIT_THINKING) for variant in VARIANTS}

    def judge_pair(unit: dict) -> dict:
        rows = {}
        uid = unit["unit_id"]
        paired = all(uid in outputs[variant] for variant in VARIANTS)
        item = {"unit": unit, "reference_kind": "source",
                "gold": {"prompt": build_unit_prompt(unit, context)}}
        for variant in VARIANTS:
            row = {"success": uid in outputs[variant]}
            if paired:
                prediction = {"unit_id": uid, "variant": variant, "output": outputs[variant][uid]}
                result = judge_one(item, prediction, JUDGE_MODEL)
                if result["status"] != "ok":
                    result = judge_one(item, prediction, JUDGE_MODEL)
                if result["status"] != "ok":
                    raise RuntimeError(f"Could not judge {uid} for {variant}")
                row.update(result["judgment"])
            rows[variant] = row
        return rows

    with ThreadPoolExecutor(max_workers=4) as pool:
        pairs = list(pool.map(judge_pair, units))
    return {variant: paper_scores([pair[variant] for pair in pairs]) for variant in VARIANTS}


def kubectl(namespace: str, *args: str) -> str:
    return subprocess.run(["kubectl", "-n", namespace, *args], check=True,
                          text=True, stdout=subprocess.PIPE).stdout


def set_approved_model(namespace: str, old: str, new: str) -> None:
    config = json.loads(kubectl(namespace, "get", "configmap", "approved-model", "-o", "json"))
    current = config["data"]["AGENT1_UNIT_MODEL"]
    if current not in (old, new):
        raise RuntimeError("Approved endpoint differs from both registry endpoints")
    if current != new:
        patch = [
            {"op": "test", "path": "/metadata/resourceVersion", "value": config["metadata"]["resourceVersion"]},
            {"op": "replace", "path": "/data/AGENT1_UNIT_MODEL", "value": new},
        ]
        kubectl(namespace, "patch", "configmap", "approved-model", "--type=json", "-p", json.dumps(patch))


def rollout(namespace: str, run_id: str) -> None:
    # A stable pod-template annotation makes a retry continue the same rollout.
    patch = {"spec": {"template": {"metadata": {"annotations": {"paper2baseline/shadow-promotion": run_id}}}}}
    kubectl(namespace, "patch", "deployment", "paper-processor", "--type=merge", "-p", json.dumps(patch))
    kubectl(namespace, "rollout", "status", "deployment/paper-processor", "--timeout=12m")


def deploy(namespace: str, old: str, new: str, run_id: str) -> None:
    set_approved_model(namespace, old, new)
    try:
        rollout(namespace, run_id)
    except subprocess.CalledProcessError:
        set_approved_model(namespace, new, old)
        rollout(namespace, f"{run_id}-rollback")
        raise


def save_report(uri: str, report: dict) -> None:
    from google.api_core.exceptions import PreconditionFailed

    blob = _blob(uri)
    try:
        blob.upload_from_string(json.dumps(report, indent=2) + "\n",
                                content_type="application/json", if_generation_match=0)
    except PreconditionFailed:
        if json.loads(blob.download_as_text()) != report:
            raise RuntimeError(f"A different shadow report already exists at {uri}") from None


def run(registry: str, namespace: str, apply: bool) -> dict:
    record, generation = load(registry)
    if not record or not record.get("candidate"):
        return {"status": "no_candidate"}

    candidate = record["candidate"]
    models = {variant: record[variant]["endpoint"] for variant in VARIANTS}
    shadow = candidate.get("shadow")
    if shadow is None:
        papers = select_new(list_uploads(), candidate["created_at"],
                            set(candidate.get("new_papers", [])), set())[:PAPER_COUNT]
        if len(papers) < PAPER_COUNT:
            return {"status": "waiting", "papers": len(papers), "required": PAPER_COUNT}
        shadow = {"paper_ids": [paper["paper_id"] for paper in papers]}
    if shadow.get("rubric") != RUBRIC_VERSION:
        identity = [models, candidate["created_at"], shadow["paper_ids"], RUBRIC_VERSION]
        run_id = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:24]
        shadow = {**shadow, "run_id": run_id, "rubric": RUBRIC_VERSION, "scores": {}}
        candidate = {**candidate, "shadow": shadow}
        record = {**record, "candidate": candidate}
        generation = save(record, generation, registry)

    for paper_id in shadow["paper_ids"]:
        if paper_id not in shadow["scores"]:
            shadow["scores"][paper_id] = evaluate_paper(paper_id, models)
            generation = save(record, generation, registry)

    decision = compare([shadow["scores"][paper_id] for paper_id in shadow["paper_ids"]])
    report_uri = f"{registry.rsplit('/', 1)[0]}/shadow/{shadow['run_id']}/report.json"
    report = {"status": "passed" if decision["passed"] else "rejected", "models": models,
              "judge_model": JUDGE_MODEL, "shadow": shadow, **decision}
    save_report(report_uri, report)
    report = {**report, "report_uri": report_uri}
    if not apply:
        return report

    if decision["passed"]:
        deploy(namespace, models["production"], models["candidate"], shadow["run_id"])
        production = {**candidate, "promoted_at": now(), "shadow_report": report_uri, "shadow_decision": decision}
        prior = {**record["production"], "status": "superseded"}
        report["status"] = "promoted"
    else:
        production = record["production"]
        prior = {**candidate, "status": "rejected", "rejected_at": now(), "shadow_report": report_uri, "shadow_decision": decision}
    save({**record, "production": production, "candidate": None,
          "history": [*record.get("history", []), prior]}, generation, registry)
    return report


def check_endpoints(registry: str) -> None:
    """Check both Vertex endpoints with synthetic input before evaluating uploads."""
    from agent1 import llm
    from google.genai import types

    record, _ = load(registry)
    if not record or not record.get("candidate"):
        raise RuntimeError("No candidate model is registered")
    for variant in VARIANTS:
        endpoint = record[variant]["endpoint"]
        response = llm.client(llm.location_for(endpoint)).models.generate_content(
            model=endpoint,
            contents="Reply with the word OK.",
            config=types.GenerateContentConfig(max_output_tokens=64, temperature=0),
        )
        if not response.text:
            raise RuntimeError(f"{variant} endpoint returned no text")
        print(f"{variant} endpoint responded: {endpoint}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", default=REGISTRY_URI)
    parser.add_argument("--namespace", default="paper2baseline")
    parser.add_argument("--output", help="write the decision JSON to this file")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="apply the promotion or rejection to production")
    mode.add_argument("--check-endpoints", action="store_true", help="check endpoints before evaluating uploads")
    args = parser.parse_args()
    if args.check_endpoints:
        check_endpoints(args.registry)
    result = json.dumps(run(args.registry, args.namespace, args.apply), indent=2)
    if args.output:
        Path(args.output).write_text(result + "\n")
    print(result)


if __name__ == "__main__":
    main()
