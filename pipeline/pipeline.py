"""Vertex AI pipeline for the Agent 1 unit summarizer (MS3 requirement 3).

    data steps (Tong)  ->  tune  ->  evaluate (Hazel)

Each step runs in a container. The tuning step runs finetune/src/tune.py from
the image built by pipeline/cloudbuild.yaml: it starts a Vertex AI tuning job on
the given files, waits for it, and outputs the job, tuned model and endpoint.

The data steps (step 1, teacher labelling, build_jsonl) and the evaluation step
are added as their components land. Until then the pipeline starts from the
tuning files already in the bucket, passed as parameters.
"""

# no `from __future__ import annotations`: KFP reads the real type hints
from kfp import dsl

PROJECT = "paper2baseline"
BUCKET = "paper2baseline-data-2026"
TUNE_IMAGE = "us-central1-docker.pkg.dev/paper2baseline/paper2baseline/finetune:latest"
VERTEX_DATA = f"gs://{BUCKET}/datasets/finetune-v1/vertex/unit_v1"


@dsl.container_component
def tune_op(
    train_uri: str,
    val_uri: str,
    base_model: str,
    epochs: int,
    adapter_size: int,
    result: dsl.OutputPath(str),
):
    """Tune on the given files and wait; `result` holds job, model, endpoint and state."""
    return dsl.ContainerSpec(
        image=TUNE_IMAGE,
        command=["python", "src/tune.py", "submit"],
        args=[
            "--train-uri", train_uri,
            "--val-uri", val_uri,
            "--base-model", base_model,
            "--epochs", epochs,
            "--adapter-size", adapter_size,
            "--wait", "--every", "60",
            "--output", result,
        ],
    )


@dsl.pipeline(name="paper2baseline-summarizer", description="Tune (and later evaluate) the Agent 1 unit summarizer")
def summarizer_pipeline(
    train_uri: str = f"{VERTEX_DATA}/train.jsonl",
    val_uri: str = f"{VERTEX_DATA}/val.jsonl",
    base_model: str = "gemini-3.5-flash-lite",
    epochs: int = 2,
    adapter_size: int = 4,
):
    # Data steps go here (Tong): step 1 -> teacher labels -> build_jsonl, whose
    # outputs replace the train_uri / val_uri parameters.
    tune = tune_op(
        train_uri=train_uri, val_uri=val_uri, base_model=base_model,
        epochs=epochs, adapter_size=adapter_size,
    ).set_display_name("tune summarizer")
    tune.set_caching_options(False)  # each run should start a real tuning job
    # Evaluation goes here (Hazel): base vs tuned on the test units, reading
    # the endpoint from tune.outputs["result"].
