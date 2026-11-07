"""Turn teacher-labelled chunks into Vertex AI tuning data (train.jsonl, val.jsonl).

Input is one JSON object per line (written by finetune_data's labelling step):

    {"arxiv_id": "1801.01290", "chunk_id": "1801.01290-003",
     "chunk_text": "...", "summary": "...",
     "teacher_model": "gemini-3.8-flash", "prompt_version": "summarize_chunk_v1"}

The split comes from finetune_data/dataset/finetune-v1/split.json, so a paper's
chunks always land in the same split. Test papers are never written here.

    uv run python src/build_jsonl.py --labels labels.jsonl            # build + validate
    uv run python src/build_jsonl.py --labels labels.jsonl --upload   # also copy to GCS
    uv run python src/build_jsonl.py --fake --upload                  # smoke-test data
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = ROOT.parent
SPLIT_FILE = REPO / "finetune_data" / "dataset" / "finetune-v1" / "split.json"
PROMPT_VERSION = "summarize_chunk_v1"
PROMPT_FILE = ROOT / "prompts" / f"{PROMPT_VERSION}.txt"
OUT_DIR = ROOT / "data"

GCS_BUCKET = "paper2baseline-data-2026"
GCS_PREFIX = "datasets/finetune-v1/vertex"
GCS_SMOKE_PREFIX = "scratch/smoke/vertex"  # fake data never goes into finetune-v1

MAX_TOKENS_PER_EXAMPLE = 131_072  # Gemini 3.5 Flash limit (input + output)
CHARS_PER_TOKEN = 4  # rough estimate; good enough to catch oversized chunks
MAX_VAL_EXAMPLES = 5000
REQUIRED = ("arxiv_id", "chunk_id", "chunk_text", "summary")


# ---------------------------------------------------------------- helpers
def load_labels(path: Path) -> list[dict]:
    rows = []
    with path.open() as f:
        for n, line in enumerate(f, 1):
            if line.strip():
                row = json.loads(line)
                missing = [k for k in REQUIRED if not str(row.get(k, "")).strip()]
                if missing:
                    raise ValueError(f"{path}:{n} missing {missing}")
                rows.append(row)
    return rows


def to_example(row: dict, system_prompt: str) -> dict:
    return {
        "systemInstruction": {"role": "system", "parts": [{"text": system_prompt}]},
        "contents": [
            {"role": "user", "parts": [{"text": row["chunk_text"]}]},
            {"role": "model", "parts": [{"text": row["summary"]}]},
        ],
    }


def est_tokens(example: dict) -> int:
    return len(json.dumps(example)) // CHARS_PER_TOKEN


def fake_labels(split: dict[str, str]) -> list[dict]:
    """20 obviously synthetic examples (16 train, 4 val) to check permissions and
    format end to end. Kept above 16 in case the service enforces a minimum."""
    papers = [p for p, s in split.items() if s == "train"][:16] + [
        p for p, s in split.items() if s == "val"
    ][:4]
    return [
        {
            "arxiv_id": p,
            "chunk_id": f"{p}-fake-{i}",
            "chunk_text": f"[FAKE CHUNK {i}] We train a model with learning rate 3e-4 "
            f"and batch size {32 * (i + 1)} for {10 * (i + 1)} epochs on a toy dataset.",
            "summary": f"Training uses learning rate 3e-4, batch size {32 * (i + 1)} "
            f"and {10 * (i + 1)} epochs on a toy dataset. No results are reported.",
            "teacher_model": "none (fake)",
            "prompt_version": PROMPT_VERSION,
        }
        for i, p in enumerate(papers)
    ]


# ---------------------------------------------------------------- build
def build(rows: list[dict], split: dict[str, str], out_dir: Path) -> dict:
    system_prompt = PROMPT_FILE.read_text().strip()
    out = {"train": [], "val": []}
    skipped = {"test": 0, "unknown_paper": 0}
    for row in rows:
        s = split.get(row["arxiv_id"].split("v")[0])
        if s is None:
            skipped["unknown_paper"] += 1
        elif s == "test":
            skipped["test"] += 1
        else:
            out[s].append(to_example(row, system_prompt))

    for s, examples in out.items():
        too_long = [i for i, e in enumerate(examples) if est_tokens(e) > MAX_TOKENS_PER_EXAMPLE]
        if too_long:
            raise ValueError(f"{s}: examples {too_long} exceed {MAX_TOKENS_PER_EXAMPLE} tokens")
    if not out["train"]:
        raise ValueError("no training examples")
    if len(out["val"]) > MAX_VAL_EXAMPLES:
        raise ValueError(f"val has {len(out['val'])} examples, limit is {MAX_VAL_EXAMPLES}")

    out_dir.mkdir(parents=True, exist_ok=True)
    for s, examples in out.items():
        with (out_dir / f"{s}.jsonl").open("w") as f:
            for e in examples:
                f.write(json.dumps(e, ensure_ascii=False) + "\n")

    stats = {
        "prompt_version": PROMPT_VERSION,
        "train_examples": len(out["train"]),
        "val_examples": len(out["val"]),
        "train_papers": len({r["arxiv_id"] for r in rows if split.get(r["arxiv_id"].split("v")[0]) == "train"}),
        "est_train_tokens": sum(est_tokens(e) for e in out["train"]),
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
    src.add_argument("--labels", type=Path, help="teacher labels, one JSON per line")
    src.add_argument("--fake", action="store_true", help="build smoke-test data instead")
    ap.add_argument("--upload", action="store_true")
    args = ap.parse_args()

    split = json.loads(SPLIT_FILE.read_text())["split"]
    if args.fake:
        rows, out_dir, prefix = fake_labels(split), OUT_DIR / "smoke", GCS_SMOKE_PREFIX
    else:
        rows, out_dir, prefix = load_labels(args.labels), OUT_DIR / "finetune-v1", GCS_PREFIX

    stats = build(rows, split, out_dir)
    print(json.dumps(stats, indent=2))
    if args.upload:
        upload(out_dir, prefix)


if __name__ == "__main__":
    main()
