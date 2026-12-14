"""Compile the pipeline and submit it to Vertex AI Pipelines.

    uv run python run.py --compile-only     # writes summarizer_pipeline.yaml
    uv run python run.py                    # retrain: new data -> tune -> evaluate -> gate -> candidate
    uv run python run.py --epochs 4         # override a parameter
    uv run python run.py --skip-tuning      # build the new dataset and tuning files only (no tuning job)
    uv run python run.py --evaluate-only projects/.../endpoints/...      # evaluate + gate an existing model
    uv run python run.py --evaluate-only <endpoint> --gate-override summary_faithfulness_mean=4.95  # see it blocked

Runs as the paper2baseline-runtime service account, which needs Vertex AI User
on the project and object access on the bucket.
"""

from __future__ import annotations

import argparse
import json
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
    ap.add_argument("--skip-tuning", action="store_true", help="data steps only (no tuning job)")
    ap.add_argument("--evaluate-only", metavar="ENDPOINT", help="evaluate this endpoint and apply the gate only")
    ap.add_argument("--gate-override", action="append", default=[], metavar="CHECK=VALUE",
                    help="change one gate threshold for this run, e.g. summary_faithfulness_mean=4.95")
    ap.add_argument("--no-propose", action="store_true", help="do not record a passing model as the candidate")
    ap.add_argument("--base-model")
    ap.add_argument("--epochs", type=int)
    ap.add_argument("--adapter-size", type=int)
    ap.add_argument("--wait", action="store_true", help="block until the run finishes (exit 1 if it fails)")
    args = ap.parse_args()

    compiler.Compiler().compile(summarizer_pipeline, str(TEMPLATE))
    print(f"compiled {TEMPLATE}")
    if args.compile_only:
        return

    from google.cloud import aiplatform

    params = {k: v for k, v in {
        "base_model": args.base_model, "epochs": args.epochs, "adapter_size": args.adapter_size,
        "evaluate_endpoint": args.evaluate_only,
    }.items() if v is not None}
    overrides = {}
    for item in args.gate_override:
        name, _, value = item.partition("=")
        overrides[name.strip()] = float(value)
    params.update({
        "run_tuning": not args.skip_tuning,
        "propose": not args.no_propose,
        "gate_overrides": json.dumps(overrides) if overrides else "",
    })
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
    if args.wait:
        job.wait()


if __name__ == "__main__":
    main()
