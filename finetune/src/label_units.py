"""Teacher labels for step 2 (`unit_v1`, design doc section 8).

Calls `summarize_unit()` (teacher gemini-3.8-flash, thinking HIGH, quote check
built in) on every unit that step 1 did not skip, in all three splits. Test
labels never enter tuning data (build_jsonl.py drops them); they are the
starting point for the gold set and for evaluation.

Writes one label record per unit to <out>/<paper_id>.jsonl. Each result is
appended as soon as it arrives, so an interrupted run can simply be started
again: units already in <out> are skipped.

    gcloud storage cp -r gs://paper2baseline-data-2026/datasets/finetune-v1/units \
        gs://paper2baseline-data-2026/datasets/finetune-v1/outlines data/step1/
    uv run python src/label_units.py --step1 data/step1 --limit 5   # try a few first
    uv run python src/label_units.py --step1 data/step1 --upload    # all units, then upload
    uv run python src/label_units.py --report-only                  # summary of <out>
"""

from __future__ import annotations

import argparse
import json
import random
import subprocess
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

from agent1.summarize import TEACHER_MODEL, TEACHER_THINKING, summarize_unit
from agent1.unit_prompt import UNIT_VERSION, load_paper, target_words

ROOT = Path(__file__).resolve().parent.parent
REPO = ROOT.parent
SPLIT_FILE = REPO / "finetune_data" / "dataset" / "finetune-v1" / "split.json"
OUT_DIR = ROOT / "data" / "labels" / UNIT_VERSION
OUTLINE_VERSION = "outline_v1"

GCS_BUCKET = "paper2baseline-data-2026"
GCS_PREFIX = f"datasets/finetune-v1/labels/{UNIT_VERSION}"

WORKERS = 8
ATTEMPTS = 4
NO_RETRY_CODES = {400, 401, 403, 404}  # bad request or permissions: retrying will not help


# ---------------------------------------------------------------- inputs
def pending_units(step1: Path, split: dict[str, str], done: set[str],
                  papers: list[str] | None) -> tuple[list[tuple], int]:
    """(unit, context, split) for every unit still to label, and the total to label."""
    jobs, total = [], 0
    for f in sorted((step1 / "units" / OUTLINE_VERSION).glob("*.jsonl")):
        pid = f.stem
        if pid not in split or (papers and pid not in papers):
            continue
        units, context = load_paper(step1, pid, OUTLINE_VERSION)
        for u in units:
            if u["skip"]:  # references, front matter, verbatim abstract
                continue
            total += 1
            if u["unit_id"] not in done:
                jobs.append((u, context, split[pid]))
    return jobs, total


def load_done(out: Path) -> set[str]:
    """Unit ids already labelled. Also drops a half-written last line left by an
    interrupted run, and duplicates, by rewriting each file with its valid records."""
    done: set[str] = set()
    for f in sorted(out.glob("*.jsonl")):
        keep = []
        for line in f.read_text().splitlines():
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if row.get("unit_id") and row["unit_id"] not in done:
                done.add(row["unit_id"])
                keep.append(line)
        f.write_text("".join(l + "\n" for l in keep))
    return done


# ---------------------------------------------------------------- labelling
def label_one(unit: dict, context: dict, split_name: str) -> dict:
    """One teacher call with retries; returns the label record (design doc section 8)."""
    for attempt in range(1, ATTEMPTS + 1):
        try:
            r = summarize_unit(unit, context)
            break
        except Exception as e:  # rate limit, server error, or invalid JSON from the model
            code = getattr(e, "code", None)
            if code in NO_RETRY_CODES or attempt == ATTEMPTS:
                raise
            time.sleep(2 ** attempt + random.random())
    return {
        "unit_id": unit["unit_id"],
        "paper_id": unit["paper_id"],
        "split": split_name,
        "tag": unit["tag"],
        "path": unit["path"],
        "prompt": r["prompt"],
        "output": r["output"],
        "teacher_model": TEACHER_MODEL,
        "thinking": TEACHER_THINKING.name,
        "unit_version": UNIT_VERSION,
        "target_words": target_words(unit["words"]),
        "quote_check": r["quote_check"],
    }


def run(jobs: list[tuple], out: Path, workers: int) -> list[dict]:
    failures = []
    with ThreadPoolExecutor(workers) as pool:
        futures = {pool.submit(label_one, *job): job[0] for job in jobs}
        for n, fut in enumerate(as_completed(futures), 1):
            unit = futures[fut]
            try:
                rec = fut.result()
            except Exception as e:
                failures.append({"unit_id": unit["unit_id"], "error": f"{type(e).__name__}: {e}"[:500]})
                print(f"[{n}/{len(jobs)}] FAIL {unit['unit_id']}: {type(e).__name__}")
                continue
            with (out / f"{rec['paper_id']}.jsonl").open("a") as f:  # only this thread writes
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            q = rec["quote_check"]
            print(f"[{n}/{len(jobs)}] ok   {rec['unit_id']:<18} {q['summary_words']:>3}/{rec['target_words']:<3} words  "
                  f"facts {q['facts_valid']}/{q['facts_total']}  tags {q['tags_valid']}/{q['tags_total']}")
    return failures


# ---------------------------------------------------------------- report
def report(out: Path) -> dict:
    rows = [json.loads(l) for f in sorted(out.glob("*.jsonl")) for l in f.read_text().splitlines() if l.strip()]
    if not rows:
        print("no labels yet")
        return {}
    q = [r["quote_check"] for r in rows]
    ratio = [x["summary_words"] / r["target_words"] for r, x in zip(rows, q)]
    stats = {
        "labels": len(rows),
        "papers": len({r["paper_id"] for r in rows}),
        "by_split": dict(Counter(r["split"] for r in rows)),
        "facts_valid": sum(x["facts_valid"] for x in q),
        "facts_total": sum(x["facts_total"] for x in q),
        "tags_valid": sum(x["tags_valid"] for x in q),
        "tags_total": sum(x["tags_total"] for x in q),
        "units_with_no_facts": sum(1 for x in q if x["facts_valid"] == 0),
        "length_actual_over_target": {"avg": round(sum(ratio) / len(ratio), 2),
                                      "min": round(min(ratio), 2), "max": round(max(ratio), 2)},
    }
    print(json.dumps(stats, indent=2))
    return stats


def git_commit() -> str:
    try:
        sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--", "agent1", "finetune/src"], cwd=REPO,
                               capture_output=True, text=True).stdout.strip()
        return sha + ("-dirty" if dirty else "")
    except OSError:
        return "unknown"


def write_run_record(out: Path, step1: Path | None, stats: dict, failures: list[dict], expected: int | None) -> None:
    step1_run = None
    if step1 and (step1 / "outlines" / OUTLINE_VERSION / "_run.json").exists():
        step1_run = json.loads((step1 / "outlines" / OUTLINE_VERSION / "_run.json").read_text())
    record = {
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "git_commit": git_commit(),
        "unit_version": UNIT_VERSION,
        "teacher_model": TEACHER_MODEL,
        "thinking": TEACHER_THINKING.name,
        "outline_version": OUTLINE_VERSION,
        "step1_run": step1_run,
        "expected_units": expected,
        "stats": stats,
        "failures": failures,
    }
    (out / "_run.json").write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n")


def upload(out: Path) -> None:
    from google.cloud import storage

    bucket = storage.Client().bucket(GCS_BUCKET)
    for path in sorted(out.glob("*.jsonl")) + [out / "_run.json"]:
        bucket.blob(f"{GCS_PREFIX}/{path.name}").upload_from_filename(str(path))
        print(f"uploaded gs://{GCS_BUCKET}/{GCS_PREFIX}/{path.name}")


# ---------------------------------------------------------------- main
def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--step1", type=Path, help="local copy of the step 1 output (units/ and outlines/)")
    ap.add_argument("--out", type=Path, default=OUT_DIR)
    ap.add_argument("--limit", type=int, help="label at most this many new units (for a trial run)")
    ap.add_argument("--papers", nargs="*", help="only these paper ids")
    ap.add_argument("--workers", type=int, default=WORKERS)
    ap.add_argument("--upload", action="store_true", help="upload labels and _run.json to GCS when complete")
    ap.add_argument("--allow-incomplete", action="store_true", help="upload even if some units are missing")
    ap.add_argument("--report-only", action="store_true")
    args = ap.parse_args()

    args.out.mkdir(parents=True, exist_ok=True)
    if args.report_only:
        report(args.out)
        return
    if not args.step1:
        ap.error("--step1 is required unless --report-only")

    split = json.loads(SPLIT_FILE.read_text())["split"]
    done = load_done(args.out)
    jobs, total = pending_units(args.step1, split, done, args.papers)
    if args.limit is not None:
        jobs = jobs[: args.limit]
    print(f"{total} units to label, {len(done)} already done, labelling {len(jobs)} now "
          f"with {TEACHER_MODEL} (thinking {TEACHER_THINKING.name}), {args.workers} workers")

    failures = run(jobs, args.out, args.workers) if jobs else []
    stats = report(args.out)
    write_run_record(args.out, args.step1, stats, failures, total)

    missing = total - stats.get("labels", 0)
    if failures:
        print(f"\n{len(failures)} units failed (see {args.out / '_run.json'}); run the same command again to retry them")
    if args.upload:
        if missing and not args.allow_incomplete:
            raise SystemExit(f"not uploading: {missing} of {total} units have no label yet")
        upload(args.out)


if __name__ == "__main__":
    main()
