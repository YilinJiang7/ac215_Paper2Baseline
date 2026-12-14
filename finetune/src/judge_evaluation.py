"""Judge saved evaluation outputs without rerunning base/tuned inference.

uv run python src/judge_evaluation.py --evaluation data/evaluation/smoke-01
Re-running resumes completed checks. Failures are retained and retried next time.
"""

from __future__ import annotations

import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from agent1 import llm
from agent1.summarize import clean
from agent1.unit_prompt import UnitOutput
from google.genai import types
from pydantic import BaseModel, Field

from eval_metrics import ratio
from evaluate import digest, json_lines, write_json

PROMPT = Path(__file__).parent / "prompts/eval_judge_v1.txt"
TEST_PROMPT = Path(__file__).parent / "prompts/eval_test_judge_v1.txt"
SHADOW_PROMPT = Path(__file__).parent / "prompts/eval_shadow_judge_v1.txt"


class FactCheck(BaseModel):
    index: int = Field(ge=0)
    supported: bool
    reason: str = Field(min_length=1)


class GoldFactCheck(BaseModel):
    index: int = Field(ge=0)
    covered: bool
    reason: str = Field(min_length=1)


class Judgment(BaseModel):
    summary_faithfulness: int = Field(ge=1, le=5)
    key_detail_coverage: int = Field(ge=1, le=5)
    faithfulness_reason: str = Field(min_length=1)
    coverage_reason: str = Field(min_length=1)
    unsupported_summary_claims: list[str]
    fact_checks: list[FactCheck]
    gold_fact_checks: list[GoldFactCheck]


def payload(item: dict, prediction: dict) -> dict:
    candidate, _ = clean(UnitOutput.model_validate(prediction["output"]), item["unit"])
    data = {"source_unit": item["unit"], "task_prompt": item["gold"]["prompt"],
            "candidate": candidate.model_dump()}
    if item.get("reference_kind") == "source":
        return {**data, "reference_kind": "source"}
    gold = item["gold"]
    if item.get("reference_kind") == "teacher":
        return {**data, "reference_kind": "teacher", "teacher_reference_facts": gold["gold_output"]["facts"]}
    return {**data, "human_checked_facts": gold["gold_output"]["facts"],
            "human_review": gold["review"], "missing_details": gold.get("missing_details", [])}


def request(model: str, data: dict) -> tuple[str | None, dict]:
    prompt = {"teacher": TEST_PROMPT, "source": SHADOW_PROMPT}.get(data.get("reference_kind"), PROMPT)
    response = llm.client(llm.location_for(model)).models.generate_content(
        model=model, contents=json.dumps(data, ensure_ascii=False),
        config=types.GenerateContentConfig(
            system_instruction=prompt.read_text(encoding="utf-8"), response_schema=Judgment,
            response_mime_type="application/json", temperature=0,
            thinking_config=types.ThinkingConfig(thinking_level=types.ThinkingLevel.HIGH),
        ),
    )
    usage = response.usage_metadata
    return response.text, {"input_tokens": getattr(usage, "prompt_token_count", None),
                           "output_tokens": getattr(usage, "candidates_token_count", None),
                           "thinking_tokens": getattr(usage, "thoughts_token_count", None),
                           "total_tokens": getattr(usage, "total_token_count", None),
                           "model_version": getattr(response, "model_version", None)}


def judge_one(item: dict, prediction: dict, model: str, call=request) -> dict:
    data = payload(item, prediction)
    row = {"unit_id": prediction["unit_id"], "variant": prediction["variant"],
           "candidate_sha256": digest(json.dumps(data, sort_keys=True, ensure_ascii=False))}
    start = time.perf_counter()
    try:
        raw, usage = call(model, data)
    except Exception as exc:
        row.update(status="request_error", error_type=type(exc).__name__, error=str(exc))
    else:
        row.update(raw_response=raw, usage=usage)
        try:
            result = llm.parse(raw or "", Judgment)
            for checks, expected in ((result.fact_checks, len(data["candidate"]["facts"])),
                                     (result.gold_fact_checks, len(data.get("human_checked_facts", data.get("teacher_reference_facts", []))))):
                if [c.index for c in checks] != list(range(expected)):
                    raise ValueError("Judge omitted, duplicated or reordered fact indices")
        except (ValueError, TypeError) as exc:
            row.update(status="invalid_output", error_type=type(exc).__name__, error=str(exc))
        else:
            row.update(status="ok", judgment=result.model_dump())
    row["latency_seconds"] = round(time.perf_counter() - start, 4)
    return row


def aggregate(rows: list[dict]) -> dict:
    good = [r["judgment"] for r in rows if r["status"] == "ok"]
    return {
        "attempted_candidates": len(rows), "judged_candidates": len(good),
        "judge_errors": len(rows) - len(good),
        "summary_faithfulness_mean": ratio(sum(r["summary_faithfulness"] for r in good), len(good)),
        "key_detail_coverage_mean": ratio(sum(r["key_detail_coverage"] for r in good), len(good)),
        "supported_facts": sum(c["supported"] for r in good for c in r["fact_checks"]),
        "candidate_facts": sum(len(r["fact_checks"]) for r in good),
        "fact_support_rate": ratio(sum(c["supported"] for r in good for c in r["fact_checks"]),
                                   sum(len(r["fact_checks"]) for r in good)),
        "gold_fact_coverage_rate": ratio(sum(c["covered"] for r in good for c in r["gold_fact_checks"]),
                                         sum(len(r["gold_fact_checks"]) for r in good)),
    }


def summarize(rows: list[dict], reference_kind: str = "human_gold") -> dict:
    paired = {r["unit_id"] for r in rows if r["variant"] == "base" and r["status"] == "ok"} & {
        r["unit_id"] for r in rows if r["variant"] == "tuned" and r["status"] == "ok"}
    scores = {v: aggregate([r for r in rows if r["variant"] == v and r["unit_id"] in paired])
              for v in ("base", "tuned")}
    result = {"all_candidates": {v: aggregate([r for r in rows if r["variant"] == v]) for v in ("base", "tuned")},
            "paired_success_count": len(paired), "paired_successes": scores,
            "paired_tuned_minus_base": {key: scores["tuned"][key] - scores["base"][key]
                                        if scores["tuned"][key] is not None and scores["base"][key] is not None else None
                                        for key in ("summary_faithfulness_mean", "key_detail_coverage_mean",
                                                    "fact_support_rate", "gold_fact_coverage_rate")},
            "limitations": ["Single LLM judge; scores are estimates, not human-verified ground truth.",
                            "Judge is the teacher model family; preference toward teacher-style outputs is possible.",
                            "Semantic scores evaluate cleaned runtime outputs, not raw predictions.",
                            "Gold facts are not exhaustive; inspect human review and judge reasons."]}
    result["reference_kind"] = reference_kind
    if reference_kind == "teacher":
        for group in ("all_candidates", "paired_successes"):
            for values in result[group].values():
                values["teacher_fact_agreement_coverage_rate"] = values.pop("gold_fact_coverage_rate")
        diff = result["paired_tuned_minus_base"]
        diff["teacher_fact_agreement_coverage_rate"] = diff.pop("gold_fact_coverage_rate")
        result["limitations"][-1] = "Teacher references are unreviewed; teacher agreement/coverage is not ground-truth accuracy or recall."
    return result


def run(evaluation: Path, model: str, workers: int = 4) -> dict:
    inputs_text = (evaluation / "inputs.json").read_text(encoding="utf-8")
    predictions_text = (evaluation / "predictions.jsonl").read_text(encoding="utf-8")
    items = {i["unit"]["unit_id"]: i for i in json.loads(inputs_text)}
    kinds = {i.get("reference_kind", "human_gold") for i in items.values()}
    if len(kinds) != 1:
        raise ValueError("Expected one reference kind per evaluation")
    reference_kind = kinds.pop()
    prompt = TEST_PROMPT if reference_kind == "teacher" else PROMPT
    predictions = json_lines(predictions_text)
    if not any(p["status"] == "ok" for p in predictions):
        raise ValueError("No successful predictions to judge")
    keys = [(p["unit_id"], p["variant"]) for p in predictions]
    if len(set(keys)) != len(keys) or any(uid not in items or variant not in ("base", "tuned") for uid, variant in keys):
        raise ValueError("Duplicate or unknown prediction keys")
    config = {"judge_model": model, "location": llm.location_for(model), "prompt_version": prompt.stem,
              "prompt": prompt.read_text(encoding="utf-8"), "temperature": 0, "thinking": "HIGH",
              "inputs_sha256": digest(inputs_text), "predictions_sha256": digest(predictions_text)}
    config_path, results = evaluation / "judge_config.json", evaluation / "judgments.jsonl"
    if config_path.exists() and json.loads(config_path.read_text(encoding="utf-8")) != config:
        raise ValueError("Judge configuration or inputs changed; use a separate evaluation directory")
    write_json(config_path, config)
    latest = {}
    if results.exists():
        for row in json_lines(results.read_text(encoding="utf-8")):
            latest[(row["unit_id"], row["variant"])] = row
    pending = []
    for prediction in predictions:
        key = (prediction["unit_id"], prediction["variant"])
        if prediction["status"] == "ok" and latest.get(key, {}).get("status") != "ok":
            pending.append(prediction)
    with results.open("a", encoding="utf-8") as file, ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(judge_one, items[p["unit_id"]], p, model): p for p in pending}
        for future in as_completed(futures):
            prediction = futures[future]
            key = (prediction["unit_id"], prediction["variant"])
            row = future.result()
            file.write(json.dumps(row, ensure_ascii=False) + "\n")
            file.flush()
            latest[key] = row
            write_json(evaluation / "judge_summary.json", summarize(list(latest.values()), reference_kind))
            print(f"judge {key[0]} {key[1]}: {row['status']}", flush=True)
    summary = summarize(list(latest.values()), reference_kind)
    write_json(evaluation / "judge_summary.json", summary)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evaluation", type=Path, required=True)
    parser.add_argument("--judge-model", default="gemini-3.8-flash")
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    if args.workers < 1:
        parser.error("--workers must be positive")
    summary = run(args.evaluation, args.judge_model, args.workers)
    if any(s["judge_errors"] for s in summary["all_candidates"].values()):
        raise SystemExit("Some judgments failed; inspect judgments.jsonl, then rerun to retry failures")


if __name__ == "__main__":
    main()
