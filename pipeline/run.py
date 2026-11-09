"""Compile the pipeline and submit it to Vertex AI Pipelines.

    uv run python run.py --compile-only     # writes summarizer_pipeline.yaml
    uv run python run.py                    # compile + submit with default parameters
    uv run python run.py --epochs 4         # override a parameter

Runs as the paper2baseline-runtime service account, which needs Vertex AI User
on the project and object access on the bucket.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from kfp import compiler

from pipeline import BUCKET, PROJECT, summarizer_pipeline

ROOT = Path(__file__).resolve().parent
TEMPLATE = ROOT / "summarizer_pipeline.yaml"
REGION = "us-central1"  # pipelines run here; the tuning job itself uses the `us` endpoint
PIPELINE_ROOT = f"gs://{BUCKET}/pipelines"
SERVICE_ACCOUNT = f"paper2baseline-runtime@{PROJECT}.iam.gserviceaccount.com"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--compile-only", action="store_true")
    ap.add_argument("--train-uri")
    ap.add_argument("--val-uri")
    ap.add_argument("--base-model")
    ap.add_argument("--epochs", type=int)
    ap.add_argument("--adapter-size", type=int)
    args = ap.parse_args()

    compiler.Compiler().compile(summarizer_pipeline, str(TEMPLATE))
    print(f"compiled {TEMPLATE}")
    if args.compile_only:
        return

    from google.cloud import aiplatform

    params = {k: v for k, v in {
        "train_uri": args.train_uri, "val_uri": args.val_uri, "base_model": args.base_model,
        "epochs": args.epochs, "adapter_size": args.adapter_size,
    }.items() if v is not None}
    aiplatform.init(project=PROJECT, location=REGION, staging_bucket=PIPELINE_ROOT)
    job = aiplatform.PipelineJob(
        display_name="paper2baseline-summarizer",
        template_path=str(TEMPLATE),
        pipeline_root=PIPELINE_ROOT,
        parameter_values=params,
        enable_caching=False,
    )
    job.submit(service_account=SERVICE_ACCOUNT)
    print(f"submitted {job.resource_name}\n{job._dashboard_uri()}")


if __name__ == "__main__":
    main()
