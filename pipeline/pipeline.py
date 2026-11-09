"""Vertex AI pipeline for the Agent 1 unit summarizer (MS3 requirement 3).

    data steps  ->  tune  ->  evaluate

Each step runs in a container. The tuning step runs finetune/src/tune.py from
the image built by pipeline/cloudbuild.yaml: it starts a Vertex AI tuning job on
the given files, waits for it, and outputs the job, tuned model and endpoint.

The data steps (step 1, teacher labels, tuning files) run finetune/src/pipeline_steps.py
in the same image. By default they reuse the step 1 output and labels already in
the bucket (no model calls), rebuild the tuning files and check that they match
the published ones, then pass their URIs to the tune step. The evaluation step is
added when its component lands.
"""

# no `from __future__ import annotations`: KFP reads the real type hints
from kfp import dsl

PROJECT = "paper2baseline"
BUCKET = "paper2baseline-data-2026"
TUNE_IMAGE = "us-central1-docker.pkg.dev/paper2baseline/paper2baseline/finetune:latest"
DATASET_URI = f"gs://{BUCKET}/datasets/finetune-v1"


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


@dsl.container_component
def step1_op(dataset_uri: str, outline_version: str, reuse: bool, out_dataset_uri: dsl.OutputPath(str)):
    """Step 1: outline and summary units for every PDF (reuses the existing output by default)."""
    return dsl.ContainerSpec(
        image=TUNE_IMAGE,
        command=["python", "src/pipeline_steps.py", "step1"],
        args=["--dataset-uri", dataset_uri, "--outline-version", outline_version,
              "--reuse", reuse, "--out-dataset-uri", out_dataset_uri],
    )


@dsl.container_component
def labels_op(dataset_uri: str, outline_version: str, unit_version: str, reuse: bool, limit: int,
              out_dataset_uri: dsl.OutputPath(str)):
    """Teacher labels for every unit (reuses complete labels by default)."""
    return dsl.ContainerSpec(
        image=TUNE_IMAGE,
        command=["python", "src/pipeline_steps.py", "labels"],
        args=["--dataset-uri", dataset_uri, "--outline-version", outline_version, "--unit-version", unit_version,
              "--reuse", reuse, "--limit", limit, "--out-dataset-uri", out_dataset_uri],
    )


@dsl.container_component
def tuning_files_op(dataset_uri: str, unit_version: str, publish: bool,
                    out_train_uri: dsl.OutputPath(str), out_val_uri: dsl.OutputPath(str)):
    """Rebuild train.jsonl / val.jsonl, compare with the published files, output their URIs."""
    return dsl.ContainerSpec(
        image=TUNE_IMAGE,
        command=["python", "src/pipeline_steps.py", "tuning-files"],
        args=["--dataset-uri", dataset_uri, "--unit-version", unit_version, "--publish", publish,
              "--out-train-uri", out_train_uri, "--out-val-uri", out_val_uri],
    )


@dsl.pipeline(name="paper2baseline-summarizer",
              description="Data steps, tuning (and later evaluation) of the Agent 1 unit summarizer")
def summarizer_pipeline(
    dataset_uri: str = DATASET_URI,
    outline_version: str = "outline_v1",
    unit_version: str = "unit_v1",
    reuse_step1: bool = True,
    reuse_labels: bool = True,
    label_limit: int = 0,
    publish: bool = False,
    run_tuning: bool = True,
    base_model: str = "gemini-3.5-flash-lite",
    epochs: int = 2,
    adapter_size: int = 4,
):
    s1 = step1_op(dataset_uri=dataset_uri, outline_version=outline_version, reuse=reuse_step1)
    s1.set_display_name("step 1: units")
    lb = labels_op(dataset_uri=s1.outputs["out_dataset_uri"], outline_version=outline_version,
                   unit_version=unit_version, reuse=reuse_labels, limit=label_limit)
    lb.set_display_name("teacher labels")
    tf = tuning_files_op(dataset_uri=lb.outputs["out_dataset_uri"], unit_version=unit_version, publish=publish)
    tf.set_display_name("tuning files")
    for task in (s1, lb, tf):
        task.set_caching_options(False)  # each step checks the bucket itself

    with dsl.If(run_tuning == True):  # noqa: E712 - KFP compares pipeline parameters this way
        tune = tune_op(
            train_uri=tf.outputs["out_train_uri"], val_uri=tf.outputs["out_val_uri"],
            base_model=base_model, epochs=epochs, adapter_size=adapter_size,
        ).set_display_name("tune summarizer")
        tune.set_caching_options(False)  # each run should start a real tuning job
    # Evaluation goes here: base vs tuned on the test units, reading
    # the endpoint from tune.outputs["result"].
