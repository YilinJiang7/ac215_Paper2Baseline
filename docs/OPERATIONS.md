# Operations, training and deployment reference

Supporting details from previous milestones and the MS4 cloud deployment.
The MS4 local startup and deliverable map are in the [README](../README.md).
Run shell commands from the repository root unless a component directory is
specified. Historical MS3 settings and commands are labelled separately below.

## Monitoring

The processor and the backend write their logs to stdout/stderr in one format, `%(asctime)s %(levelname)s [service] %(message)s`; Cloud Run forwards both streams to **Cloud Logging**. What is logged:

| Line                                                                                                 | Where                         | Example from [docs/sample_run_ms3.log](sample_run_ms3.log)                                                                       |
| ---------------------------------------------------------------------------------------------------- | ----------------------------- | ------------------------------------------------------------------------------------------------------------------------------------- |
| Every Agent 2 / Agent 3 LLM call: provider, model, latency, token counts; failures log the exception | `backend/src/llm.py`          | `llm_call ok provider=vertex model=gemini-3.8-flash latency_ms=5499 input_tokens=3409 output_tokens=242`                              |
| Agent 2 resource selection with prompt version                                                       | `purpose_agent.py`            | `Retrieval trace paper=88ea9452a3e0 prompt=purpose_select_v1 selected_resources=['problem', 'method', 'experiments']`                 |
| Agent 2 decision with prompt version                                                                 | `purpose_agent.py`            | `Purpose decision paper=88ea9452a3e0 prompt=purpose_judge_v2 decision=relevant`                                                       |
| Agent 3 writer / reviewer resource selection                                                         | `code_agent.py`               | `Code-agent retrieval stage=reviewer paper=88ea9452a3e0 selected_resources=[...]`                                                     |
| Agent 1 run summary and cache hits                                                                   | `paper_processor/src/main.py` | `Created Paper Skill 88ea9452a3e0: resources=[...] stats={'pages': 28, 'units': 23, 'summarized': 19, 'missing': 0, 'seconds': 17.9}` |
| Every HTTP request with status code                                                                  | uvicorn                       | `"POST /pipeline HTTP/1.1" 200 OK`                                                                                                    |
| Errors                                                                                               | all                           | `logger.exception(...)` with traceback; the API returns 4xx/5xx with a message                                                        |

Milestone 4 adds one line per evaluation, written by `backend/src/result_evaluator.py`. It names the execution, the runner's status, the verdict, whether rules or the model decided, and the prompt version:

```text
Evaluation run=text_clf execution=20261201T000341-faa639 status=succeeded verdict=ok evaluated_by=llm prompt=result_eval_v1
```

When the model decided, the line follows the `llm_call` line of that call, so latency and token counts of an evaluation are in the log as well. The code runner and the dataset agent log in the same format under their own service tags.

Locally: `docker compose logs -f agent-backend paper-processor`. On Cloud Run, in Logs Explorer:

```text
resource.type="cloud_run_revision" resource.labels.service_name="backend" textPayload:"llm_call"
```

shows one line per Agent 2 / Agent 3 model call. Our lines are plain text, so Cloud Logging stores them with severity `DEFAULT` (the `*` in the screenshot) and the level is part of the text: `textPayload:" ERROR "` finds our own error lines, including `llm_call failed`. `severity>=ERROR` finds the request log entries that Cloud Run writes for 5xx responses. Token counts per call make the cost of a request visible: the sample run used about 40k input and 32k output tokens across seven backend calls.

**Evidence — Cloud Logging:** the query above in Logs Explorer on the deployed backend, covering the 24 hours before the historical screenshot: 21 `llm_call` lines, one per model call. The expanded line is from the 2026-11-10 run through the deployed frontend (run ID `722925327a44`, [API reference](API.md)): Gemini 3.8 Flash on Vertex AI, 5.3 s, 611 input and 68 output tokens. The `[agent-backend]` tag is the logger name, which is the same locally and on Cloud Run.

![Cloud Logging: llm_call lines from the deployed backend](images/cloud-logging.png)

Training and evaluation runs are tracked separately in W&B ([Training](#training-fine-tuning-the-agent-1-summarizer) and [Evaluation](#evaluation-base-vs-tuned) below).

## Training: fine-tuning the Agent 1 summarizer

Agent 1 step 2 summarizes one paper unit (a section or subsection) into `summary`, `facts` with source quotes and `secondary_tags`. We fine-tune **Gemini 3.5 Flash-Lite** on Vertex AI (PEFT/LoRA, adapter size 4, 2 epochs, location `us`) to do this the way the teacher model, Gemini 3.8 Flash with thinking, does. Training examples are teacher labels in the `unit_v1` format: 211 train and 56 validation units from 24 papers (one train unit whose teacher label failed is left out); the 6 test papers never enter tuning.

Full details, settings and rationale: [finetune/README.md](../finetune/README.md).

The training data comes before tuning: [finetune_data/](../finetune_data) selects and verifies the 30 papers and splits them by paper (seed 215, 18 / 6 / 6); Agent 1 step 1 cuts them into 329 units; [finetune/src/label_units.py](../finetune/src/label_units.py) labels each unit with the teacher (328 of 329 succeeded; one CQL unit failed because of control characters in its math text); and `build_jsonl.py` turns the train and validation labels into Vertex AI tuning files. All of these outputs are published under `gs://paper2baseline-data-2026/datasets/finetune-v1/` and tracked with DVC, so `dvc pull` at the repository root fetches them without calling any model ([Data and prompt versioning](#data-and-prompt-versioning)).

Reproduce a run from `finetune/`:

```bash
gcloud auth application-default login && uv run wandb login
uv run python src/build_jsonl.py --labels gs://paper2baseline-data-2026/datasets/finetune-v1/labels/unit_v1/ --upload
uv run python src/tune.py submit            # writes runs/<display_name>.json with every setting
uv run python src/tune.py wait <job_name>   # polls, then logs loss curves and token counts to W&B
```

Each submission is recorded in [finetune/runs/](../finetune/runs) (job name, data URIs, hyperparameters), so any run can be repeated. The logged run `summarizer-v1-20261109-0442` produced the tuned endpoint used by the processor.

**Evidence — W&B training run** `summarizer-v1-20261109-0442` (tuning job `6959540267426775040`, W&B run `tune-6959540267426775040`): validation loss falls from 0.457 to 0.379 over the two epochs and next-token accuracy on the validation set rises from 0.892 to 0.898.

![W&B training curves](images/wandb-tuning-train.png)

![W&B validation curves](images/wandb-tuning-eval.png)

![W&B run config](images/wandb-tuning-config.png)

## Evaluation: base vs tuned

[finetune/src/evaluate.py](../finetune/src/evaluate.py) runs the base and the tuned summarizer on held-out units, checks every fact quote against the source text, computes tag F1, and asks a judge model (Gemini 3.8 Flash) to score faithfulness and detail coverage. Results are logged to W&B with the full inputs, raw responses and judge explanations. Method, metrics and caveats: [docs/hezi_evaluation.md](hezi_evaluation.md).

The gold set ([finetune/src/gold_set.py](../finetune/src/gold_set.py)) is 12 units from the 6 test papers, two per paper, whose teacher labels were checked by hand against the paper: 118 of 120 facts are supported by their quote (2 had the wrong fact type) and 10 of 12 summaries were accepted. The checked labels are stored under `datasets/finetune-v1/eval/unit_v1/`.

On the 12-unit human-checked gold set ([saved summary](hezi_evaluation_results.json)):

| Metric                           |  Base | Tuned |
| -------------------------------- | ----: | ----: |
| Judge gold-fact coverage         | 55.0% | 66.7% |
| Judge key-detail coverage (1–5)  |  3.83 |  4.00 |
| Judge summary faithfulness (1–5) |  4.83 |  4.75 |
| Raw fact quote validity          | 94.7% | 86.2% |

The tuned model covers more of the gold facts at slightly lower quote validity; the [61-unit test run](hezi_test_evaluation_results.json) gives a similar picture (higher detail coverage and teacher agreement, lower precision of retained facts). These are trade-offs on a small sample, not a demonstrated general win.

## ML pipeline on Vertex AI

[pipeline/](../pipeline) defines a Vertex AI Pipeline (Kubeflow Pipelines v2) with the data steps and the tuning job:

```text
step 1 outline/units  →  teacher labels  →  tuning files (rebuild + compare)  →  tune (Vertex AI)
```

The data steps reuse existing outputs in `datasets/finetune-v1/` and never overwrite them; the tuning-files step stops the run if the rebuilt files differ from the published ones (unless `--publish`). The tuning step runs unless `--skip-tuning` is given. Steps run as `paper2baseline-runtime` with root `gs://paper2baseline-data-2026/pipelines`. Run it from `pipeline/`:

```bash
uv sync
uv run python run.py --compile-only    # writes summarizer_pipeline.yaml
uv run python run.py                   # compile and submit; prints the Vertex console link
uv run python run.py --skip-tuning     # data steps only
```

Details, image build and options: [pipeline/README.md](../pipeline/README.md).

**Evidence — pipeline run** `paper2baseline-summarizer-20261109223531` in the Vertex AI console: all five steps completed. The data steps rebuilt the tuning files from the published labels, and they matched the files used for the tuned model in the [training section](#training-fine-tuning-the-agent-1-summarizer) (211 train, 56 validation). The tune step then started tuning job `6690027977226321920` with the same settings (2 epochs, adapter size 4). Its W&B run `tune-6690027977226321920` logged the same training and validation loss at every step as `tune-6959540267426775040` (validation loss 0.457 → 0.379), so the pipeline reproduces that training run. The application keeps using the endpoint from the training section.

![Vertex AI pipeline run](images/vertex-pipeline.png)

## Deployment on Cloud Run

All five application services have been deployed and exercised on Cloud Run.
Full cloud deployment exceeds the MS4 local deployment-ready requirement;
the local Compose startup and browser acceptance evidence are documented in
[the local validation report](LOCAL_COMPOSE_VALIDATION.md).

### Milestone 4 configuration and validation

The five services are `paper-processor`, `backend`, `frontend`, `dataset-agent`,
and `runner`. The new Agent 4 services require authenticated requests. The backend
uses `AGENT4_GOOGLE_AUTH=true` to obtain an ID token for each target service and
has `roles/run.invoker` on those two services.

The Runner uses a separate `paper2baseline-runner` service account with
`roles/storage.objectUser` on the **managed folder**
`gs://paper2baseline-data-2026/runtime/`, rather than on the whole bucket.
Its volume mounts only `runtime/` at `/data`, with `DATA_ROOT=/data`.
It has no Vertex AI or Secret Manager role. Other services retain their existing
`/data/runtime` paths. The dataset and backend services enable
`rename-dir-limit=10000` on their Cloud Storage volumes so they can publish
completed dataset and generated-code directories.
Directory renames on this flat bucket are not atomic; consumers use the dataset
only after its preparation request completes.

[deploy-ms4.sh](../deploy-ms4.sh) records the deployment commands and backs up the
three existing service configurations before updating them. It expects the
processor, runner and dataset images tagged `ms4-3222269`, backend image
`ms4-json-recovery-v1`, and frontend image `ms4-workspace-v1` in
the project's Artifact Registry. Run it from the repository root in Cloud Shell
after building those images. Backend and frontend request timeouts are 3600s.

Cloud validation returned HTTP 200 for a real TD3 paper through generation,
execution, evaluation, one repair and re-execution. Both programs exited
successfully, but both evaluations were `suspicious` because the learned policy
underperformed its random baseline. This verifies the application flow, not
scientific reproduction quality. The final generated run is `a2a214f77a60`.

After deploying `ms4-json-recovery-v1`, an AdaNAG small-scale logistic regression
validation completed through the live streaming API in 312 seconds (run
`c7d3da6ec44f`). Execution succeeded and the Evaluator returned `ok`, with test
accuracy 0.766 versus a majority baseline of 0.506. Both splits contained 500
synthetic examples with columns `x1`, `x2`, `x3`, `x4`, and `label`. The report
marks the result `not_comparable` to the paper's original experiments.

The permission check also verified that the Runner cannot read the training
manifest under `datasets/finetune-v1/` (HTTP 403). Records are stored under
`runtime/deployment_checks/ms4-3222269/` in the existing bucket.

![Milestone 4 services](images/cloud-run-ms4-services.jpg)

### Milestone 3 deployment reference

The following three-service settings describe the earlier Milestone 3 deployment.
They are retained as history; the Milestone 4 configuration above adds Agent 4
and increases the backend/frontend timeouts.

The original system ran as three Cloud Run services in `us-central1`, one per Dockerfile, with images in Artifact Registry at `us-central1-docker.pkg.dev/paper2baseline/paper2baseline/`.

| Service                     | URL                                                  | Calls                              |
| --------------------------- | ---------------------------------------------------- | ---------------------------------- |
| `frontend` (Streamlit)      | https://frontend-62fjn5gcrq-uc.a.run.app             | `backend`                          |
| `backend` (FastAPI)         | https://backend-62fjn5gcrq-uc.a.run.app/docs         | `paper-processor`, Vertex AI       |
| `paper-processor` (FastAPI) | https://paper-processor-62fjn5gcrq-uc.a.run.app/docs | Vertex AI (tuned Agent 1 endpoint) |

#### Original configuration

| Setting         | `paper-processor`                                                                                       | `backend`                                                                                                      | `frontend`    |
| --------------- | ------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------- | ------------- |
| Port            | 8001                                                                                                    | 8000                                                                                                           | 8501          |
| Memory / CPU    | 2 GiB / 1                                                                                               | 1 GiB / 1                                                                                                      | 512 MiB / 1   |
| Request timeout | 900 s                                                                                                   | 900 s                                                                                                          | 900 s         |
| Concurrency     | 1                                                                                                       | 1                                                                                                              | default (80)  |
| Instances       | 0–2                                                                                                     | 0–2                                                                                                            | 0–2           |
| Storage         | bucket mounted at `/data`                                                                               | bucket mounted at `/data`                                                                                      | none          |
| Environment     | `GOOGLE_CLOUD_PROJECT`, `DATA_ROOT=/data/runtime`, `AGENT1_UNIT_MODEL` (tuned endpoint from the training section) | `GOOGLE_CLOUD_PROJECT`, `DATA_ROOT=/data/runtime`, `PAPER_PROCESSOR_URL`, `GITHUB_TOKEN` (from Secret Manager) | `BACKEND_URL` |

Why these settings:

- **Service account.** All three run as `paper2baseline-runtime@paper2baseline.iam.gserviceaccount.com`, which has Vertex AI User and object access on the data bucket, so no credentials file is baked into an image.
- **Timeout 900 s.** One end-to-end request took 5 min 27 s locally ([API reference](API.md)), above Cloud Run's 300 s default. The frontend waits up to 600 s for the backend.
- **Concurrency 1** for the processor and backend: each pipeline request is long and memory-heavy, so an instance handles one at a time and Cloud Run adds instances (up to 2) instead.
- **Shared storage.** Paper Skills, uploaded PDFs and generated code live in the Cloud Storage bucket `paper2baseline-data-2026`, mounted at `/data` in both the processor and the backend (Cloud Storage FUSE volume, second-generation execution environment). With `DATA_ROOT=/data/runtime`, files written by the processor are visible to the backend, and generated code can still be downloaded after an instance shuts down.
- **Service URLs.** `PAPER_PROCESSOR_URL` and `BACKEND_URL` point to the deployed services instead of the Docker Compose service names.
- **Access.** The services are deployed with `--no-allow-unauthenticated` and then opened with an `allUsers` invoker binding, because the frontend calls the backend without an identity token. The new Milestone 4 Dataset Agent and Runner remain private. Anyone with the URL can therefore run the pipeline, which spends the project's Vertex AI quota.
- **Secrets.** The only secret is `GITHUB_TOKEN`, which Agent 3 sends with its GitHub repository search to get the authenticated rate limit (30 instead of 10 searches per minute). It is a fine-grained token with read-only access to public repositories, stored in **Secret Manager** as `github-token`; the runtime service account has `roles/secretmanager.secretAccessor` on it, and the backend reads it with `--set-secrets=GITHUB_TOKEN=github-token:latest`. No secret is stored in the repository or in an image. Gemini needs no key, because Vertex AI is called as the service account.

### First deployment (Milestone 3 reference)

Build the three images first (commands under _Redeploy_ below). Store the GitHub token once: in the console, Secret Manager → create secret `github-token` → paste the token as the secret value. Then grant access and deploy in dependency order, from Cloud Shell:

```bash
gcloud secrets add-iam-policy-binding github-token --project=paper2baseline \
  --member=serviceAccount:paper2baseline-runtime@paper2baseline.iam.gserviceaccount.com \
  --role=roles/secretmanager.secretAccessor

REPO=us-central1-docker.pkg.dev/paper2baseline/paper2baseline
SA=paper2baseline-runtime@paper2baseline.iam.gserviceaccount.com
R="--project=paper2baseline --region=us-central1"
VOL="--execution-environment=gen2 --add-volume=name=shared-data,type=cloud-storage,bucket=paper2baseline-data-2026 --add-volume-mount=volume=shared-data,mount-path=/data"

gcloud run deploy paper-processor $R --image=$REPO/paper-processor:milestone3 --port=8001 \
  --service-account=$SA --memory=2Gi --cpu=1 --timeout=900 --concurrency=1 \
  --min-instances=0 --max-instances=2 --no-allow-unauthenticated $VOL \
  --set-env-vars=GOOGLE_CLOUD_PROJECT=paper2baseline,DATA_ROOT=/data/runtime,AGENT1_UNIT_MODEL=projects/959795059814/locations/us/endpoints/8538156390424772608

gcloud run deploy backend $R --image=$REPO/backend:milestone3 --port=8000 \
  --service-account=$SA --memory=1Gi --timeout=900 --concurrency=1 \
  --min-instances=0 --max-instances=2 --no-allow-unauthenticated $VOL \
  --set-secrets=GITHUB_TOKEN=github-token:latest \
  --set-env-vars=GOOGLE_CLOUD_PROJECT=paper2baseline,DATA_ROOT=/data/runtime,PAPER_PROCESSOR_URL=$(gcloud run services describe paper-processor $R --format='value(status.url)')

gcloud run deploy frontend $R --image=$REPO/frontend:milestone3 --port=8501 \
  --service-account=$SA --memory=512Mi --timeout=900 \
  --min-instances=0 --max-instances=2 --no-allow-unauthenticated \
  --set-env-vars=BACKEND_URL=$(gcloud run services describe backend $R --format='value(status.url)')

for s in paper-processor backend frontend; do
  gcloud run services add-iam-policy-binding $s $R --member=allUsers --role=roles/run.invoker
done
```

### Redeploy the original three services (Milestone 3 reference)

For current Milestone 4 image tags and configuration, use `deploy-ms4.sh` as
described above. The commands below preserve the original MS3 procedure.

Run these in Cloud Shell (project `paper2baseline`). Images are built by Cloud Build, so no local Docker or gcloud install is needed.

One-time setup, so Cloud Shell can clone this private repository:

```bash
gh auth login --hostname github.com --git-protocol https --web
git clone -b milestone3 https://github.com/YilinJiang7/ac215_Paper2Baseline.git ~/ac215_Paper2Baseline
```

`gh` prints a one-time code; enter it at https://github.com/login/device. If the prompt hangs after "Press Enter to open github.com/login/device", rerun with `GH_BROWSER=echo` in front.

Get the latest code and set shared variables:

```bash
cd ~/ac215_Paper2Baseline && git pull
REPO=us-central1-docker.pkg.dev/paper2baseline/paper2baseline
R="--project=paper2baseline --region=us-central1"
```

**Frontend** (build context `frontend/`):

```bash
gcloud builds submit frontend --project=paper2baseline --tag=$REPO/frontend:milestone3
gcloud run services update frontend $R --image=$REPO/frontend:milestone3
```

**Backend** (build context `backend/`):

```bash
gcloud builds submit backend --project=paper2baseline --tag=$REPO/backend:milestone3
gcloud run services update backend $R --image=$REPO/backend:milestone3
```

**Paper processor** (build context is the repo root, because the image also copies `agent1/`, so it needs a build config instead of `--tag`):

```bash
cat > /tmp/paper-processor-build.yaml <<EOF
steps:
- name: gcr.io/cloud-builders/docker
  args: [build, -f, paper_processor/Dockerfile, -t, $REPO/paper-processor:milestone3, .]
images: [$REPO/paper-processor:milestone3]
EOF
gcloud builds submit . --project=paper2baseline --config=/tmp/paper-processor-build.yaml
gcloud run services update paper-processor $R --image=$REPO/paper-processor:milestone3
```

`gcloud run services update` only swaps the image and keeps the service's existing port, service account, environment variables, memory and timeout. Re-running it with the same `:milestone3` tag still picks up the new build, because Cloud Run pins the image digest at deploy time. Check which build a service is running with:

```bash
gcloud run services describe frontend $R --format='value(status.latestReadyRevisionName)'
```

**Evidence — deployed service answering a request:**

```bash
curl https://backend-62fjn5gcrq-uc.a.run.app/health
curl https://paper-processor-62fjn5gcrq-uc.a.run.app/health
```

The screenshot was taken with an identity token in the request; the services currently also accept requests without one.

![Cloud Run backend and paper processor answering /health](images/cloud-run-curl.png)

## Data and prompt versioning

- **Dataset and training data (DVC).** [dvc.yaml](../dvc.yaml) defines four stages: `papers` (select and download), `outline` (Agent 1 step 1 units), `label` (teacher labels) and `build_jsonl` (tuning files). Each stage lists the code and prompt files it depends on, and [dvc.lock](../dvc.lock) pins the hash of every output. The outputs were produced by the scripts above and recorded with `dvc commit`; the remote is `gs://paper2baseline-data-2026/dvc-store`.

  ```bash
  dvc pull      # fetch the exact dataset, units, labels and tuning files (needs gcloud ADC)
  dvc status    # after editing a prompt or script: lists the stages whose outputs are now stale
  ```

  `dvc repro` would rerun the stale stages, including teacher labelling, which calls Gemini 3.8 Flash on every unit (cost, and the new labels will not be identical), so a prompt change should become a new version (`unit_v2`, `finetune-v2`) rather than overwrite `finetune-v1`.

- **Prompts** are versioned files in git: Agent 1 in [agent1/src/agent1/prompts/](../agent1/src/agent1/prompts) (`outline_v1`, `unit_v1`, `meta_v1`), Agent 2 in [backend/src/prompts/](../backend/src/prompts) (`purpose_select_v1`, `purpose_judge_v1`, `purpose_judge_v2`), Agent 3 in [backend/src/prompts/code/](../backend/src/prompts/code), the Agent 4 evaluation in [backend/src/prompts/evaluation/](../backend/src/prompts/evaluation) (`result_eval_v1`). Editing a prompt means adding a new version; the active version is logged with every run.
- **Paper Skills** carry `schema_version` (`paper-skill-v2`), `outline_version`, `unit_version`, `meta_version`, the models used and a combined `pipeline_version`; the processor reuses a cached skill only when its `pipeline_version` matches the running code.
- **Generated code** records provider, model, prompt versions, selected resources and the review in `_generation_metadata.json`.
- **Agent 4 records** carry a schema version: `dataset_card_v1`, `execution_v1`, `evaluation_v1`. The runner stores a SHA-256 of the files it ran (`code_sha256`) and the evaluation report repeats it together with the prompt version and the model. Each revised bundle has a separate `run_id` and records its parent in the generation metadata. A verdict can therefore be matched to one version of the code.
- **Training runs** are recorded in [finetune/runs/](../finetune/runs) and in W&B; evaluation runs upload their inputs, outputs and code snapshot as a W&B artifact.
