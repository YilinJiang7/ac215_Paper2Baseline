"""Turn teacher labels into Vertex AI tuning data (train.jsonl, val.jsonl), format `unit_v1`.

Input is the label record from docs/agent1_ms3_design.md, section 8, one per line:

    {"unit_id": "2006.11239:u4", "paper_id": "2006.11239", "prompt": "<build_unit_prompt() output>",
     "output": {"summary": "...", "facts": [...], "secondary_tags": [...]}, ...}

The split comes from finetune_data/dataset/finetune-v1/split.json, so a paper's
units always land in the same split. Test papers are never written here.

    uv run python src/build_jsonl.py --labels gs://paper2baseline-data-2026/datasets/finetune-v1/labels/unit_v1/ --upload
    (--labels also takes a local .jsonl file or a folder of .jsonl files)
    uv run python src/build_jsonl.py --smoke-step1 <step 1 output dir> --upload   # dummy outputs, real inputs
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from agent1.unit_prompt import UNIT_VERSION, UnitOutput, build_unit_prompt, load_paper, system_prompt

ROOT = Path(__file__).resolve().parent.parent
REPO = ROOT.parent
SPLIT_FILE = REPO / "finetune_data" / "dataset" / "finetune-v1" / "split.json"
OUT_DIR = ROOT / "data"

GCS_BUCKET = "paper2baseline-data-2026"
GCS_PREFIX = f"datasets/finetune-v1/vertex/{UNIT_VERSION}"
GCS_SMOKE_PREFIX = f"scratch/smoke/vertex/{UNIT_VERSION}"  # smoke data never goes into finetune-v1

MAX_TOKENS_PER_EXAMPLE = 131_072  # Gemini 3.5 Flash-Lite limit (input + output)
CHARS_PER_TOKEN = 4  # rough estimate; good enough to catch oversized units
MAX_VAL_EXAMPLES = 5000
SMOKE_PER_SPLIT = {"train": 16, "val": 4}


# ---------------------------------------------------------------- helpers
def label_sources(src: str) -> list[tuple[str, str]]:
    """(name, text) for every .jsonl in a file, a local folder, or a gs:// file or folder."""
    if src.startswith("gs://"):
        from google.cloud import storage

        bucket, prefix = src.removeprefix("gs://").split("/", 1)
        blobs = [b for b in storage.Client().list_blobs(bucket, prefix=prefix) if b.name.endswith(".jsonl")]
        return [(f"gs://{bucket}/{b.name}", b.download_as_text()) for b in sorted(blobs, key=lambda b: b.name)]
    path = Path(src)
    files = sorted(path.glob("*.jsonl")) if path.is_dir() else [path]
    return [(str(f), f.read_text()) for f in files]


def load_labels(src: str) -> list[dict]:
    rows, seen = [], set()
    sources = label_sources(src)
    if not sources:
        raise ValueError(f"no .jsonl label files found at {src}")
    for name, text in sources:
        for n, line in enumerate(text.splitlines(), 1):
            if line.strip():
                row = json.loads(line)
                missing = [k for k in ("unit_id", "paper_id", "prompt", "output") if not row.get(k)]
                if missing:
                    raise ValueError(f"{name}:{n} missing {missing}")
                if row["unit_id"] in seen:
                    raise ValueError(f"{name}:{n} duplicate unit_id {row['unit_id']}")
                seen.add(row["unit_id"])
                UnitOutput.model_validate(row["output"])
                rows.append(row)
    return rows


def smoke_labels(step1_dir: Path, split: dict[str, str]) -> list[dict]:
    """Real unit inputs with dummy outputs: tests format, lengths and cost, not quality."""
    rows, counts = [], {"train": 0, "val": 0}
    for f in sorted((step1_dir / "units" / "outline_v1").glob("*.jsonl")):
        s = split.get(f.stem)
        if s not in counts:
            continue
        units, context = load_paper(step1_dir, f.stem)
        for u in units:
            if u["skip"] or counts[s] >= SMOKE_PER_SPLIT[s]:
                continue
            words = u["text"].split()
            output = UnitOutput(
                summary="[SMOKE TEST] " + " ".join(words[:60]),
                facts=[{"type": "other", "label": "smoke test", "text": "placeholder", "quote": " ".join(words[:8])}],
            )
            rows.append({"unit_id": u["unit_id"], "paper_id": u["paper_id"],
                         "prompt": build_unit_prompt(u, context),
                         "output": output.model_dump(), "teacher_model": "none (smoke)"})
            counts[s] += 1
    return rows


def to_example(row: dict, system: str) -> dict:
    return {
        "systemInstruction": {"role": "system", "parts": [{"text": system}]},
        "contents": [
            {"role": "user", "parts": [{"text": row["prompt"]}]},
            {"role": "model", "parts": [{"text": json.dumps(row["output"], ensure_ascii=False)}]},
        ],
    }


def est_tokens(example: dict) -> int:
    return len(json.dumps(example)) // CHARS_PER_TOKEN


# ---------------------------------------------------------------- build
def build(rows: list[dict], split: dict[str, str], out_dir: Path) -> dict:
    system = system_prompt()
    out = {"train": [], "val": []}
    skipped = {"test": 0, "unknown_paper": 0}
    for row in rows:
        s = split.get(row["paper_id"])
        if s is None:
            skipped["unknown_paper"] += 1
        elif s == "test":
            skipped["test"] += 1
        else:
            out[s].append(to_example(row, system))

    for s, examples in out.items():
        too_long = [i for i, e in enumerate(examples) if est_tokens(e) > MAX_TOKENS_PER_EXAMPLE]
        if too_long:
            raise ValueError(f"{s}: examples {too_long} exceed {MAX_TOKENS_PER_EXAMPLE} tokens")
    if not out["train"]:
        raise ValueError("no training examples")
    if not out["val"]:
        print("warning: no validation examples; tune.py submits val.jsonl, which Vertex rejects when empty")
    if len(out["val"]) > MAX_VAL_EXAMPLES:
        raise ValueError(f"val has {len(out['val'])} examples, limit is {MAX_VAL_EXAMPLES}")

    out_dir.mkdir(parents=True, exist_ok=True)
    for s, examples in out.items():
        with (out_dir / f"{s}.jsonl").open("w") as f:
            for e in examples:
                f.write(json.dumps(e, ensure_ascii=False) + "\n")

    stats = {
        "unit_version": UNIT_VERSION,
        "train_examples": len(out["train"]),
        "val_examples": len(out["val"]),
        "train_papers": len({r["paper_id"] for r in rows if split.get(r["paper_id"]) == "train"}),
        "est_train_tokens": sum(est_tokens(e) for e in out["train"]),
        "est_val_tokens": sum(est_tokens(e) for e in out["val"]),
        "skipped": skipped,
        "teacher_models": sorted({r.get("teacher_model", "") for r in rows}),
    }
    (out_dir / "stats.json").write_text(json.dumps(stats, indent=2) + "\n")
    return stats


def upload(out_dir: Path, prefix: str) -> None:
    from google.cloud import storage

    bucket = storage.Client().bucket(GCS_BUCKET)
    for name in ("train.jsonl", "val.jsonl", "stats.json"):
        bucket.blob(f"{prefix}/{name}").upload_from_filename(out_dir / name)
        print(f"uploaded gs://{GCS_BUCKET}/{prefix}/{name}")


def main() -> None:
    ap = argparse.ArgumentParser()
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--labels", help="teacher labels: a .jsonl file, or a local or gs:// folder of .jsonl files")
    src.add_argument("--smoke-step1", type=Path, help="step 1 output dir; builds dummy-output smoke data")
    ap.add_argument("--upload", action="store_true")
    args = ap.parse_args()

    split = json.loads(SPLIT_FILE.read_text())["split"]
    if args.smoke_step1:
        rows, out_dir, prefix = smoke_labels(args.smoke_step1, split), OUT_DIR / "smoke", GCS_SMOKE_PREFIX
    else:
        rows, out_dir, prefix = load_labels(args.labels), OUT_DIR / UNIT_VERSION, GCS_PREFIX

    stats = build(rows, split, out_dir)
    print(json.dumps(stats, indent=2))
    if args.upload:
        upload(out_dir, prefix)


if __name__ == "__main__":
    main()
