"""Teacher labels for a retraining dataset (datasets/finetune-r<stamp>/), without touching finetune-v1.

label_units.py was written for finetune-v1: it reads units from the outline_v1
folder and uploads to datasets/finetune-v1/labels/<unit_version>. Running the
`labels` pipeline step on another dataset would therefore read the wrong units
and overwrite the finetune-v1 labels. This step runs the same labelling code
(same teacher, prompt and record) with those two settings pointed at the round's
dataset and outline version, so finetune-v1 stays as published.

Labels copied from the base dataset are downloaded first, so only units without
a label cost a teacher call (label_units.py resumes from the files in --out).

    python src/retrain_labels.py --dataset-uri gs://.../datasets/finetune-r20261213-1200 \
        --outline-version outline_v2 --out-dataset-uri /tmp/outputs/dataset
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

import label_units
from pipeline_steps import _split, download_prefix, ensure_split

PROTECTED = "datasets/finetune-v1/"


def label(dataset_uri: str, outline_version: str, unit_version: str = label_units.UNIT_VERSION,
          workers: int = label_units.WORKERS) -> str:
    prefix = _split(dataset_uri)[1]
    if f"{prefix}/".startswith(PROTECTED):
        raise SystemExit("refusing to relabel finetune-v1; use the original `labels` step for it")
    ensure_split(dataset_uri)  # label_units reads the split from its repo path
    label_units.OUTLINE_VERSION = outline_version
    label_units.GCS_PREFIX = f"{prefix}/labels/{unit_version}"

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        for part in ("units", "outlines"):
            download_prefix(f"{dataset_uri}/{part}/{outline_version}", tmp / "step1" / part / outline_version)
        n = download_prefix(f"{dataset_uri}/labels/{unit_version}", tmp / "labels")
        print(f"labels: {n} existing label files in {dataset_uri}, labelling the rest", flush=True)
        sys.argv = ["label_units.py", "--step1", str(tmp / "step1"), "--out", str(tmp / "labels"),
                    "--workers", str(workers), "--upload", "--allow-incomplete"]
        label_units.main()
    return dataset_uri


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset-uri", required=True)
    ap.add_argument("--outline-version", required=True)
    ap.add_argument("--unit-version", default=label_units.UNIT_VERSION)
    ap.add_argument("--out-dataset-uri", required=True)
    a = ap.parse_args(argv)
    uri = label(a.dataset_uri, a.outline_version, a.unit_version)
    Path(a.out_dataset_uri).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out_dataset_uri).write_text(uri)


if __name__ == "__main__":
    main()
