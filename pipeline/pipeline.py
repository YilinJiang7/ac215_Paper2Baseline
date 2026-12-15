"""Vertex AI pipeline for the Agent 1 unit summarizer: automated retraining with a quality gate.

    new data -> step 1 -> teacher labels -> tuning files -> tune -> evaluate -> gate -> candidate

Every step runs in the `finetune` image (pipeline/cloudbuild.yaml or the docker
command in pipeline/README.md).

- new data (finetune/src/retrain_data.py build): a new dataset folder
  datasets/finetune-r<stamp>/ with the base papers plus the papers users uploaded
  since the production model was trained (new papers go to train only).
- step 1, tuning files (finetune/src/pipeline_steps.py): the MS3 data steps, run
  on the new folder. Teacher labels use finetune/src/retrain_labels.py, which runs
  label_units.py for that folder without touching datasets/finetune-v1.
- tune (finetune/src/tune.py): Vertex AI tuning job; outputs job, model, endpoint.
- evaluate (finetune/src/evaluate_step.py): the existing evaluation scripts, base
  vs tuned on the fixed 61-unit test set; results go to gs://.../evaluations/.
- gate (finetune/src/gate.py): passes only if every threshold holds
  (docs/ML_WORKFLOW.md); a blocked model stops here and is never deployed.
- candidate (finetune/src/model_registry.py propose): a passing model becomes the
  candidate in models/unit_summarizer/current.json. The shadow test then decides
  whether it replaces production (the deployment's approved-model ConfigMap).

With evaluate_endpoint set, the pipeline only evaluates that endpoint and applies
the gate (no data steps, no tuning): used to check the production model and to
show the gate blocking a model (gate_overrides).
"""

# no `from __future__ import annotations`: KFP reads the real type hints
import os

from kfp import dsl

PROJECT = "paper2baseline"
BUCKET = "paper2baseline-data-2026"
# The retrain workflow builds the image for its commit and compiles against that tag.
TUNE_IMAGE = os.getenv("P2B_FINETUNE_IMAGE",
                       "us-central1-docker.pkg.dev/paper2baseline/paper2baseline/finetune:latest")
DATASET_URI = f"gs://{BUCKET}/datasets/finetune-v1"
REGISTRY_URI = f"gs://{BUCKET}/models/unit_summarizer/current.json"
EVALUATIONS_URI = f"gs://{BUCKET}/evaluations/unit_summarizer"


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
    """Teacher labels for every unit of finetune-v1 (reuses complete labels by default).

    Not used for retraining: label_units.py uploads to datasets/finetune-v1, so the
    retraining branch uses round_labels_op instead."""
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


@dsl.container_component
def new_data_op(registry_uri: str, out_dataset_uri: dsl.OutputPath(str),
                out_outline_version: dsl.OutputPath(str), out_round: dsl.OutputPath(str)):
    """New dataset folder: base papers + papers uploaded since production was trained."""
    return dsl.ContainerSpec(
        image=TUNE_IMAGE,
        command=["python", "src/retrain_data.py", "--registry", registry_uri, "build"],
        args=["--out-dataset-uri", out_dataset_uri, "--out-outline-version", out_outline_version,
              "--out-round", out_round],
    )


@dsl.container_component
def round_labels_op(dataset_uri: str, outline_version: str, out_dataset_uri: dsl.OutputPath(str)):
    """Teacher labels for the new dataset folder (only units without a label cost a call)."""
    return dsl.ContainerSpec(
        image=TUNE_IMAGE,
        command=["python", "src/retrain_labels.py"],
        args=["--dataset-uri", dataset_uri, "--outline-version", outline_version,
              "--out-dataset-uri", out_dataset_uri],
    )


@dsl.container_component
def evaluate_tuned_op(tune_result: str, out_root: str, eval_uri: dsl.OutputPath(str)):
    """Base vs the newly tuned model on the fixed test set (evaluate.py + judge_evaluation.py)."""
    return dsl.ContainerSpec(
        image=TUNE_IMAGE,
        command=["python", "src/evaluate_step.py"],
        args=["--tune-result", tune_result, "--out-root", out_root, "--eval-uri-output", eval_uri],
    )


@dsl.container_component
def evaluate_endpoint_op(tuned_model: str, out_root: str, eval_uri: dsl.OutputPath(str)):
    """Base vs an existing endpoint on the fixed test set."""
    return dsl.ContainerSpec(
        image=TUNE_IMAGE,
        command=["python", "src/evaluate_step.py"],
        args=["--tuned-model", tuned_model, "--out-root", out_root, "--eval-uri-output", eval_uri],
    )


@dsl.container_component
def gate_op(eval_uri: str, overrides: str, passed: dsl.OutputPath(str), gate_uri: dsl.OutputPath(str)):
    """Thresholds on the evaluation; writes <eval>/gate.json and 'true'/'false'."""
    return dsl.ContainerSpec(
        image=TUNE_IMAGE,
        command=["python", "src/gate.py"],
        args=["--evaluation", eval_uri, "--override", overrides,
              "--passed-output", passed, "--gate-uri-output", gate_uri],
    )


@dsl.container_component
def propose_op(registry_uri: str, tune_result: str, round_info: str, eval_uri: str, gate_uri: str):
    """Record the passing model as the candidate in current.json (refused while one is pending)."""
    return dsl.ContainerSpec(
        image=TUNE_IMAGE,
        command=["python", "src/model_registry.py", "--registry", registry_uri, "propose"],
        args=["--tune-result", tune_result, "--round", round_info, "--evaluation", eval_uri, "--gate", gate_uri],
    )


@dsl.pipeline(name="paper2baseline-summarizer",
              description="Retrain the Agent 1 unit summarizer on new data, evaluate it, gate it, propose a candidate")
def summarizer_pipeline(
    evaluate_endpoint: str = "",
    run_tuning: bool = True,
    propose: bool = True,
    gate_overrides: str = "",
    registry_uri: str = REGISTRY_URI,
    evaluations_uri: str = EVALUATIONS_URI,
    unit_version: str = "unit_v1",
    base_model: str = "gemini-3.5-flash-lite",
    epochs: int = 2,
    adapter_size: int = 4,
):
    with dsl.If(evaluate_endpoint == "", name="retrain"):
        nd = new_data_op(registry_uri=registry_uri).set_display_name("new data")
        s1 = step1_op(dataset_uri=nd.outputs["out_dataset_uri"], outline_version=nd.outputs["out_outline_version"],
                      reuse=True).set_display_name("step 1: units")
        lb = round_labels_op(dataset_uri=s1.outputs["out_dataset_uri"],
                             outline_version=nd.outputs["out_outline_version"]).set_display_name("teacher labels")
        tf = tuning_files_op(dataset_uri=lb.outputs["out_dataset_uri"], unit_version=unit_version,
                             publish=False).set_display_name("tuning files")
        for task in (nd, s1, lb, tf):
            task.set_caching_options(False)  # each step checks the bucket itself

        with dsl.If(run_tuning == True):  # noqa: E712 - KFP compares pipeline parameters this way
            tune = tune_op(
                train_uri=tf.outputs["out_train_uri"], val_uri=tf.outputs["out_val_uri"],
                base_model=base_model, epochs=epochs, adapter_size=adapter_size,
            ).set_display_name("tune summarizer")
            ev = evaluate_tuned_op(tune_result=tune.outputs["result"],
                                   out_root=evaluations_uri).set_display_name("evaluate base vs tuned")
            gate = gate_op(eval_uri=ev.outputs["eval_uri"], overrides=gate_overrides).set_display_name("quality gate")
            for task in (tune, ev, gate):
                task.set_caching_options(False)  # each run should start a real tuning job
            with dsl.If(gate.outputs["passed"] == "true", name="gate-passed"):
                with dsl.If(propose == True):  # noqa: E712
                    candidate = propose_op(registry_uri=registry_uri, tune_result=tune.outputs["result"],
                                           round_info=nd.outputs["out_round"], eval_uri=ev.outputs["eval_uri"],
                                           gate_uri=gate.outputs["gate_uri"]).set_display_name("propose candidate")
                    candidate.set_caching_options(False)

    with dsl.If(evaluate_endpoint != "", name="evaluate-only"):
        ev2 = evaluate_endpoint_op(tuned_model=evaluate_endpoint,
                                   out_root=evaluations_uri).set_display_name("evaluate base vs endpoint")
        gate2 = gate_op(eval_uri=ev2.outputs["eval_uri"], overrides=gate_overrides).set_display_name("quality gate")
        for task in (ev2, gate2):
            task.set_caching_options(False)
