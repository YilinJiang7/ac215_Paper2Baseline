"""Data steps of the Vertex AI pipeline (pipeline/pipeline.py): step 1 -> teacher labels -> tuning files.

Each step runs in the `finetune` image, reads and writes GCS, and calls the same
scripts as a manual run, so the pipeline and manual runs cannot drift apart:

    step1         python -m agent1.build_units  -> datasets/finetune-v1/{text,outlines,units}/
    labels        src/label_units.py            -> datasets/finetune-v1/labels/<unit_version>/
    tuning-files  src/build_jsonl.py            -> datasets/finetune-v1/vertex/<unit_version>/

Existing results are never overwritten. With reuse (the default), step 1 and
labelling check that their output already exists and is complete and pass it
on without calling a model: step 1 reruns can differ slightly, and labelling
costs ~330 model calls. `tuning-files` always regenerates the files, compares
them with the published ones and uploads only if none exist yet or with
--publish. So a default run checks that the published tuning data is
reproducible from the published labels, and then hands it to the tune step.

    python src/pipeline_steps.py step1 --dataset-uri gs://... --out-dataset-uri /tmp/out
    python src/pipeline_steps.py labels --dataset-uri gs://... --out-dataset-uri /tmp/out
    python src/pipeline_steps.py tuning-files --dataset-uri gs://... --out-train-uri /tmp/t --out-val-uri /tmp/v
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent  # finetune/
REPO = ROOT.parent
SPLIT_FILE = REPO / "finetune_data" / "dataset" / "finetune-v1" / "split.json"
TUNING_FILES = ("train.jsonl", "val.jsonl", "stats.json")


# ---------------------------------------------------------------- GCS helpers
def _split(uri: str) -> tuple[str, str]:
    bucket, _, prefix = uri.removeprefix("gs://").partition("/")
    return bucket, prefix.rstrip("/")


def _bucket(uri: str):
    from google.cloud import storage
    return storage.Client().bucket(_split(uri)[0])


def list_names(uri: str) -> list[str]:
    """Object names under a gs:// prefix, relative to it."""
    from google.cloud import storage
    bucket, prefix = _split(uri)
    return sorted(b.name[len(prefix) + 1:] for b in storage.Client().list_blobs(bucket, prefix=prefix + "/"))


def read_text(uri: str) -> str | None:
    blob = _bucket(uri).blob(_split(uri)[1])
    return blob.download_as_text() if blob.exists() else None


def download_prefix(uri: str, dest: Path) -> int:
    bucket, prefix = _bucket(uri), _split(uri)[1]
    names = list_names(uri)
    for name in names:
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        bucket.blob(f"{prefix}/{name}").download_to_filename(str(target))
    return len(names)


def upload_dir(src: Path, uri: str) -> int:
    bucket, prefix = _bucket(uri), _split(uri)[1]
    files = sorted(p for p in src.rglob("*") if p.is_file())
    for p in files:
        bucket.blob(f"{prefix}/{p.relative_to(src).as_posix()}").upload_from_filename(str(p))
    return len(files)


def _run(cmd: list[str]) -> None:
    print("$", " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=ROOT, check=True)


def ensure_split(dataset_uri: str) -> None:
    """label_units.py and build_jsonl.py read the split from the repo path; the image
    does not contain finetune_data/, so fetch the published copy."""
    if SPLIT_FILE.exists():
        return
    text = read_text(f"{dataset_uri}/split.json")
    if text is None:
        raise RuntimeError(f"no split.json at {dataset_uri}")
    SPLIT_FILE.parent.mkdir(parents=True, exist_ok=True)
    SPLIT_FILE.write_text(text)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------- step 1
def step1(dataset_uri: str, outline_version: str = "outline_v1", reuse: bool = True) -> str:
    units_uri = f"{dataset_uri}/units/{outline_version}"
    papers = [n for n in list_names(units_uri) if n.endswith(".jsonl")]
    if papers:
        if reuse:
            print(f"step 1: reusing {len(papers)} papers in {units_uri}")
            return dataset_uri
        raise RuntimeError(f"{units_uri} already exists; bump outline_version to rebuild instead of overwriting")

    from agent1.outline import OUTLINE_VERSION
    if outline_version != OUTLINE_VERSION:
        raise RuntimeError(f"the code builds {OUTLINE_VERSION}, not {outline_version}")
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        n = download_prefix(f"{dataset_uri}/pdfs", tmp / "pdfs")
        print(f"step 1: building units for {n} PDFs")
        _run([sys.executable, "-m", "agent1.build_units", "--pdf-dir", str(tmp / "pdfs"), "--out", str(tmp / "out")])
        for part in ("text", "outlines", "units"):
            if (tmp / "out" / part).exists():
                upload_dir(tmp / "out" / part, f"{dataset_uri}/{part}")
    return dataset_uri


# ---------------------------------------------------------------- labelling
def labels_complete(run_record: dict | None) -> bool:
    """True if every unit has a label or a recorded failure (label_units.py _run.json)."""
    if not run_record or not run_record.get("expected_units"):
        return False
    done = run_record.get("stats", {}).get("labels", 0) + len(run_record.get("failures", []))
    return done >= run_record["expected_units"]


def labels(dataset_uri: str, unit_version: str = "unit_v1", outline_version: str = "outline_v1",
           reuse: bool = True, limit: int = 0) -> str:
    labels_uri = f"{dataset_uri}/labels/{unit_version}"
    text = read_text(f"{labels_uri}/_run.json")
    record = json.loads(text) if text else None
    if labels_complete(record):
        if reuse:
            print(f"labels: reusing {record['stats']['labels']} labels in {labels_uri} "
                  f"({len(record['failures'])} recorded failures), teacher {record['teacher_model']}, "
                  f"commit {record['git_commit']}")
            return dataset_uri
        raise RuntimeError(f"{labels_uri} is complete; bump unit_version to relabel instead of overwriting")

    ensure_split(dataset_uri)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        for part in ("units", "outlines"):
            download_prefix(f"{dataset_uri}/{part}/{outline_version}", tmp / "step1" / part / outline_version)
        n = download_prefix(labels_uri, tmp / "labels")  # resume a partial run instead of starting over
        print(f"labels: {n} existing label files, labelling the rest")
        cmd = [sys.executable, "src/label_units.py", "--step1", str(tmp / "step1"),
               "--out", str(tmp / "labels"), "--upload", "--allow-incomplete"]
        if limit:
            cmd += ["--limit", str(limit)]
        _run(cmd)
    return dataset_uri


# ---------------------------------------------------------------- tuning files
def tuning_files(dataset_uri: str, unit_version: str = "unit_v1", publish: bool = False) -> str:
    vertex_uri = f"{dataset_uri}/vertex/{unit_version}"
    ensure_split(dataset_uri)
    _run([sys.executable, "src/build_jsonl.py", "--labels", f"{dataset_uri}/labels/{unit_version}/"])
    local = ROOT / "data" / unit_version

    published = {n: read_text(f"{vertex_uri}/{n}") for n in TUNING_FILES}
    if all(v is None for v in published.values()):
        print(f"tuning files: none published yet, uploading to {vertex_uri}")
        upload_dir(local, vertex_uri)
        return vertex_uri

    differ = []
    for name in TUNING_FILES:
        new, old = (local / name).read_bytes(), (published[name] or "").encode()
        same = _sha256(new) == _sha256(old)
        print(f"tuning files: {name:<12} {'identical to' if same else 'DIFFERS from'} the published file "
              f"(sha256 {_sha256(new)[:12]})")
        if not same:
            differ.append(name)
    if differ and not publish:
        raise RuntimeError(f"{differ} differ from {vertex_uri}; rerun with publish to replace them")
    if differ:
        upload_dir(local, vertex_uri)
        print(f"tuning files: published to {vertex_uri}")
    return vertex_uri


# ---------------------------------------------------------------- CLI (pipeline entry)
def _bool(s: str) -> bool:
    return s.strip().lower() in ("true", "1", "yes")


def _write(path: str, value: str) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(value)


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("step1", "labels", "tuning-files"):
        p = sub.add_parser(name)
        p.add_argument("--dataset-uri", required=True)
        p.add_argument("--outline-version", default="outline_v1")
        p.add_argument("--unit-version", default="unit_v1")
        p.add_argument("--reuse", type=_bool, default=True)
        p.add_argument("--limit", type=int, default=0)
        p.add_argument("--publish", type=_bool, default=False)
        p.add_argument("--out-dataset-uri")
        p.add_argument("--out-train-uri")
        p.add_argument("--out-val-uri")
    a = ap.parse_args()

    if a.cmd == "step1":
        _write(a.out_dataset_uri, step1(a.dataset_uri, a.outline_version, a.reuse))
    elif a.cmd == "labels":
        _write(a.out_dataset_uri, labels(a.dataset_uri, a.unit_version, a.outline_version, a.reuse, a.limit))
    else:
        vertex_uri = tuning_files(a.dataset_uri, a.unit_version, a.publish)
        _write(a.out_train_uri, f"{vertex_uri}/train.jsonl")
        _write(a.out_val_uri, f"{vertex_uri}/val.jsonl")


if __name__ == "__main__":
    main()
