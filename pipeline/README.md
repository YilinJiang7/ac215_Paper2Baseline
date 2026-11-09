# pipeline: Vertex AI pipeline for the Agent 1 unit summarizer

MS3 requirement 3: an automated workflow on Vertex AI Pipelines (Kubeflow Pipelines v2).

```
data steps (Tong)  ->  tune  ->  evaluate (Hazel)
```

| Step | Status | Runs |
|---|---|---|
| Data: step 1 → teacher labels → `build_jsonl` | to be added (Tong) | until then the pipeline starts from `datasets/finetune-v1/vertex/unit_v1/` |
| Tune | done | `finetune/src/tune.py submit --wait` in the `finetune` image: starts a Vertex AI tuning job, waits, outputs job, model and endpoint |
| Evaluate base vs tuned | to be added (Hazel) | reads the endpoint from the tune step's output |

This folder is new in Milestone 3.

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
```

The pipeline runs in `us-central1` as `paper2baseline-runtime@paper2baseline.iam.gserviceaccount.com`, with `gs://paper2baseline-data-2026/pipelines` as its root. That account needs Vertex AI User on the project (to start the tuning job) and object access on the bucket (it has this). W&B logging is skipped inside the pipeline because no API key is passed in; run `uv run python src/tune.py log <job>` from `finetune/` afterwards to record the run.
