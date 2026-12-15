"""New training data for a retraining round: papers users uploaded since the last training.

The app saves every PDF that passed its checks as runtime/uploads/<paper_id>.pdf
(paper_id = first 12 hex digits of the PDF's sha256) and the processed Paper
Skill as runtime/skills/<paper_id>/manifest.json. A new paper counts when it was
processed successfully (manifest exists), was uploaded after the production
model's `trained_until`, and is not already in the base dataset (same sha256 or
same title, which also keeps the six test papers out of training).

    python src/retrain_data.py check --min-new 25       # trigger check: prints JSON, exit 0
    python src/retrain_data.py build --out-dataset-uri /tmp/o1 --out-outline-version /tmp/o2 --out-round /tmp/o3

`build` writes a new dataset folder datasets/finetune-r<UTC stamp>/ with the base
PDFs plus the new ones, and a split.json in which every new paper is `train`
(val and test stay as they were). The existing pipeline data steps then run on
it unchanged: step 1 builds outlines/units with the current code version, the
labelling step labels whatever has no label yet, and the tuning-files step
writes train/val files for the new folder. When the base dataset already has
units and labels for the current outline and unit versions, they are copied, so
only the new papers cost model calls; otherwise (the first round after the
outline_v1 -> outline_v2 change) every paper is rebuilt with the current code.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from pipeline_steps import _bucket, _split, list_names, read_text

BUCKET = "paper2baseline-data-2026"
UPLOADS_URI = f"gs://{BUCKET}/runtime/uploads"
SKILLS_URI = f"gs://{BUCKET}/runtime/skills"
DATASETS_URI = f"gs://{BUCKET}/datasets"


def normalize_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).strip()


def base_papers(papers_csv: str | None) -> tuple[set[str], set[str]]:
    """(sha256 prefixes, normalized titles) of the papers already in the base dataset."""
    hashes, titles = set(), set()
    for row in csv.DictReader(io.StringIO(papers_csv or "")):
        if row.get("sha256"):
            hashes.add(row["sha256"][:12])
        for key in ("title", "arxiv_title"):
            if row.get(key):
                titles.add(normalize_title(row[key]))
    return hashes, titles


def select_new(uploads: list[dict], since: str, known_hashes: set[str], known_titles: set[str],
               exclude: set[str] = frozenset()) -> list[dict]:
    """Uploads that count as new training data, oldest first.

    Each upload is {"paper_id", "created", "title" (None if no manifest)}.
    """
    cutoff = datetime.fromisoformat(since)
    picked, seen_titles = [], set()
    for u in sorted(uploads, key=lambda u: u["created"]):
        title = normalize_title(u.get("title") or "")
        if (u.get("title") is None or datetime.fromisoformat(u["created"]) <= cutoff
                or u["paper_id"] in known_hashes or u["paper_id"] in exclude
                or title in known_titles or title in seen_titles):
            continue
        seen_titles.add(title)
        picked.append({"paper_id": u["paper_id"], "created": u["created"], "title": u["title"]})
    return picked


def merged_split(split_doc: dict, new_ids: list[str]) -> dict:
    """The base split with every new paper in train; existing assignments never change."""
    split = dict(split_doc["split"])
    for pid in new_ids:
        split.setdefault(pid, "train")
    return {**split_doc, "split": split, "added_train": [p for p in new_ids if p not in split_doc["split"]]}


# ---------------------------------------------------------------- GCS
def list_uploads(uploads_uri: str = UPLOADS_URI, skills_uri: str = SKILLS_URI) -> list[dict]:
    from google.cloud import storage
    bucket, prefix = _split(uploads_uri)
    out = []
    for blob in storage.Client().list_blobs(bucket, prefix=prefix + "/"):
        name = blob.name[len(prefix) + 1:]
        if not name.endswith(".pdf") or "/" in name:
            continue
        pid = name[:-4]
        manifest = read_text(f"{skills_uri}/{pid}/manifest.json")
        title = json.loads(manifest).get("title") if manifest else None
        out.append({"paper_id": pid, "created": blob.time_created.isoformat(), "title": title,
                    "uri": f"gs://{bucket}/{blob.name}"})
    return out


def copy_prefix(src_uri: str, dst_uri: str, skip: set[str] = frozenset()) -> int:
    src_bucket, src_prefix = _bucket(src_uri), _split(src_uri)[1]
    dst_bucket, dst_prefix = _bucket(dst_uri), _split(dst_uri)[1]
    n = 0
    for name in list_names(src_uri):
        if Path(name).name in skip:
            continue
        src_bucket.copy_blob(src_bucket.blob(f"{src_prefix}/{name}"), dst_bucket, f"{dst_prefix}/{name}")
        n += 1
    return n


def _write_gcs(uri: str, text: str) -> None:
    _bucket(uri).blob(_split(uri)[1]).upload_from_string(text, content_type="application/json")


# ---------------------------------------------------------------- commands
def registry_state(registry_uri: str) -> dict:
    from model_registry import initial_record, load
    record, _ = load(registry_uri)
    return record or initial_record()


def find_new(record: dict, uploads: list[dict]) -> list[dict]:
    base = record["production"]["dataset_uri"]
    hashes, titles = base_papers(read_text(f"{base}/papers.csv"))
    hashes |= set(json.loads(read_text(f"{base}/round.json") or "{}").get("all_upload_ids", []))
    return select_new(uploads, record["production"]["trained_until"], hashes, titles)


def check(min_new: int, registry_uri: str) -> dict:
    record = registry_state(registry_uri)
    new = find_new(record, list_uploads())
    pending = record.get("candidate")
    # A rejected round has already tried the uploads through its training cutoff.
    # Wait for a fresh batch before scheduling another attempt, while build still
    # includes the previously unused uploads.
    cutoff = max(
        [record["production"]["trained_until"]]
        + [entry["trained_until"] for entry in record.get("history", [])
           if entry.get("status") == "rejected"],
        key=datetime.fromisoformat,
    )
    if cutoff != record["production"]["trained_until"]:
        since = datetime.fromisoformat(cutoff)
        new = [paper for paper in new if datetime.fromisoformat(paper["created"]) > since]
    return {
        "new_papers": len(new),
        "min_new": min_new,
        "candidate_pending": bool(pending),
        "should_retrain": len(new) >= min_new and not pending,
        "since": cutoff,
        "papers": [p["title"] for p in new],
    }


def build(registry_uri: str, out_root: str = DATASETS_URI) -> dict:
    from agent1.outline import OUTLINE_VERSION
    from agent1.unit_prompt import UNIT_VERSION

    record = registry_state(registry_uri)
    base = record["production"]["dataset_uri"]
    uploads = list_uploads()
    new = find_new(record, uploads)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
    dataset = f"{out_root}/finetune-r{stamp}"
    print(f"new data: {len(new)} new papers since {record['production']['trained_until']} -> {dataset}")

    copy_prefix(f"{base}/pdfs", f"{dataset}/pdfs")
    by_id = {u["paper_id"]: u for u in uploads}
    for p in new:
        src = by_id[p["paper_id"]]["uri"]
        _bucket(src).copy_blob(_bucket(src).blob(_split(src)[1]), _bucket(dataset),
                               f"{_split(dataset)[1]}/pdfs/{p['paper_id']}.pdf")
    for name in ("papers.csv", "manifest.json"):
        text = read_text(f"{base}/{name}")
        if text is not None:
            _bucket(dataset).blob(f"{_split(dataset)[1]}/{name}").upload_from_string(text)
    split_doc = merged_split(json.loads(read_text(f"{base}/split.json")), [p["paper_id"] for p in new])
    _write_gcs(f"{dataset}/split.json", json.dumps(split_doc, indent=2) + "\n")

    # reuse step 1 output and labels only when they were made with the current code versions
    reused = []
    if list_names(f"{base}/units/{OUTLINE_VERSION}"):
        for part in ("text", f"outlines/{OUTLINE_VERSION}", f"units/{OUTLINE_VERSION}"):
            copy_prefix(f"{base}/{part}", f"{dataset}/{part}")
        reused.append("step1")
        if list_names(f"{base}/labels/{UNIT_VERSION}"):
            # without _run.json the labelling step resumes and labels only units without a label
            copy_prefix(f"{base}/labels/{UNIT_VERSION}", f"{dataset}/labels/{UNIT_VERSION}", skip={"_run.json"})
            reused.append("labels")
    if "step1" in reused and new:
        build_new_units(dataset, [p["paper_id"] for p in new])

    round_info = {
        "dataset_uri": dataset,
        "base_dataset_uri": base,
        "outline_version": OUTLINE_VERSION,
        "unit_version": UNIT_VERSION,
        "new_papers": new,
        "all_upload_ids": sorted({*json.loads(read_text(f"{base}/round.json") or "{}").get("all_upload_ids", []),
                                  *(p["paper_id"] for p in new)}),
        "trained_until": max([p["created"] for p in new], default=record["production"]["trained_until"]),
        "reused": reused,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    _write_gcs(f"{dataset}/round.json", json.dumps(round_info, indent=2) + "\n")
    return round_info


def build_new_units(dataset: str, paper_ids: list[str]) -> None:
    """Step 1 for the new PDFs only (the step 1 output of the base papers was copied)."""
    import subprocess
    import sys
    import tempfile

    from pipeline_steps import ROOT, upload_dir
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "pdfs").mkdir()
        bucket, prefix = _bucket(dataset), _split(dataset)[1]
        for pid in paper_ids:
            bucket.blob(f"{prefix}/pdfs/{pid}.pdf").download_to_filename(str(tmp / "pdfs" / f"{pid}.pdf"))
        subprocess.run([sys.executable, "-m", "agent1.build_units", "--pdf-dir", str(tmp / "pdfs"),
                        "--out", str(tmp / "out")], cwd=ROOT, check=True)
        for part in ("text", "outlines", "units"):
            if (tmp / "out" / part).exists():
                upload_dir(tmp / "out" / part, f"{dataset}/{part}")


def _write(path: str, value: str) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(value)


def main(argv: list[str] | None = None) -> None:
    from model_registry import REGISTRY_URI
    ap = argparse.ArgumentParser()
    ap.add_argument("--registry", default=REGISTRY_URI)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--min-new", type=int, default=25)
    b = sub.add_parser("build")
    b.add_argument("--out-dataset-uri", required=True)
    b.add_argument("--out-outline-version", required=True)
    b.add_argument("--out-round", required=True)
    a = ap.parse_args(argv)

    if a.cmd == "check":
        print(json.dumps(check(a.min_new, a.registry), indent=2))
    else:
        info = build(a.registry)
        _write(a.out_dataset_uri, info["dataset_uri"])
        _write(a.out_outline_version, info["outline_version"])
        _write(a.out_round, json.dumps(info, indent=2) + "\n")


if __name__ == "__main__":
    main()
