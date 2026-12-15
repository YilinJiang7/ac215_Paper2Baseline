"""Upload saved evaluation metrics, comparison table and artifacts to W&B.

uv run python src/log_evaluation.py --evaluation data/evaluation/gold-12
No model calls. Requires W&B login with write access to the selected entity.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from evaluate import digest, json_lines, write_json


def flatten(value: dict, prefix: str = "") -> dict:
    result = {}
    for key, item in value.items():
        name = f"{prefix}/{key}" if prefix else key
        if isinstance(item, dict):
            result.update(flatten(item, name))
        elif isinstance(item, (int, float, bool)):
            result[name] = item
    return result


def log(evaluation: Path, entity: str, project: str, mode: str = "online", base_url: str | None = None,
        name: str | None = None):
    import wandb

    config = json.loads((evaluation / "config.json").read_text(encoding="utf-8"))
    teacher = config.get("reference_kind") == "teacher"
    inputs = json.loads((evaluation / "inputs.json").read_text(encoding="utf-8"))
    predictions_text = (evaluation / "predictions.jsonl").read_text(encoding="utf-8")
    predictions = json_lines(predictions_text)
    judgments_path = evaluation / "judgments.jsonl"
    judgments = {}
    if judgments_path.exists():
        for row in json_lines(judgments_path.read_text(encoding="utf-8")):
            judgments[(row["unit_id"], row["variant"])] = row
    if (evaluation / "judge_config.json").exists():
        config["judge"] = json.loads((evaluation / "judge_config.json").read_text(encoding="utf-8"))
    deterministic = json.loads((evaluation / "summary.json").read_text(encoding="utf-8"))
    semantic = {}
    metrics = flatten(deterministic, "deterministic")
    if (evaluation / "judge_summary.json").exists():
        semantic = json.loads((evaluation / "judge_summary.json").read_text(encoding="utf-8"))
        metrics.update(flatten(semantic, "judge"))
    model_table = wandb.Table(columns=["variant", "requested_units", "valid_outputs", "invalid_attempts",
                                      "inference_pairs", "judge_pairs", "fact_quote_valid_rate",
                                      "teacher_tag_f1" if teacher else "tag_f1", "latency_seconds", "summary_faithfulness_1_to_5",
                                      "detail_coverage_1_to_5", "fact_support_rate",
                                      "teacher_fact_agreement_coverage_rate" if teacher else "gold_fact_coverage_rate"])
    for variant in ("base", "tuned"):
        d = deterministic["paired_successes"][variant]
        s = semantic.get("paired_successes", {}).get(variant, {})
        history = deterministic.get("request_history", {}).get("per_variant", {}).get(variant, {})
        all_results = deterministic["all_attempts"][variant]
        model_table.add_data(variant, config["unit_count"], all_results["successes"],
                             history.get("invalid_outputs", all_results["invalid_outputs"]),
                             deterministic["paired_success_count"], semantic.get("paired_success_count"),
                             d["fact_quote_valid_rate"], d["teacher_tag_f1_micro" if teacher else "tag_f1_micro"], d["mean_success_latency_seconds"],
                             s.get("summary_faithfulness_mean"), s.get("key_detail_coverage_mean"),
                             s.get("fact_support_rate"), s.get("teacher_fact_agreement_coverage_rate" if teacher else "gold_fact_coverage_rate"))
    # A new upload gets a distinct run, even when adding a judge to the same inference outputs.
    table = wandb.Table(columns=["unit_id", "paper_id", "source_text", "teacher_reference" if teacher else "human_reference", "base", "tuned"])
    by_key = {(r["unit_id"], r["variant"]): r for r in predictions}
    for item in inputs:
        uid = item["unit"]["unit_id"]
        values = []
        for variant in ("base", "tuned"):
            values.append(json.dumps({"prediction": by_key.get((uid, variant)),
                                      "judge": judgments.get((uid, variant))}, ensure_ascii=False))
        table.add_data(uid, item["gold"]["paper_id"], item["unit"]["text"],
                       json.dumps(item["gold"], ensure_ascii=False), *values)
    settings = wandb.Settings(base_url=base_url) if base_url else wandb.Settings()
    with wandb.init(entity=entity, project=project, job_type="evaluation", mode=mode,
                    name=name or evaluation.name, config=config, dir=str(evaluation.resolve()), settings=settings) as run:
        run.summary.update(metrics)
        run.summary["predictions_sha256"] = digest(predictions_text)
        run.log({"comparison": table, "model_metrics": model_table, **metrics})
        artifact = wandb.Artifact(f"evaluation-{run.id}", type="evaluation")
        for name in ("config.json", "inputs.json", "predictions.jsonl", "prediction_attempts.jsonl", "summary.json", "judge_config.json",
                     "judgments.jsonl", "judge_summary.json"):
            if (evaluation / name).exists():
                artifact.add_file(str(evaluation / name), name=name)
        # Include implementation as it can be uncommitted when an experiment runs.
        for name in ("evaluate.py", "eval_metrics.py", "judge_evaluation.py", "log_evaluation.py",
                     "prompts/eval_judge_v1.txt", "prompts/eval_test_judge_v1.txt"):
            artifact.add_file(str(Path(__file__).parent / name), name=f"source/{name}")
        run.log_artifact(artifact)
        url = run.url if mode == "online" else None
        write_json(evaluation / "wandb_upload.json", {"id": run.id, "entity": entity, "project": project,
                                                     "mode": mode, "url": url, "name": run.name})
    print(f"W&B {mode}: {url or evaluation}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evaluation", type=Path, required=True)
    parser.add_argument("--entity", default="ylesia2002-harvard-university")
    parser.add_argument("--project", default="paper2baseline")
    parser.add_argument("--mode", choices=("online", "offline"), default="online")
    parser.add_argument("--name", help="display name for the new W&B run")
    parser.add_argument("--base-url", help="API host, not the project's browser URL; defaults to W&B SDK configuration")
    args = parser.parse_args()
    log(args.evaluation, args.entity, args.project, args.mode, args.base_url, args.name)


if __name__ == "__main__":
    main()
