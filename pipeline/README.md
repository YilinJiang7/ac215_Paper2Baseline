# pipeline: Vertex AI pipeline for the Agent 1 unit summarizer

MS3 requirement 3: an automated workflow on Vertex AI Pipelines (Kubeflow Pipelines v2).

```
data steps  ->  tune  ->  evaluate
```

| Step | Status | Runs |
|---|---|---|
| Data: step 1 → teacher labels → tuning files | done | `finetune/src/pipeline_steps.py` in the `finetune` image. By default it reuses the step 1 output and labels in `datasets/finetune-v1/` (no model calls; existing data is never overwritten), rebuilds `train.jsonl` / `val.jsonl` with `build_jsonl.py`, checks that they match the published files, and passes their URIs to the tune step |
| Tune | done | `finetune/src/tune.py submit --wait` in the `finetune` image: starts a Vertex AI tuning job, waits, outputs job, model and endpoint |
| Evaluate base vs tuned | not added yet | reads the endpoint from the tune step's output |

This folder is new in Milestone 3.

## GCP resources

Set up in project `paper2baseline` for this pipeline; the registry is meant to be shared with deployment.

| Resource | Details |
|---|---|
| APIs | Vertex AI (`aiplatform`), Artifact Registry (`artifactregistry`), Cloud Build (`cloudbuild`). The Cloud Run API is not enabled yet. |
| Docker repository | `paper2baseline` in `us-central1` (Artifact Registry): `us-central1-docker.pkg.dev/paper2baseline/paper2baseline/`. Holds `finetune:latest`, the tune step's image. Other services can push their images here too. |
| Service account | `paper2baseline-runtime@paper2baseline.iam.gserviceaccount.com`. Pipeline steps run as this account. It has object access on the bucket, but it still needs **Vertex AI User** (`roles/aiplatform.user`) on the project before the pipeline can start a tuning job. Only a project owner can grant it. |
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
uv run python run.py --compile-only    # writes summarizer_pipeline.yaml
uv run python run.py                   # compile and submit; prints the Vertex console link
uv run python run.py --epochs 4        # override a parameter
uv run python run.py --skip-tuning     # data steps only (no tuning job, a few minutes)
```

Data step options: `--no-reuse-labels --label-limit N` labels missing units (resuming, never overwriting); `--no-reuse-step1` rebuilds step 1 only when no output exists for that `outline_version`; `--publish` replaces published tuning files if a rebuild differs. The data steps run `label_units.py` and `build_jsonl.py` exactly as a manual run does; `split.json` is read from the bucket because the image does not contain `finetune_data/`.

The pipeline runs in `us-central1` as `paper2baseline-runtime@paper2baseline.iam.gserviceaccount.com`, with `gs://paper2baseline-data-2026/pipelines` as its root. That account needs Vertex AI User on the project (to start the tuning job) and object access on the bucket (it has this). W&B logging is skipped inside the pipeline because no API key is passed in; run `uv run python src/tune.py log <job>` from `finetune/` afterwards to record the run.
