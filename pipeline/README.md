# pipeline: Vertex AI pipeline for the Agent 1 unit summarizer

Automated retraining with a quality gate on Vertex AI Pipelines (Kubeflow Pipelines v2).
Built in Milestone 3 (data steps and tuning); the new-data, evaluation, gate and
candidate steps were added in Milestone 5. How triggers, data, thresholds and
promotion fit together: [docs/ML_WORKFLOW.md](../docs/ML_WORKFLOW.md).

```
new data -> step 1 -> teacher labels -> tuning files -> tune -> evaluate -> gate -> candidate
```

| Step | Runs (all in the `finetune` image) |
|---|---|
| New data | `finetune/src/retrain_data.py build`: new folder `datasets/finetune-r<stamp>/` with the base papers plus papers uploaded since the production model was trained (new papers go to train) |
| Step 1 | `finetune/src/pipeline_steps.py step1` on the new folder (reuses units when they exist for the current outline version) |
| Teacher labels | `finetune/src/retrain_labels.py`: `label_units.py` pointed at the new folder; only units without a label cost a call. `datasets/finetune-v1` is never relabelled |
| Tuning files | `finetune/src/pipeline_steps.py tuning-files`: `train.jsonl` / `val.jsonl` for the new folder |
| Tune | `finetune/src/tune.py submit --wait`: Vertex AI tuning job; outputs job, model and endpoint |
| Evaluate | `finetune/src/evaluate_step.py`: `evaluate.py` + `judge_evaluation.py`, base vs tuned on the fixed 61 test units; results in `gs://paper2baseline-data-2026/evaluations/unit_summarizer/` |
| Gate | `finetune/src/gate.py`: every threshold must hold, otherwise the run ends here |
| Candidate | `finetune/src/model_registry.py propose`: the passing model becomes the candidate in `models/unit_summarizer/current.json` (refused while another candidate is pending) |

With `--evaluate-only <endpoint>` the pipeline runs only evaluate and gate on an existing model.

## GCP resources

Set up in project `paper2baseline` for this pipeline; the registry is meant to be shared with deployment.

| Resource | Details |
|---|---|
| APIs | Vertex AI (`aiplatform`), Artifact Registry (`artifactregistry`), Cloud Build (`cloudbuild`). The Cloud Run API is not enabled yet. |
| Docker repository | `paper2baseline` in `us-central1` (Artifact Registry): `us-central1-docker.pkg.dev/paper2baseline/paper2baseline/`. Holds `finetune:latest`, the tune step's image. Other services can push their images here too. |
| Service account | `paper2baseline-runtime@paper2baseline.iam.gserviceaccount.com`. Pipeline steps run as this account. It has object access on the bucket and **Vertex AI User** (`roles/aiplatform.user`) on the project, which lets the pipeline start a tuning job. |
| Pipeline root | `gs://paper2baseline-data-2026/pipelines` |

Local development and testing use your own Application Default Credentials (`gcloud auth application-default login`), not this service account.

## Image

The tune step uses `us-central1-docker.pkg.dev/paper2baseline/paper2baseline/finetune:latest`, built from `finetune/Dockerfile` with the repository root as context (it needs `agent1/`). Vertex runs amd64, so on an Apple Silicon Mac build for that platform:

```bash
gcloud auth configure-docker us-central1-docker.pkg.dev     # once per machine
docker buildx build --platform linux/amd64 -f finetune/Dockerfile \
  -t us-central1-docker.pkg.dev/paper2baseline/paper2baseline/finetune:latest --push .
```

`cloudbuild.yaml` builds the same image on Cloud Build, but the project currently has no service account Cloud Build can use (no default Compute Engine account); it works once one is set up.

## Run

```bash
uv sync
uv run python run.py --compile-only                     # writes summarizer_pipeline.yaml
uv run python run.py                                    # retrain: compile and submit; prints the Vertex console link
uv run python run.py --epochs 4                         # override a parameter
uv run python run.py --skip-tuning                      # new data and data steps only (no tuning job)
uv run python run.py --evaluate-only <endpoint>         # evaluate + gate an existing model
uv run python run.py --evaluate-only <endpoint> --gate-override summary_faithfulness_mean=4.95   # gate blocks it
uv run python run.py --no-propose                       # retrain and gate, but do not record a candidate
```

`.github/workflows/retrain.yml` runs the same `run.py` after building the image for
its commit (`P2B_FINETUNE_IMAGE` selects the image tag at compile time).

The data steps run `label_units.py` and `build_jsonl.py` as a manual run does;
`split.json` is read from the dataset folder in the bucket because the image does
not contain `finetune_data/`. The original `labels` step (`labels_op`) only works
for `finetune-v1` and is not part of the retraining branch.

The pipeline runs in `us-central1` as `paper2baseline-runtime@paper2baseline.iam.gserviceaccount.com`, with `gs://paper2baseline-data-2026/pipelines` as its root. That account has Vertex AI User on the project (to start the tuning job) and object access on the bucket. W&B logging is skipped inside the pipeline because no API key is passed in; run `uv run python src/tune.py log <job>` from `finetune/` afterwards to record the run.
