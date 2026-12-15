"""Compare Agent 1 step 2 on human gold or the full held-out test set.

From finetune/: uv run python src/evaluate.py --out data/evaluation/first
Full test: add --dataset test --workers 4. Retry failures with --resume.
Use --validate-only first to check inputs without calling either model.
Outputs: inputs.json, config.json, predictions.jsonl, summary.json.
Undefined rates are null. Semantic faithfulness/coverage require separate judging.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import time
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from agent1 import llm
from agent1.run import TUNED_ENDPOINT
from agent1.unit_prompt import UNIT_VERSION, UnitOutput, system_prompt
from google.genai import types

from eval_metrics import aggregate, score

DATASET = "gs://paper2baseline-data-2026/datasets/finetune-v1"
SPLIT = Path(__file__).resolve().parents[2] / "finetune_data/dataset/finetune-v1/split.json"


def read_text(source: str) -> str:
    if source.startswith("gs://"):
        from google.cloud import storage
        bucket, key = source[5:].split("/", 1)
        return storage.Client(project=llm.PROJECT).bucket(bucket).blob(key).download_as_text()
    return Path(source).read_text(encoding="utf-8")


def json_lines(text: str) -> list[dict]:
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def load_inputs(gold_source: str, units_root: str, split: dict, limit: int = 0,
                *, records: list[dict] | None = None, reference_kind: str = "human_gold") -> list[dict]:
    gold = json_lines(read_text(gold_source)) if records is None else records
    if not gold:
        raise ValueError("Gold set is empty")
    seen, papers, inputs = set(), {}, []
    for record in gold:
        uid, pid = record["unit_id"], record["paper_id"]
        if uid in seen:
            raise ValueError(f"Duplicate gold unit: {uid}")
        seen.add(uid)
        if split.get(pid) != "test" or record.get("split") != "test":
            raise ValueError(f"Gold unit is not held-out test data: {uid}")
        if record.get("unit_version") != UNIT_VERSION:
            raise ValueError(f"Prompt version mismatch: {uid}")
        UnitOutput.model_validate(record["gold_output"])
        if reference_kind == "human_gold" and not record.get("review"):
            raise ValueError(f"Human review missing: {uid}")
        if pid not in papers:
            units = json_lines(read_text(f"{units_root.rstrip('/')}/{pid}.jsonl"))
            if len({u["unit_id"] for u in units}) != len(units):
                raise ValueError(f"Duplicate source units in {pid}")
            papers[pid] = {u["unit_id"]: u for u in units}
        unit = papers[pid][uid]
        if unit.get("paper_id") != pid or unit.get("skip") or not unit.get("text", "").strip():
            raise ValueError(f"Invalid source unit: {uid}")
        # The published prompt ends with the original outline_v1 unit text.
        # Never rebuild prompts using newer outline rules during this comparison.
        if not record["prompt"].endswith("\n\n" + unit["text"]):
            raise ValueError(f"Stored prompt/source text mismatch: {uid}")
        inputs.append({"gold": record, "unit": unit, "reference_kind": reference_kind})
    return inputs[:limit] if limit else inputs


def load_test_inputs(labels_root: str, units_root: str, split: dict, limit: int = 0) -> list[dict]:
    """Require exactly one published teacher label for every non-skipped test unit.

    `gold`/`gold_output` remain legacy internal field names; reference_kind and
    exported metric/table names distinguish teacher labels from human gold.
    """
    records = []
    for pid in sorted(p for p, assignment in split.items() if assignment == "test"):
        units = json_lines(read_text(f"{units_root.rstrip('/')}/{pid}.jsonl"))
        expected = {u["unit_id"] for u in units if not u.get("skip")}
        labels = json_lines(read_text(f"{labels_root.rstrip('/')}/{pid}.jsonl"))
        actual = [r["unit_id"] for r in labels]
        if len(set(actual)) != len(actual) or set(actual) != expected:
            raise ValueError(f"Incomplete or duplicate test labels for {pid}: missing={sorted(expected-set(actual))}, extra={sorted(set(actual)-expected)}")
        for label in labels:
            if label.get("paper_id") != pid:
                raise ValueError(f"Wrong paper in label file: {pid}")
            records.append({**label, "gold_output": label["output"], "review": {},
                            "reference_kind": "teacher", "missing_details": []})
    return load_inputs("", units_root, split, limit, records=records, reference_kind="teacher")


def request(model: str, prompt: str) -> tuple[str | None, dict]:
    response = llm.client(llm.location_for(model)).models.generate_content(
        model=model, contents=prompt,
        config=types.GenerateContentConfig(
            system_instruction=system_prompt(), response_mime_type="application/json",
            response_schema=UnitOutput, temperature=0,
            thinking_config=types.ThinkingConfig(thinking_level=types.ThinkingLevel.MINIMAL),
        ),
    )
    usage = response.usage_metadata
    return response.text, {
        "input_tokens": getattr(usage, "prompt_token_count", None),
        "output_tokens": getattr(usage, "candidates_token_count", None),
        "thinking_tokens": getattr(usage, "thoughts_token_count", None),
        "total_tokens": getattr(usage, "total_token_count", None),
        "model_version": getattr(response, "model_version", None),
    }


def evaluate_one(item: dict, variant: str, model: str, call=request) -> dict:
    gold, unit = item["gold"], item["unit"]
    row = {"unit_id": unit["unit_id"], "paper_id": gold["paper_id"],
           "variant": variant, "model": model, "location": llm.location_for(model)}
    start = time.perf_counter()
    try:
        raw, usage = call(model, gold["prompt"])
    except Exception as exc:
        row.update(status="request_error", error_type=type(exc).__name__, error=str(exc))
    else:
        row.update(raw_response=raw, usage=usage)
        try:
            output = llm.parse(raw or "", UnitOutput)
        except (ValueError, TypeError) as exc:
            row.update(status="invalid_output", error_type=type(exc).__name__, error=str(exc))
        else:
            row.update(status="ok", output=output.model_dump(), metrics=score(output, unit, gold))
    row["latency_seconds"] = round(time.perf_counter() - start, 4)
    return row


def summarize(rows: list[dict], reference_kind: str = "human_gold") -> dict:
    paired_ids = {r["unit_id"] for r in rows if r["variant"] == "base" and r["status"] == "ok"} & {
        r["unit_id"] for r in rows if r["variant"] == "tuned" and r["status"] == "ok"}
    result = {
        "all_attempts": {v: aggregate([r for r in rows if r["variant"] == v]) for v in ("base", "tuned")},
        "paired_success_count": len(paired_ids),
        "paired_successes": {v: aggregate([r for r in rows if r["variant"] == v and r["unit_id"] in paired_ids])
                             for v in ("base", "tuned")},
        "limitations": ["Quote validity is not semantic factual support.",
                        "Semantic scores, when available, are stored separately in judge_summary.json.",
                        "Tag scores use cleaned predictions; quote rates use raw predictions.",
                        "Undefined rates are null; failed calls are counted separately.",
                        "Gold summaries may retain teacher errors; consult human review and missing_details."],
    }
    result["reference_kind"] = reference_kind
    if reference_kind == "teacher":
        for group in ("all_attempts", "paired_successes"):
            for values in result[group].values():
                for key in list(values):
                    if key.startswith("tag_") and key != "tag_quote_valid_rate":
                        values[f"teacher_{key}"] = values.pop(key)
        result["limitations"][-1] = "Tag agreement uses unreviewed teacher labels, not human gold or ground-truth accuracy."
    return result


def run_predictions(inputs: list[dict], models: list[tuple[str, str]], out: Path,
                    workers: int = 1, reference_kind: str = "human_gold", resume: bool = False) -> list[dict]:
    latest = {}
    destination = out / "predictions.jsonl"
    if resume and destination.exists():
        for row in json_lines(destination.read_text(encoding="utf-8")):
            latest[(row["unit_id"], row["variant"])] = row
    history_path = out / "prediction_attempts.jsonl"
    history = (json_lines(history_path.read_text(encoding="utf-8")) if history_path.exists()
               else list(latest.values()))
    if history and not history_path.exists():
        history_path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in history), encoding="utf-8")
    jobs = []
    for index, item in enumerate(inputs):
        for variant, model in models[::1 if index % 2 == 0 else -1]:
            if latest.get((item["unit"]["unit_id"], variant), {}).get("status") != "ok":
                jobs.append((item, variant, model))
    with (out / "prediction_attempts.jsonl").open("a", encoding="utf-8") as file, ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(evaluate_one, *job) for job in jobs]
        for future in as_completed(futures):
            row = future.result()
            file.write(json.dumps(row, ensure_ascii=False) + "\n")
            file.flush()
            latest[(row["unit_id"], row["variant"])] = row
            history.append(row)
            temporary = out / "predictions.jsonl.tmp"
            temporary.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in latest.values()), encoding="utf-8")
            temporary.replace(destination)
            summary = summarize(list(latest.values()), reference_kind)
            summary["request_history"] = {"total_requests": len(history),
                "per_variant": {v: {"requests": len(rs := [r for r in history if r["variant"] == v]),
                                    "successful_requests": sum(r["status"] == "ok" for r in rs),
                                    "invalid_outputs": sum(r["status"] == "invalid_output" for r in rs),
                                    "request_errors": sum(r["status"] == "request_error" for r in rs)}
                                for v in ("base", "tuned")}}
            write_json(out / "summary.json", summary)
            print(f"{row['unit_id']} {row['variant']}: {row['status']}", flush=True)
    return list(latest.values())


def write_json(path: Path, value) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gold", default=f"{DATASET}/eval/unit_v1/gold.jsonl")
    parser.add_argument("--dataset", choices=("gold", "test"), default="gold")
    parser.add_argument("--labels", default=f"{DATASET}/labels/unit_v1")
    parser.add_argument("--units", default=f"{DATASET}/units/outline_v1", help="folder containing paper JSONLs")
    parser.add_argument("--split", type=Path, default=SPLIT)
    parser.add_argument("--base-model", default="gemini-3.5-flash-lite")
    parser.add_argument("--tuned-model", default=TUNED_ENDPOINT)
    parser.add_argument("--limit", type=int, default=0, help="0 = all gold units")
    parser.add_argument("--validate-only", action="store_true")
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--resume", action="store_true", help="reuse saved inputs and successful predictions")
    parser.add_argument("--out", type=Path, required=True, help="new output directory; never overwritten")
    args = parser.parse_args()
    if args.limit < 0:
        parser.error("--limit must be nonnegative")
    if args.workers < 1:
        parser.error("--workers must be positive")
    if args.out.exists() and not args.resume:
        parser.error("--out already exists; choose a new directory")
    if args.resume:
        config = json.loads((args.out / "config.json").read_text(encoding="utf-8"))
        if config.get("validate_only") or config.get("dataset", "gold") != args.dataset or config["base_model"] != args.base_model or config["tuned_model"] != args.tuned_model:
            parser.error("Resume requires matching dataset/models and an inference run")
        if config["system_prompt_sha256"] != digest(system_prompt()):
            parser.error("System prompt changed since the original run")
        if (args.out / "judge_config.json").exists():
            parser.error("Cannot alter predictions after judging has started")
        inputs = json.loads((args.out / "inputs.json").read_text(encoding="utf-8"))
        if digest(json.dumps(inputs, sort_keys=True, ensure_ascii=False)) != config["inputs_sha256"]:
            parser.error("Saved evaluation inputs changed")
        rows = run_predictions(inputs, [("base", args.base_model), ("tuned", args.tuned_model)],
                               args.out, args.workers, config.get("reference_kind", "human_gold"), resume=True)
        if any(r["status"] != "ok" for r in rows):
            raise SystemExit("Evaluation still has failed predictions")
        return
    split_text = args.split.read_text(encoding="utf-8")
    reference_kind = "teacher" if args.dataset == "test" else "human_gold"
    split = json.loads(split_text)["split"]
    inputs = (load_test_inputs(args.labels, args.units, split, args.limit) if args.dataset == "test"
              else load_inputs(args.gold, args.units, split, args.limit))
    git = subprocess.run(["git", "rev-parse", "HEAD"], cwd=SPLIT.parents[3], capture_output=True, text=True)
    status = subprocess.run(["git", "status", "--porcelain"], cwd=SPLIT.parents[3], capture_output=True, text=True)
    config = {
        "created_at": datetime.now(timezone.utc).isoformat(), "project": llm.PROJECT,
        "base_model": args.base_model, "tuned_model": args.tuned_model,
        "locations": {v: llm.location_for(m) for v, m in (("base", args.base_model), ("tuned", args.tuned_model))},
        "unit_version": UNIT_VERSION, "system_prompt": system_prompt(),
        "system_prompt_sha256": digest(system_prompt()), "split_sha256": digest(split_text),
        "inputs_sha256": digest(json.dumps(inputs, sort_keys=True, ensure_ascii=False)),
        "gold_source": args.gold if args.dataset == "gold" else None, "units_source": args.units,
        "git_commit": git.stdout.strip() if git.returncode == 0 else None,
        "git_dirty": bool(status.stdout.strip()) if status.returncode == 0 else None,
        "temperature": 0, "thinking": "MINIMAL", "unit_count": len(inputs),
        "validate_only": args.validate_only,
        "dataset": args.dataset, "reference_kind": reference_kind,
        "labels_source": args.labels if args.dataset == "test" else None, "workers": args.workers,
    }
    args.out.mkdir(parents=True, exist_ok=False)
    write_json(args.out / "inputs.json", inputs)
    write_json(args.out / "config.json", config)
    if args.validate_only:
        print(f"Validated {len(inputs)} {args.dataset} units; no model calls. Inputs saved in {args.out}")
        return
    rows = run_predictions(inputs, [("base", args.base_model), ("tuned", args.tuned_model)],
                           args.out, args.workers, reference_kind)
    if any(row["status"] != "ok" for row in rows):
        raise SystemExit("Evaluation completed with failures; inspect predictions.jsonl and summary.json")


if __name__ == "__main__":
    main()
