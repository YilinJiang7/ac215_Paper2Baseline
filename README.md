# Paper2Baseline — Milestone 4

Paper2Baseline turns research PDFs plus an experiment purpose into a baseline codebase. Agent 1 converts each paper into a structured **Paper Skill**, Agent 2 judges which papers fit the purpose, Agent 3 searches GitHub and, when nothing suitable exists, writes and reviews a codebase, and Agent 4 runs that code on a small dataset and evaluates the result.

Milestone 4 adds Agent 4 in three steps: a dataset agent, a sandboxed code runner and an evaluation step.

**Team** (main responsibility in Milestone 4; everyone can speak to every part):

| Member        | Main responsibility                                                                                       |
| ------------- | --------------------------------------------------------------------------------------------------------- |
| Hezi Jiang    | Upgrade Agent 3: executable output (entry command, dependencies), revision from Agent 4 feedback |
| Ylesia Wu     | Agent 4: dataset agent and code runner                                                                    |
| Yilin Jiang   | Agent 4: evaluation step, `POST /evaluations`, evaluation tests                                           |
| Tong Zhou     | CI: tests, lint, container builds, coverage; API tests; browser end-to-end tests                          |
| Mingjiao Diao | Frontend, Docker Compose, integration of the full flow, design document, screenshots and demo             |

- [1. What changed since Milestone 3](#1-what-changed-since-milestone-3)
- [2. System overview](#2-system-overview)
- [3. Application design](#3-application-design)
- [4. Setup and local run](#4-setup-and-local-run)
- [5. Agent 3: executable output and revision](#5-agent-3-executable-output-and-revision)
- [6. Agent 4: dataset, execution, evaluation](#6-agent-4-dataset-execution-evaluation)
- [7. Frontend](#7-frontend)
- [8. API](#8-api)
- [9. Tests](#9-tests)
- [10. Continuous integration](#10-continuous-integration)
- [11. Monitoring](#11-monitoring)
- [12. Training: fine-tuning the Agent 1 summarizer](#12-training-fine-tuning-the-agent-1-summarizer)
- [13. Evaluation: base vs tuned](#13-evaluation-base-vs-tuned)
- [14. ML pipeline on Vertex AI](#14-ml-pipeline-on-vertex-ai)
- [15. Deployment on Cloud Run](#15-deployment-on-cloud-run)
- [16. Data and prompt versioning](#16-data-and-prompt-versioning)
- [17. Limitations and next steps](#17-limitations-and-next-steps)

## 1. What changed since Milestone 3

| Area                | Milestone 3                                     | Milestone 4                                                                                                                                                                                  |
| ------------------- | ----------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Generated code      | Reviewed and syntax-checked, never executed     | Agent 4 prepares a small dataset, runs the code in a sandbox and evaluates the result (section 6)                                                                                            |
| Data for a run      | None                                            | Dataset agent ([dataset_agent/](dataset_agent/)): a sample of a Hugging Face dataset or generated data, described in a dataset card                                                          |
| Execution           | None                                            | Code runner ([runner/](runner/)): a container without credentials that installs the dependencies, runs the code with a timeout and records status, logs and metrics                          |
| Evaluation of a run | None                                            | Evaluation step in the backend ([backend/src/result_evaluator.py](backend/src/result_evaluator.py)): a verdict, whether the numbers can be compared with the paper, and feedback for Agent 3 |
| API                 | Four backend endpoints, two processor endpoints | Adds `POST /evaluations` on the backend; the runner and the dataset agent have their own APIs (section 8)                                                                                    |
| CI                  | None                                            | GitHub Actions on every push and pull request: lint, six component test suites with coverage (50% gate on the API services), frontend AppTest, browser end-to-end tests, and a build and health check of all five images (section 10) |
| Backend tests       | 30                                              | Unit and integration suites for Agent 3/4, evaluation, streaming and JSON recovery; current counts in CI (section 9)                                                                                                    |

## 2. System overview

```text
Streamlit frontend (:8501)
    │  purpose + PDFs
    ▼
agent-backend (FastAPI, :8000)
    │  POST /process per PDF                 ┌──────────────────────────────┐
    ├──────────────────────────────────────▶ │ paper-processor (FastAPI, :8001)
    │                                        │   agent1: outline → tuned summarizer → merge/metadata
    │  Paper Skills via shared /data         └──────────────────────────────┘
    ├── Agent 2  purpose matching  (Gemini 3.8 Flash)
    ├── Agent 3  GitHub search → Writer ↔ Reviewer  (Gemini 3.8 Flash)
    ▼
generated/<run_id>/        code + _generation_metadata.json
    │
    ▼  Agent 4
dataset-agent (:8003)      small dataset + dataset card   → datasets/<run_id>/<dataset_id>/
runner        (:8002)      runs the code in a sandbox     → executions/<run_id>/<execution_id>/
    │
    ├── repairable failure → Writer repairs once → Runner reuses the same dataset
    ▼
final bundle + execution result

POST /evaluations         evaluates a finished execution → evaluations/<run_id>/<execution_id>.json
```

When both Agent 4 service URLs are configured, `/pipeline` prepares data and validates generated bundles with up to two Runner executions. The Evaluator assesses each completed execution. Use `POST /evaluations` to request a fresh report for a completed run.

Services:

| Service           | Code                                                      | Role                                                                         |
| ----------------- | --------------------------------------------------------- | ---------------------------------------------------------------------------- |
| `paper-processor` | [paper_processor/](paper_processor/) + [agent1/](agent1/) | Runs Agent 1 and writes Paper Skills to `/data/skills/<paper_id>/`           |
| `agent-backend`   | [backend/](backend/)                                      | Agents 2 and 3, GitHub tool, LLM client, Agent 4 evaluation, API             |
| `dataset-agent`   | [dataset_agent/](dataset_agent/)                          | Agent 4: prepares a small dataset for a generated codebase                   |
| `runner`         | [runner/](runner/)                                        | Agent 4: executes the generated code; has no model access and no credentials |
| `frontend`        | [frontend/](frontend/)                                    | Streamlit UI                                                                 |

Services share artifacts through the `/data` volume (`DATA_ROOT`). The dataset and execution APIs also return structured results to the backend for validation and repair:

| Folder                                     | Written by      | Content                                                   |
| ------------------------------------------ | --------------- | --------------------------------------------------------- |
| `skills/<paper_id>/`                       | paper-processor | Paper Skill: manifest and one reference file per section  |
| `generated/<run_id>/`                      | Agent 3         | generated code, writer draft, review, generation metadata |
| `datasets/<run_id>/<dataset_id>/`          | dataset-agent   | data files and `dataset_card.json`                        |
| `executions/<run_id>/<execution_id>/`      | runner          | `result.json`, logs, files the program created            |
| `evaluations/<run_id>/<execution_id>.json` | agent-backend   | evaluation report                                         |

Offline components: [finetune_data/](finetune_data/) (dataset), [finetune/](finetune/) (labelling, tuning, evaluation), [pipeline/](pipeline/) (Vertex AI Pipeline).

Repository layout, mapped to the roles in the course [project-setup template](https://github.com/dlops-io/project-setup-template/tree/milestone3) (our folders sit at the repository root and keep their Milestone 2 names):

| Template role                       | Here                                                                                                                    |
| ----------------------------------- | ----------------------------------------------------------------------------------------------------------------------- |
| `api-service`                       | [backend/](backend/), [runner/](runner/), [dataset_agent/](dataset_agent/)                                              |
| `frontend-app`                      | [frontend/](frontend/)                                                                                                  |
| `data-processor` / `data-collector` | [paper_processor/](paper_processor/) + [agent1/](agent1/) at run time; [finetune_data/](finetune_data/) for the dataset |
| `model-training`                    | [finetune/](finetune/)                                                                                                  |
| `ml-workflow`                       | [pipeline/](pipeline/)                                                                                                  |
| `model-deploy` / `deployment`       | Cloud Run configuration (section 15)                                                                                    |

Each component has its own `Dockerfile` and `pyproject.toml`; Python dependencies are pinned with a committed `uv.lock` and installed with `uv sync --frozen` in the images, so every build installs the same versions. Tests live in each component's `tests/`.

GCP resources (project `paper2baseline`):

| Resource                | Value                                                                                                        |
| ----------------------- | ------------------------------------------------------------------------------------------------------------ |
| Bucket                  | `gs://paper2baseline-data-2026` (datasets, DVC remote, pipeline root)                                        |
| Tuned endpoint          | `projects/959795059814/locations/us/endpoints/9195822673509220352` (Gemini 3.5 Flash-Lite + LoRA, `unit_v1`) |
| Runtime service account | `paper2baseline-runtime@paper2baseline.iam.gserviceaccount.com` (pipeline steps and Cloud Run)               |
| Artifact Registry       | `us-central1-docker.pkg.dev/paper2baseline/paper2baseline/`                                                  |
| W&B project             | `ylesia2002-harvard-university/paper2baseline`                                                               |

## 3. Application design

The application has five services: Streamlit frontend, FastAPI backend, Paper
Processor, Dataset Agent and Runner. Agents 2 and 3 and the Agent 4 Evaluator
share the backend; Agent 4 also includes dataset preparation and execution.
Service boundaries, technologies, artifact contracts, data-flow and runtime
sequence diagrams are documented in [the Milestone 4 architecture document](docs/ARCHITECTURE.md).

The primary flow is: enter an experiment purpose → upload PDFs → follow live
progress → inspect Paper Skills and relevance → obtain a repository recommendation
or generated code → inspect execution, metrics and evaluation. An existing
repository is recommended without being executed. Generated code can be repaired
once from actual dataset, execution and evaluation feedback.

The interface provides four result tabs, code/JSON downloads, visible loading,
empty/error states and a New experiment action. Execution success, evaluation
approval and comparability to the paper are shown separately. The architecture
document includes an implemented UI wireframe and the state-by-state user flow.

## 4. Setup and local run

Requirements: Docker Desktop (Compose v2) and the [gcloud CLI](https://cloud.google.com/sdk/docs/install). No API keys: every model call goes to Vertex AI with your Google credentials.

```bash
git clone --branch milestone4 https://github.com/YilinJiang7/ac215_Paper2Baseline.git
cd ac215_Paper2Baseline

gcloud config set project paper2baseline
gcloud auth application-default login         # one-time local Google authorization
gcloud auth application-default set-quota-project paper2baseline

cp .env.example .env                          # defaults are fine; GITHUB_TOKEN is optional
docker compose up --build -d --wait
```

Cloud Console login does not create local credentials. The ADC sign-in above
must use an account with access to the project and Vertex AI endpoint. ADC is
stored outside the repository; never copy its contents into `.env` or commit it.
Compose mounts `~/.config/gcloud/application_default_credentials.json` read-only
into the processor, backend and dataset agent containers. Runner has no ADC mount
and does not receive `.env`. A missing credential file fails startup rather than
silently creating a directory at the mount source.

Host ports default to frontend **8501**, backend **8000** and processor **8001**,
bound to `127.0.0.1`. If another project uses those ports, set
`P2B_FRONTEND_PORT`, `P2B_BACKEND_PORT` and `P2B_PROCESSOR_PORT` in `.env` before
starting Compose. This workstation uses **8502**, **8800** and **8801**. Internal
service URLs are unchanged. Dataset Agent and Runner are not published on host
ports. Health checks and dependency readiness are included for all five services.

Check the default-port stack (substitute the host ports you selected):

```bash
curl --fail http://localhost:8001/health; echo    # {"status":"ok","pipeline_version":"ab12d6d79303"}
curl --fail http://localhost:8000/health; echo    # {"status":"ok"}
curl --fail http://localhost:8501/_stcore/health  # ok
```

Open the local frontend in the browser and upload a PDF. The frontend container
must use `BACKEND_URL=http://agent-backend:8000`, not a Cloud Run URL. Subsequent
starts need only `docker compose up --build -d --wait`; Google authorization and
creating `.env` are one-time setup steps. In Google's consent flow, allow the
requested Google Cloud access (`cloud-platform`); granting only email access does
not produce usable ADC. To inspect the stack, use
`docker compose ps` and `docker compose logs --tail=100`. To stop it without
removing local artifacts, use `docker compose down` (without `--volumes`).

Common setup failures:

| Symptom | Resolution |
|---|---|
| `.env` not found | Copy `.env.example` to `.env` once |
| ADC bind source does not exist | Complete `gcloud auth application-default login` on this laptop |
| Port already allocated | Set the three `P2B_*_PORT` values in `.env`; preserve other running projects |
| Vertex AI permission/quota-project error | Select a project-authorized Google account and set the ADC quota project |
| Stack is up but the UI still points to cloud | Open the Compose frontend host port; an older standalone Streamlit process is a different application instance |

Open the configured frontend port (default http://localhost:8501), enter an
experiment purpose, upload PDFs and click **Generate baseline →**.
`docker compose logs -f` follows the logs; `docker compose down` stops the stack
and preserves the named-volume artifacts. See the [local five-service validation
record](docs/LOCAL_COMPOSE_VALIDATION.md) for the laptop's actual ports, routing
checks and browser experiment evidence.

Settings in `.env` (see [.env.example](.env.example)):

| Variable                                        | Default                                  | Meaning                                                                               |
| ----------------------------------------------- | ---------------------------------------- | ------------------------------------------------------------------------------------- |
| `LLM_PROVIDER`                                  | `vertex`                                 | `vertex` or `openai` (Agents 2 and 3)                                                 |
| `GEMINI_MODEL`                                  | `gemini-3.8-flash`                       | Model for Agents 2 and 3                                                              |
| `GOOGLE_CLOUD_LOCATION`                         | `global`                                 | Vertex AI location for that model                                                     |
| `AGENT1_UNIT_MODEL`                             | tuned endpoint                           | Summarizer used by Agent 1 step 2 (set to `gemini-3.5-flash-lite` for the base model) |
| `AGENT2_JUDGE_PROMPT` / `AGENT2_SELECT_PROMPT`  | `purpose_judge_v2` / `purpose_select_v1` | Agent 2 prompt versions                                                               |
| `AGENT2_MIN_RESOURCES` / `AGENT2_MAX_RESOURCES` | `2` / `4`                                | How many resources Agent 2 is asked to load                                           |
| `PAPER_PROCESSOR_TIMEOUT`                       | `600`                                    | Seconds the backend waits for one paper                                               |
| `GITHUB_TOKEN`                                  | empty                                    | Raises the GitHub search rate limit                                                   |
| `OPENAI_API_KEY`, `OPENAI_MODEL`                | —                                        | Only when `LLM_PROVIDER=openai`                                                       |

Local URLs:

| Service                               | URL                        |
| ------------------------------------- | -------------------------- |
| Frontend                              | http://localhost:8501      |
| Agent backend, interactive API docs   | http://localhost:8000/docs |
| Paper processor, interactive API docs | http://localhost:8001/docs |

## 5. Agent 3: executable output and revision

Generated ZIPs include a root `main.py`, a `pyproject.toml` with runtime dependencies, and a README with setup and launch instructions. Generation metadata exposes the Runner's argument array as `entry_command`, for example `["python", "main.py", "--split", "test"]`. Programs that need prepared data read `P2B_DATA_DIR`. Evaluation commands write their computed metrics to `metrics.json`.

For the initial bundle, the Reviewer traces the documented commands and sends findings to the Writer. The Writer can revise twice, with a review after each revision. The backend checks Python syntax and the artifact contract for each bundle.

If Agent 4 reports a repairable execution failure, the Writer receives the original files, dataset card and Runner result, including actual filenames, column names, and execution errors. One Writer repair passes static checks and goes directly to the Runner on the same dataset. Each evaluated code version has its own `run_id` and ZIP. The repaired version shares the first version's `experiment_id` and records `parent_run_id` and `feedback_execution_id`.

See [docs/writer_reviewer.md](docs/writer_reviewer.md) for the metadata and feedback contract.

## 6. Agent 4: dataset, execution, evaluation

Agent 4 runs generated code on a small dataset. When the Writer repairs a bundle, the Runner checks the new version on the same dataset. A finished execution can be submitted to the evaluation endpoint for a verdict and a comparison with paper results. The three steps are separate so that the step that executes model-written code has no credentials and no model access.

### 6.1 Dataset agent

Generated code needs data to run on. The dataset agent ([dataset_agent/](dataset_agent/)) prepares one small dataset for a generated codebase and describes it in a dataset card. It runs after Agent 3 has written the code, so the files can follow what that code reads. It is its own service because it calls a model and the Hugging Face Hub, and the runner must be able to do neither.

It works in four steps and makes at most two model calls:

1. **What does the code read?** One Gemini call reads the README and the Python files of `generated/<run_id>/` and returns a requirement: file names, format, delimiter, header, column names and types, label classes ([prompt](dataset_agent/src/prompts/dataset_requirement_v1.txt)). A program that creates its own data needs none, and the card has mode `none`.
2. **Where does the data come from?** One Gemini call sees the requirement and what the Paper Skill says about the paper's datasets. It answers with a Hugging Face dataset and a column mapping, or asks for generated data ([prompt](dataset_agent/src/prompts/dataset_plan_v1.txt)).
3. **Files.** From the Hub: at most 2,000 rows per file, sampled from a shuffled window of the first 20,000 rows of a split and read by streaming, so the dataset is never downloaded whole. Generated: a seeded generator driven by the column schema. Columns are renamed and ordered as the code expects, and delimited text is written with the delimiter and header the code splits on.
4. **Card.** `dataset_card.json` is written next to the files.

The model's plan is checked by code before it is used, and anything doubtful becomes generated data:

| Situation                                                        | Result                                         |
| ---------------------------------------------------------------- | ---------------------------------------------- |
| Repository not on the Hub, private or gated                      | generated                                      |
| No split given for an expected file                              | generated                                      |
| Expected column missing after the mapping, or a nested value     | generated, available columns in the card notes |
| Image or array data (`npz`)                                      | generated, the model is not asked              |
| The model cannot be reached or returns an invalid plan           | generated                                      |

Generated data is a stand-in for checking that the code runs end to end. Features depend on the label, and 20% of the rows get a random class, so a working model scores above chance but not perfectly. No model-written code is executed in this service.

The card's `mode` tells the evaluation step (6.3) how far a result can be compared with the paper:

| `mode`                 | Data                                         | Comparable with the paper |
| ---------------------- | -------------------------------------------- | ------------------------- |
| `paper_dataset_subset` | a sample of the dataset the paper used       | on a subset               |
| `substitute_dataset`   | another real dataset for the same task       | no, same task only        |
| `synthetic`            | generated from the column schema             | no                        |
| `none`                 | the program makes its own data               | not decided (`unknown`)   |

The card also lists every file with its rows, columns and label counts (for example `{"0": 1027, "1": 973}`), from which the evaluation computes what a predictor that ignores its input would score. It records the requirement that was used, the column mapping, the row and size caps, the seed and the reasons for any fallback.

**Evidence.** Three runs on code that Agent 3 generated from real papers:

| Run | What the code reads | Dataset agent's result |
| --- | ------------------- | ---------------------- |
| `35f1d36f300a`, sentiment classifier, 2026-11-30 | `train.txt` and `valid.txt`, tab-separated without a header, columns `text` and `label` | `substitute_dataset`: GLUE SST-2 from the Hub, 2,000 and 872 rows, written tab-separated without a header. Started with its `--data_dir` argument, the program trained on these files (validation accuracy 0.62) |
| `eb7f5a624f05`, AdOGD logistic regression, 2026-12-01 ([record](docs/LOCAL_COMPOSE_VALIDATION.md)) | `train.csv` and `test.csv` with `x1`–`x4` and `label` | `synthetic`: 500 rows per file; test accuracy 0.766 against a majority share of 0.506 |
| `66f5b00b0ef0`, sentiment classifier, 2026-12-03 | nothing: the program builds its own review corpus | `none`: a card without files, and the runner was given no dataset |

In an earlier run on the first codebase the model chose a different substitute (Rotten Tomatoes), so the choice of a substitute dataset is not deterministic. The third run shows a limit of the whole flow rather than of this step: when Agent 3 writes a program that makes its own data, there is nothing to prepare, and the program scored 1.0 on its own corpus. The evaluation step marked that run `suspicious`.

Limits: only Hub datasets stored as plain data files with flat columns can be fetched, so image data is always generated; the requirement is inferred from the code and is only as good as the code is explicit about its files. Request format, card fields, settings and tests: [dataset_agent/README.md](dataset_agent/README.md).

### 6.2 Code runner

The code runner ([runner/](runner/)) executes one generated codebase once and records what happened. It does not judge the result. It has no model access and holds no credentials, because it is the only service that runs model-written code.

One execution:

1. **Resolve what to run.** The entry command comes from `entry_command` in Agent 3's `_generation_metadata.json`, the dependencies from `pyproject.toml`, the metrics from `metrics.json`. A request can override all three. Nothing runnable gives status `invalid_spec`.
2. **Copy.** The code is copied to a scratch folder on local disk and hashed (`code_sha256`); Agent 3's own bookkeeping files are left out. The dataset is copied to `data/` in that folder and `P2B_DATA_DIR` points at it. `generated/<run_id>/` is never changed.
3. **Install.** A fresh virtual environment per execution, then the project's dependency list. The image already contains numpy, pandas, scikit-learn, scipy, matplotlib, tqdm and CPU-only torch, and the environment can see them, so a project that needs only those installs in about a second.
4. **Run** the entry command with a timeout (default 600 s; 300 s for the install).
5. **Record.** `result.json`, the three log files, the metrics file and other small files the program created, and a copy of the dataset card go to `executions/<run_id>/<execution_id>/`. The scratch folder is deleted.

Isolation of the program:

| Measure            | Detail                                                                                                                                           |
| ------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------ |
| No credentials     | The container has no Google credentials file and no `.env`. On Cloud Run it has its own service account without Vertex AI or Secret Manager roles |
| Separate OS user   | The program and its dependency install run as an unprivileged `sandbox` user. The service itself can write to `/data`; the program cannot         |
| Clean environment  | The child process gets a fixed `PATH`, its own `HOME` and temp folder, and `P2B_DATA_DIR`; no variable of the service is passed on                 |
| Own process group  | At the timeout the whole group gets SIGTERM, then SIGKILL after 5 s; child processes left behind after a normal exit are killed too               |
| Limits             | Largest file the program may write (1 GB), no core dumps, optional caps on memory and process count                                               |
| Capped logs        | Each log file stops at 2 MB; the rest is dropped and marked                                                                                       |
| One at a time      | Executions are queued and run one after another                                                                                                   |

Not covered: the program has network access, because installing dependencies needs it, and it can read other runs under `/data`. The write protection of `/data` relies on file ownership, which holds on a Docker volume. Memory is not capped by default.

The result is one of `succeeded`, `failed` (non-zero exit), `timeout`, `install_failed`, `invalid_spec` or `error` (the runner itself failed). `result.json` (`execution_v1`) holds the status, the command that ran and where it came from, exit code and duration of the install and the run, the last 4,000 bytes of each log, the last Python traceback (`error_summary`), the parsed metrics file unchanged (`metrics_raw`), the files the program created and the limits that applied. A program can succeed without metrics: the status is `succeeded` and `metrics_error` says the file was not written. Whether that is acceptable is decided in 6.3.

A repaired codebase has a new `run_id`, and its dataset stays under the first run of the experiment. The backend sends that run's id as `dataset_run_id`; the runner accepts it when it is the run's `parent_run_id` or `experiment_id`.

**Evidence.**

- *Real request, 2026-12-03, local Compose stack built from this branch.* `POST /pipeline` with one paper returned 200 after 5 min 18 s. The runner executed the first codebase (`66f5b00b0ef0`: install 0.6 s, run 14.1 s, `succeeded`, 13 metrics read from `metrics.json`). The evaluation called it `suspicious`, Agent 3 repaired it, and the runner executed the repaired codebase under its new `run_id` (`5897cb6b746a`: install 0.6 s, run 14.1 s, `succeeded`).
- *Dataset of a repaired run, same stack.* A request for `5897cb6b746a` with the dataset of its own experiment was accepted and the card was copied into the execution folder; the same request with a dataset of another experiment was refused with 422.
- *Isolation, checked inside the container.* On 2026-12-03 the running container had no `/secrets` mount and no Google, GitHub or token variable. On 2026-11-30 a probe program run through the runner reported the `sandbox` user without supplementary groups, saw none of the service's variables, and could not write to `/data` or to the service's code. After a timeout no process of the program was left.

API, all result fields, settings and tests: [runner/README.md](runner/README.md).

### 6.3 Evaluation

The runner records what happened and does not judge it. The evaluation step reads that record and answers three questions: did the code work, can its numbers be compared with the paper, and should Agent 3 revise the code. It is a module of the agent backend, [backend/src/result_evaluator.py](backend/src/result_evaluator.py), called through `POST /evaluations` (section 8).

It reads files from the shared data folder and calls no other service:

| File                                                            | Written by                          | Used for                                                                       |
| --------------------------------------------------------------- | ----------------------------------- | ------------------------------------------------------------------------------ |
| `executions/<run_id>/<execution_id>/result.json`                | code runner                         | status, error, metrics, end of the program's output, hash of the code that ran |
| `executions/<run_id>/<execution_id>/dataset_card.json`          | dataset agent, copied by the runner | where the data came from, file and column names, label counts                  |
| `generated/<run_id>/_generation_metadata.json`                  | Agent 3                             | experiment purpose, paper ids                                                  |
| `skills/<paper_id>/references/results.json`, `experiments.json` | Agent 1                             | what the paper reports, with the source quote of every fact                    |

The dataset card is read from the execution folder, where the runner copies it. A revised codebase gets a new `run_id`, but its dataset stays under the first run of the experiment, so `datasets/<run_id>/` of a revision is empty. Executions written before the runner made this copy fall back to `datasets/<run_id>/<dataset_id>/`.

The verdict is reached in four steps. The first three are plain code.

1. **Did it run?** The runner's status decides:

   | Runner status    | Verdict        | Feedback for Agent 3                                                                  |
   | ---------------- | -------------- | ------------------------------------------------------------------------------------- |
   | `failed`         | `failed`       | fix the error in the traceback; the data files and columns that were actually present |
   | `timeout`        | `failed`       | make the default run finish quickly on a CPU                                          |
   | `install_failed` | `failed`       | fix the dependency list                                                               |
   | `invalid_spec`   | `failed`       | provide an entry command or a `main.py`                                               |
   | `error`          | `inconclusive` | none, because the runner broke and not the code                                       |
   | `succeeded`      | go to step 2   |                                                                                       |

2. **Are there metrics?** The program's `metrics.json` is flattened to name → number. If it holds no number, or a value is NaN, infinite or null, the verdict is `suspicious`. A codebase that Agent 3 declared as not producing metrics (`metrics_expected: false`) may finish without them and is `ok`.

3. **Can the numbers be compared with the paper?** This follows from the dataset card and is never left to the model: a sample of the paper's own dataset gives `same_dataset_subset`, another real dataset for the same task gives `substitute_dataset`, generated data gives `not_comparable`. From the card's label counts the code also computes what a predictor that ignores its input would score (the share of the largest class), as a floor for the metrics.

4. **Are the numbers plausible?** One Gemini call sees the purpose, the metrics, the floor from step 3, the dataset summary and the paper's results and experiments sections. It answers `ok` or `suspicious` with a reason, suggestions for Agent 3, and the ids of the paper facts that report the matching numbers.

Only a run that finished and reported numbers reaches the model. A failed run is evaluated without a model call, so it needs no Google credentials.

Checks on the model's answer:

- A verdict other than `ok` or `suspicious` counts as `suspicious`.
- The model cites paper facts by id. An id that is not in the Paper Skill is dropped. For the others the code adds the fact text, its section in the paper and the paper's own sentence, so a number in the report can be followed back to the paper.
- Suggestions are kept only for a `suspicious` verdict, at most five.

`needs_repair` is true for `failed` and `suspicious`. The report is stored as `evaluations/<run_id>/<execution_id>.json`. It is not written into `generated/<run_id>/`, because the runner copies that folder into the sandbox and hashes it, and an extra file would change the hash of the code.

**Evidence.** Two calls with Gemini 3.8 Flash on 2026-11-30. The input is a real runner result: a bag-of-words classifier run on a 500-row generated dataset from the dataset agent, accuracy 0.90 on a test split where always predicting the larger class scores 0.506. The Paper Skill in this check is a one-fact test fixture, not a real paper.

| Accuracy in the runner result | Verdict                            | Reason given by the model                                                                                                                              |
| ----------------------------- | ---------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------ |
| 0.90 (as measured)            | `ok`                               | "The model substantially outperforms the majority baseline (0.90 vs 0.506) on the synthetic test set without producing degenerate or trivial results." |
| 0.51 (edited by hand)         | `suspicious`, `needs_repair: true` | "The model achieved an accuracy of 0.51 on synthetic data, which is essentially equal to the chance baseline of 0.50 and majority baseline of 0.506."  |

For the second case the model suggested checking that the text features reach the model and that the training step updates the weights. The report of the first case, abridged:

```json
{
  "schema_version": "evaluation_v1",
  "run_id": "text_clf",
  "execution_id": "20261201T000341-faa639",
  "code_sha256": "7fef6edaae00...",
  "execution_status": "succeeded",
  "verdict": "ok",
  "needs_repair": false,
  "reason": "The model substantially outperforms the majority baseline (0.90 vs 0.506) ...",
  "suggestions": [],
  "metrics": { "accuracy": 0.9, "n_test": 500 },
  "comparability": "not_comparable",
  "baseline": {
    "file": "test.csv",
    "label": "label",
    "n_classes": 2,
    "majority_accuracy": 0.506,
    "chance_accuracy": 0.5
  },
  "paper_reported": [
    {
      "fact_id": "paper1:results:u7:0",
      "metric": "Accuracy",
      "value": "91.3%",
      "section": "5 Experiments > 5.2 Main results",
      "text": "Accuracy on IMDb is 91.3%.",
      "quote": "our model reaches 91.3% accuracy on IMDb"
    }
  ],
  "dataset": {
    "mode": "synthetic",
    "files": [
      { "path": "train.csv", "rows": 500, "columns": ["text", "label"] },
      "..."
    ]
  },
  "evaluated_by": "llm",
  "prompt_version": "result_eval_v1",
  "model": "gemini-3.8-flash"
}
```

All fields are described in [docs/agent4_evaluation.md](docs/agent4_evaluation.md).

## 7. Frontend

The Streamlit frontend accepts PDFs and an experiment purpose, then calls
`POST /pipeline`. Results have four tabs: Paper Skills, Relevance, Code & download,
and Run & evaluation. The latter separates program exit status from the
Evaluator verdict, shows the prepared dataset's files and columns, and preserves
both original and repaired attempts with their separate run IDs.

Each attempt includes metrics, evaluation suggestions, comparability, and
installation/stdout/stderr excerpts returned by the Runner (up to the last
4,000 bytes per stream). Full server logs are not fetched through the browser.
Dataset cards, evaluation reports, execution records and the validation bundle
can be downloaded as JSON. Missing evaluations and failed repairs are shown
explicitly, rather than counted as approval. The frontend uses `POST /pipeline/stream` to show real stage changes and
10-second connection heartbeats during the active request. The progress bar
counts four main stages (including skipped stages), not elapsed-time completion
or model quality. Code generation, review, dataset preparation, execution,
evaluation and repair have separate status messages. An older backend without
the streaming route falls back to `/pipeline` with an explicit notice that live
progress is unavailable. An interrupted stream is not automatically retried,
to avoid starting a duplicate experiment.

Agents 2 and 3 retry an unreadable model JSON response at most twice (three
attempts total), preserving the original request and strengthening the JSON
format instruction. The UI shows format retries and recovery. A UTF-8 BOM or
a Markdown fence enclosing the complete JSON object is removed before parsing;
empty, truncated, and non-object responses are rejected. Logs record response
length, finish/block reasons and token counts, without recording response text.
Transport and authentication errors are not retried as JSON format failures.

Frontend rendering regressions run in CI with Streamlit AppTest. To run locally:

```bash
cd frontend
uv sync --frozen
uv run python -m unittest discover -s tests -v
```

These tests cover rendering and interactions without a browser. Browser
end-to-end tests in [e2e/](e2e/) drive this frontend in headless Chromium
against a backend stub (section 9); a browser run against all five real
services is in the [Compose validation record](docs/LOCAL_COMPOSE_VALIDATION.md).

## 8. API

`POST /pipeline/stream` accepts the same multipart input as `/pipeline` and
returns newline-delimited JSON (`application/x-ndjson`). Events are `progress`
(`stage`, `state`, `message`), `heartbeat`, and one terminal `result` or `error`.
Input errors return HTTP 400/422 before streaming; errors after the stream starts
are represented by terminal error events. The existing `/pipeline` JSON API
remains compatible. A disconnected stream stops future stages when its next
progress callback is reached; an in-flight external call may still finish.

The backend is a FastAPI service. Interactive documentation is generated from the code at `/docs` (Swagger UI) and `/openapi.json`, locally at http://localhost:8000/docs and on Cloud Run at https://backend-62fjn5gcrq-uc.a.run.app/docs. The paper processor, the code runner and the dataset agent are FastAPI services too, with the same pages on their own ports.

![Swagger UI of the agent backend](docs/images/api-docs.png)

### Endpoints

| Method | Path                           | Service               | Purpose                                                                                                                            |
| ------ | ------------------------------ | --------------------- | ---------------------------------------------------------------------------------------------------------------------------------- |
| `GET`  | `/health`                      | backend `:8000`       | Liveness check → `{"status":"ok"}`                                                                                                 |
| `GET`  | `/skills`                      | backend               | Manifests of all Paper Skills on disk                                                                                              |
| `POST` | `/pipeline`                    | backend               | Run Agents 1 → 2 → 3 on uploaded PDFs and validate generated bundles when Agent 4 is configured                                    |
| `POST` | `/pipeline/stream`             | backend               | Frontend pipeline with multipart `purpose` and PDF `files`; NDJSON progress, heartbeats and a terminal result or error (`application/x-ndjson`) |
| `GET`  | `/generated/{run_id}/download` | backend               | ZIP of a generated codebase                                                                                                        |
| `POST` | `/evaluations`                 | backend               | Agent 4: evaluate one finished execution (new in Milestone 4)                                                                      |
| `GET`  | `/health`                      | processor `:8001`     | Liveness + current `pipeline_version`                                                                                              |
| `POST` | `/process`                     | processor             | Run Agent 1 on one PDF (called by the backend)                                                                                     |
| `POST` | `/datasets`                    | dataset agent `:8003` | Agent 4: prepare a dataset for a run, see [dataset_agent/README.md](dataset_agent/README.md)                                       |
| `POST` | `/executions`                  | `runner` `:8002`      | Agent 4: start an execution; status, result and logs are read with `GET /executions/...`, see [runner/README.md](runner/README.md) |

### `POST /pipeline`

Request: `multipart/form-data` with `purpose` (text) and one or more `files` (PDF with selectable text).

```bash
curl -sS -X POST http://localhost:8000/pipeline \
  -F "purpose=I want to develop a reinforcement learning method for sequential decision-making problems with combinatorial action spaces and hard feasibility constraints." \
  -F "files=@paper.pdf;type=application/pdf"
```

The examples use the local Compose stack. Against the Cloud Run deployment, use the backend URL instead (no token needed):

```bash
BACKEND=https://backend-62fjn5gcrq-uc.a.run.app
curl -sS --max-time 900 -X POST $BACKEND/pipeline \
  -F "purpose=..." \
  -F "files=@paper.pdf;type=application/pdf"
```

The same pipeline can be run from the deployed web UI at https://frontend-62fjn5gcrq-uc.a.run.app, which calls this backend; a run there on 2026-11-10 (run ID `722925327a44`) returned a generated, reviewed codebase that downloaded as a ZIP.

Response (`200`), abridged from [docs/sample_pipeline_response.json](docs/sample_pipeline_response.json), a real run on [arXiv:2601.22211](https://arxiv.org/abs/2601.22211):

```json
{
  "experiment_purpose": "I want to develop a reinforcement learning method ...",
  "papers": [
    {
      "paper_id": "88ea9452a3e0",
      "title": "Latent Spherical Flow Policy for Reinforcement Learning with Combinatorial Actions",
      "available_resources": [
        "abstract",
        "introduction",
        "problem",
        "method",
        "architecture",
        "implementation",
        "related_work",
        "experiments",
        "conclusion",
        "limitations",
        "training",
        "data",
        "results"
      ],
      "pipeline_version": "ab12d6d79303",
      "schema_version": "paper-skill-v2",
      "agent1_stats": {
        "pages": 28,
        "units": 23,
        "summarized": 19,
        "missing": 0,
        "seconds": 17.9
      }
    }
  ],
  "purpose_matches": [
    {
      "paper_id": "88ea9452a3e0",
      "selected_resources": ["problem", "method", "experiments"],
      "decision": "relevant",
      "reason": "The paper directly addresses reinforcement learning for sequential decision-making under combinatorial action spaces with hard feasibility constraints. ...",
      "useful_aspects": ["..."],
      "mismatches_or_gaps": ["..."]
    }
  ],
  "selected_paper_ids": ["88ea9452a3e0"],
  "code_result": {
    "mode": "generated_codebase",
    "repository_search": {
      "suitable": false,
      "repositories": [],
      "reason": "..."
    },
    "generated": {
      "run_id": "2aa20574c5b8",
      "provider": "vertex",
      "model": "gemini-3.8-flash",
      "files": [
        "pyproject.toml",
        "README.md",
        "lsflow/agent.py",
        "lsflow/train.py",
        "..."
      ],
      "review": {
        "status": "reviewed",
        "changes": ["..."],
        "unresolved": [],
        "python_syntax_errors": []
      },
      "prompt_versions": {
        "writer": "code_writer_v1",
        "review_select": "code_review_select_v1",
        "reviewer": "code_reviewer_v1"
      }
    }
  }
}
```

`decision` is one of `relevant`, `partially_relevant`, `not_relevant`; the first two go on to Agent 3, and `code_result` is `null` when no paper does. `code_result.mode` is `existing_repository` (with `repository_search.repositories`) or `generated_codebase`. When Agent 4 is configured, `code_result.validation` contains the dataset card, up to two execution attempts, and a final status. `code_result.generated` identifies the latest bundle with a returned execution result. The sample above predates the Agent 4 handoff.

Download the generated code:

```bash
curl -sS --fail http://localhost:8000/generated/2aa20574c5b8/download -o generated.zip
# on Cloud Run: curl -sS --fail $BACKEND/generated/<run_id>/download -o generated.zip
```

Every ZIP includes the code bundle, `_review.json` and `_generation_metadata.json`. The initial bundle also includes `_writer_draft.json`.

Error codes:

| Code  | When                                                                                                                                                                  |
| ----- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `400` | Empty `purpose`                                                                                                                                                       |
| `422` | Missing `files` field (FastAPI validation)                                                                                                                            |
| `404` | Unknown `run_id`; ids are restricted to `[A-Za-z0-9_-]` so `..` cannot reach other folders                                                                            |
| `500` | Agent 2 or 3 failed (for example missing Google credentials); detail says which stage                                                                                 |
| `502` | Paper Processor rejected a PDF (not a PDF, empty, or scanned with < 200 characters of text), failed in Agent 1, or timed out; detail includes the processor's message |

Timing of the sample run: Agent 1 18 s, Agent 2 11 s, GitHub search and ranking 10 s, writer 83 s, reviewer 205 s (each including its resource-selection call) — 5 min 27 s in total ([log](docs/sample_run_ms3.log)).

### `POST /evaluations`

Request: JSON with `run_id` and optionally `execution_id`. Without `execution_id` the newest execution of the run is evaluated.

```bash
curl -sS -X POST http://localhost:8000/evaluations \
  -H "Content-Type: application/json" \
  -d '{"run_id": "2aa20574c5b8"}'
```

Response (`200`): the evaluation report shown in section 6.3. The fields a caller needs are `verdict` (`ok`, `suspicious`, `failed`, `inconclusive`), `needs_repair`, `reason` and `suggestions`. The report is also stored under `evaluations/`; calling the endpoint again evaluates again and replaces it.

| Code  | When                                                                               |
| ----- | ---------------------------------------------------------------------------------- |
| `404` | Unknown run or execution                                                           |
| `409` | The execution has not finished yet                                                 |
| `422` | `run_id` or `execution_id` with characters other than letters, digits, `_` and `-` |
| `500` | The model call failed                                                              |

## 9. Tests

**Tools.** pytest for service/library suites; Python `unittest` and Streamlit AppTest for frontend regressions; FastAPI's `TestClient` (on `httpx`) for HTTP-level tests; pytest's `monkeypatch` and `tmp_path` to replace the model, GitHub and the data folder; `pytest-cov` for coverage.

**Strategy.** No test calls a model. LLM responses are replaced by a fake that returns queued answers and records the prompts it was sent, so the suites are free, offline and give the same result every time. What we test is our own code around the model: what goes into a prompt, and what happens when the answer is wrong, incomplete or unsafe. Each test gets its own temporary `DATA_ROOT`.

| Level       | What it covers                                                                                                                                                                                             | Where                                                                                                                                      |
| ----------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------ |
| Unit        | One function or one guard: resource names the model made up are dropped, an invalid decision falls back, unsafe file paths are rejected, metrics are flattened, the baseline is computed from label counts | `backend/tests/test_purpose_agent.py`, `test_code_agent.py`, `test_llm.py`, `test_result_evaluator.py`; `agent1/tests/`; `finetune/tests/` |
| Integration | A request through the HTTP API, with the code behind it running against files on disk: status codes, the ZIP download, the evaluation endpoint, an execution started and followed through the runner API       | `backend/tests/test_api.py`, `test_result_evaluator.py`; `paper_processor/tests/`; `runner/tests/`; `dataset_agent/tests/`                 |
| Browser E2E | A headless Chromium uses the real Streamlit frontend like a user (upload, progress, result tabs, ZIP download, error, fallback, reset) against a backend stub with fixed answers |

The evaluation tests use real output of the two other Agent 4 services as input. The six `result.json` files and the dataset card in [backend/tests/fixtures/agent4/](backend/tests/fixtures/agent4/) were written by the code runner and the dataset agent on their own fixture programs (a successful run with metrics, a successful run without metrics, a crash, a timeout, a failed install, a codebase without an entry point). The README in that folder lists the commands. If one of those services changes the shape of its output, these tests are where it shows.

Run the suites from the repository root; each component has its own environment:

```bash
(cd backend         && uv sync --frozen --group dev && uv run pytest -q)
(cd paper_processor && uv sync && uv run pytest -q)
(cd agent1          && uv sync && uv run pytest -q)
(cd finetune        && uv sync && uv run pytest -q)
(cd runner          && uv sync && uv run pytest -q)
(cd dataset_agent   && uv sync && uv run pytest -q)
(cd frontend        && uv sync --frozen && uv run python -m unittest discover -s tests -v)
(cd e2e             && uv sync --frozen && uv run playwright install chromium && uv run pytest -v)
```

Coverage of the backend, with the lines that no test reaches:

```bash
cd backend && uv run --with pytest-cov pytest -q --cov=src --cov-report=term-missing
```

The current commit's CI summaries report coverage; `coverage.xml` and JUnit artifacts provide the detailed results. Backend, processor, Runner and Dataset Agent each enforce at least 50% coverage. Provider calls are faked, so coverage does not establish live provider correctness. See [the testing guide](docs/TESTING.md) for the suite map, matching CI commands and remaining gaps.

| Suite                                                                              | Covers                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| ---------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [backend/tests/test_api.py](backend/tests/test_api.py)                             | Status codes 200/400/422/500/502/404 of `/pipeline`, skipping Agent 3 for irrelevant papers, ZIP download, path traversal rejected                                                                                                                                                                                                                                                                                                                                                                                                        |
| [backend/tests/test_api_errors.py](backend/tests/test_api_errors.py) | Agent 3 failure → 500, several papers sent to the processor in order, a recommended repository never reaching Agent 4, internal errors hidden in the stream, heartbeats, ZIP file name, and the routes and form fields in `/openapi.json` that the frontend relies on |
| [backend/tests/test_github_tool.py](backend/tests/test_github_tool.py) | GitHub search request, token header, field mapping, HTTP errors, Agent 3 continuing when search fails |
| [backend/tests/test_purpose_agent.py](backend/tests/test_purpose_agent.py)         | Agent 2 guards: unknown resource names dropped, fallback selection, invalid decision → `partially_relevant`, only declared resources readable, configurable range, prompt files load                                                                                                                                                                                                                                                                                                                                                      |
| [backend/tests/test_code_agent.py](backend/tests/test_code_agent.py)               | Writer → reviewer flow, independent reviewer selection, final files persisted, unresolved issues and syntax errors reported, unsafe paths rejected; `run()` returns an existing repository when ranking is confident and generates otherwise                                                                                                                                                                                                                                                                                              |
| [backend/tests/test_agent4_validation.py](backend/tests/test_agent4_validation.py) | Agent 3/4 handoff with fake services, feedback from the actual data schema, one repair, dataset reuse, and versioned ZIPs                                                                                                                                                                                                                                                                                                                                                                                                                 |
| [backend/tests/test_llm.py](backend/tests/test_llm.py)                             | Provider switch and configuration errors                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| [backend/tests/test_llm_openai.py](backend/tests/test_llm_openai.py) | OpenAI provider: client setup, JSON request format, three attempts on unreadable answers |
| [backend/tests/test_result_evaluator.py](backend/tests/test_result_evaluator.py)   | Agent 4 evaluation. Rules: each unsuccessful runner status gives `failed` with the right stage and no model call; a runner error is `inconclusive`; missing or NaN metrics are `suspicious`; comparability per dataset mode; baseline from the test split. Model answer: invented fact ids and duplicates dropped, quotes attached by code, unreadable verdict not treated as a pass, suggestions cleaned and capped. Selection of the newest execution; unknown, unfinished and unsafe ids. `POST /evaluations`: 200, 404, 409, 422, 500 |
| [runner/tests/](runner/tests/) | Code runner. Small fixture programs run as real child processes: success with metrics, crash with traceback, hang killed at the timeout together with its child processes, output above the log cap, no entry point, entry command from the metadata. Secrets of the service absent from the program's environment, paths that leave the run folder rejected, dependency list read from `pyproject.toml`, `requirements.txt` or Poetry sections. `POST /executions`: 202 then polling of status and logs by offset, `wait`, 404, 422, a revised run using the dataset of its experiment |
| [dataset_agent/tests/](dataset_agent/tests/) | Dataset agent, with a fake model and a fake Hub. Requirement from the request, the metadata or the code; unsafe paths and unknown formats rejected. Plan checks: unknown repository, missing split, missing column, invalid answer and unreachable model all fall back to generated data. Hub sample with column mapping and row cap; generated data matches the schema and repeats with the same seed; delimiter and header of text files; card contents. `POST /datasets`: 200, reuse of an existing dataset, 404, 422, 502 |
| [paper_processor/tests/](paper_processor/tests/)                                   | `/process` with a fake Agent 1: caching by `pipeline_version`, corrupt cache rebuilt, file layout, 400/502 handling (unparsable PDF, Agent 1 without resources), `/health`                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| [agent1/tests/](agent1/tests/)                                                     | Outline/unit cutting, merge, metadata, end-to-end run with a fake model                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| [finetune/tests/](finetune/tests/)                                                 | Pipeline steps, evaluation harness, judge, test-set loader                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| [e2e/](e2e/) | Browser end-to-end flows with Playwright: Generate disabled until both inputs exist; a two-PDF run reaching every result tab and a valid ZIP download; backend error shown; fallback to `POST /pipeline`; New experiment reset. The backend stub records what the browser sent |

## 10. Continuous integration

[GitHub Actions CI](.github/workflows/ci.yml) runs on pushes to `milestone4` and
`main`, on pull requests and on manual dispatch. Lint (ruff, rules in
[ruff.toml](ruff.toml)) precedes six pytest suites,
a separate frontend AppTest job and the browser end-to-end job. The six suites publish coverage and JUnit
artifacts; API/backend services have a 50% coverage gate. Five service images
are then built and started individually to check their health endpoints.
The final **CI result** succeeds only when lint, all component tests, frontend
regressions, browser tests and image checks succeed. CI does not deploy the application.

A browser end-to-end job starts the real Streamlit frontend against a backend
stub and drives it with Playwright in headless Chromium; its screenshots and
server logs are attached to each run as the `e2e-artifacts` artifact.

The workflow uses fake model/provider responses and needs no cloud credentials.
The browser tests replace the backend with a stub, so a browser run across all
five real services is done by hand and documented in the
[Compose validation record](docs/LOCAL_COMPOSE_VALIDATION.md).
[Test instructions and CI evidence locations](docs/TESTING.md) explain how to
reproduce checks and inspect the results for the exact submitted commit.

## 11. Monitoring

The processor and the backend write their logs to stdout/stderr in one format, `%(asctime)s %(levelname)s [service] %(message)s`; Cloud Run forwards both streams to **Cloud Logging**. What is logged:

| Line                                                                                                 | Where                         | Example from [docs/sample_run_ms3.log](docs/sample_run_ms3.log)                                                                       |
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

**Evidence — Cloud Logging:** the query above in Logs Explorer on the deployed backend, last 24 hours: 21 `llm_call` lines, one per model call. The expanded line is from the 2026-11-10 run through the deployed frontend (run ID `722925327a44`, section 8): Gemini 3.8 Flash on Vertex AI, 5.3 s, 611 input and 68 output tokens. The `[agent-backend]` tag is the logger name, which is the same locally and on Cloud Run.

![Cloud Logging: llm_call lines from the deployed backend](docs/images/cloud-logging.png)

Training and evaluation runs are tracked separately in W&B (sections 12 and 13).

## 12. Training: fine-tuning the Agent 1 summarizer

Agent 1 step 2 summarizes one paper unit (a section or subsection) into `summary`, `facts` with source quotes and `secondary_tags`. We fine-tune **Gemini 3.5 Flash-Lite** on Vertex AI (PEFT/LoRA, adapter size 4, 2 epochs, location `us`) to do this the way the teacher model, Gemini 3.8 Flash with thinking, does. Training examples are teacher labels in the `unit_v1` format: 211 train and 56 validation units from 24 papers (one train unit whose teacher label failed is left out); the 6 test papers never enter tuning.

Full details, settings and rationale: [finetune/README.md](finetune/README.md).

The training data comes before tuning: [finetune_data/](finetune_data/) selects and verifies the 30 papers and splits them by paper (seed 215, 18 / 6 / 6); Agent 1 step 1 cuts them into 329 units; [finetune/src/label_units.py](finetune/src/label_units.py) labels each unit with the teacher (328 of 329 succeeded; one CQL unit failed because of control characters in its math text); and `build_jsonl.py` turns the train and validation labels into Vertex AI tuning files. All of these outputs are published under `gs://paper2baseline-data-2026/datasets/finetune-v1/` and tracked with DVC, so `dvc pull` at the repository root fetches them without calling any model (section 16).

Reproduce a run from `finetune/`:

```bash
gcloud auth application-default login && uv run wandb login
uv run python src/build_jsonl.py --labels gs://paper2baseline-data-2026/datasets/finetune-v1/labels/unit_v1/ --upload
uv run python src/tune.py submit            # writes runs/<display_name>.json with every setting
uv run python src/tune.py wait <job_name>   # polls, then logs loss curves and token counts to W&B
```

Each submission is recorded in [finetune/runs/](finetune/runs/) (job name, data URIs, hyperparameters), so any run can be repeated. The logged run `summarizer-v1-20261109-0442` produced the tuned endpoint used by the processor.

**Evidence — W&B training run** `summarizer-v1-20261109-0442` (tuning job `6959540267426775040`, W&B run `tune-6959540267426775040`): validation loss falls from 0.457 to 0.379 over the two epochs and next-token accuracy on the validation set rises from 0.892 to 0.898.

![W&B training curves](docs/images/wandb-tuning-train.png)

![W&B validation curves](docs/images/wandb-tuning-eval.png)

![W&B run config](docs/images/wandb-tuning-config.png)

## 13. Evaluation: base vs tuned

[finetune/src/evaluate.py](finetune/src/evaluate.py) runs the base and the tuned summarizer on held-out units, checks every fact quote against the source text, computes tag F1, and asks a judge model (Gemini 3.8 Flash) to score faithfulness and detail coverage. Results are logged to W&B with the full inputs, raw responses and judge explanations. Method, metrics and caveats: [docs/hezi_evaluation.md](docs/hezi_evaluation.md).

The gold set ([finetune/src/gold_set.py](finetune/src/gold_set.py)) is 12 units from the 6 test papers, two per paper, whose teacher labels were checked by hand against the paper: 118 of 120 facts are supported by their quote (2 had the wrong fact type) and 10 of 12 summaries were accepted. The checked labels are stored under `datasets/finetune-v1/eval/unit_v1/`.

On the 12-unit human-checked gold set ([saved summary](docs/hezi_evaluation_results.json)):

| Metric                           |  Base | Tuned |
| -------------------------------- | ----: | ----: |
| Judge gold-fact coverage         | 55.0% | 66.7% |
| Judge key-detail coverage (1–5)  |  3.83 |  4.00 |
| Judge summary faithfulness (1–5) |  4.83 |  4.75 |
| Raw fact quote validity          | 94.7% | 86.2% |

The tuned model covers more of the gold facts at slightly lower quote validity; the [61-unit test run](docs/hezi_test_evaluation_results.json) gives a similar picture (higher detail coverage and teacher agreement, lower precision of retained facts). These are trade-offs on a small sample, not a demonstrated general win.

## 14. ML pipeline on Vertex AI

[pipeline/](pipeline/) defines a Vertex AI Pipeline (Kubeflow Pipelines v2) with the data steps and the tuning job:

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

Details, image build and options: [pipeline/README.md](pipeline/README.md).

**Evidence — pipeline run** `paper2baseline-summarizer-20261109223531` in the Vertex AI console: all five steps completed. The data steps rebuilt the tuning files from the published labels, and they matched the files used for the tuned model in section 12 (211 train, 56 validation). The tune step then started tuning job `6690027977226321920` with the same settings (2 epochs, adapter size 4). Its W&B run `tune-6690027977226321920` logged the same training and validation loss at every step as `tune-6959540267426775040` (validation loss 0.457 → 0.379), so the pipeline reproduces that training run. The application keeps using the endpoint from section 12.

![Vertex AI pipeline run](docs/images/vertex-pipeline.png)

## 15. Deployment on Cloud Run

All five application services have been deployed and exercised on Cloud Run.
Full cloud deployment exceeds the MS4 local deployment-ready requirement;
the local Compose startup and browser acceptance evidence are documented in
[the local validation report](docs/LOCAL_COMPOSE_VALIDATION.md).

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

[deploy-ms4.sh](deploy-ms4.sh) records the deployment commands and backs up the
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

![Milestone 4 services](docs/images/cloud-run-ms4-services.jpg)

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
| Environment     | `GOOGLE_CLOUD_PROJECT`, `DATA_ROOT=/data/runtime`, `AGENT1_UNIT_MODEL` (tuned endpoint from section 12) | `GOOGLE_CLOUD_PROJECT`, `DATA_ROOT=/data/runtime`, `PAPER_PROCESSOR_URL`, `GITHUB_TOKEN` (from Secret Manager) | `BACKEND_URL` |

Why these settings:

- **Service account.** All three run as `paper2baseline-runtime@paper2baseline.iam.gserviceaccount.com`, which has Vertex AI User and object access on the data bucket, so no credentials file is baked into an image.
- **Timeout 900 s.** One end-to-end request took 5 min 27 s locally (section 8), above Cloud Run's 300 s default. The frontend waits up to 600 s for the backend.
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
  --set-env-vars=GOOGLE_CLOUD_PROJECT=paper2baseline,DATA_ROOT=/data/runtime,AGENT1_UNIT_MODEL=projects/959795059814/locations/us/endpoints/9195822673509220352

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

![Cloud Run backend and paper processor answering /health](docs/images/cloud-run-curl.png)

## 16. Data and prompt versioning

- **Dataset and training data (DVC).** [dvc.yaml](dvc.yaml) defines four stages: `papers` (select and download), `outline` (Agent 1 step 1 units), `label` (teacher labels) and `build_jsonl` (tuning files). Each stage lists the code and prompt files it depends on, and [dvc.lock](dvc.lock) pins the hash of every output. The outputs were produced by the scripts above and recorded with `dvc commit`; the remote is `gs://paper2baseline-data-2026/dvc-store`.

  ```bash
  dvc pull      # fetch the exact dataset, units, labels and tuning files (needs gcloud ADC)
  dvc status    # after editing a prompt or script: lists the stages whose outputs are now stale
  ```

  `dvc repro` would rerun the stale stages, including teacher labelling, which calls Gemini 3.8 Flash on every unit (cost, and the new labels will not be identical), so a prompt change should become a new version (`unit_v2`, `finetune-v2`) rather than overwrite `finetune-v1`.

- **Prompts** are versioned files in git: Agent 1 in [agent1/src/agent1/prompts/](agent1/src/agent1/prompts/) (`outline_v1`, `unit_v1`, `meta_v1`), Agent 2 in [backend/src/prompts/](backend/src/prompts/) (`purpose_select_v1`, `purpose_judge_v1`, `purpose_judge_v2`), Agent 3 in [backend/src/prompts/code/](backend/src/prompts/code/), the Agent 4 evaluation in [backend/src/prompts/evaluation/](backend/src/prompts/evaluation/) (`result_eval_v1`). Editing a prompt means adding a new version; the active version is logged with every run.
- **Paper Skills** carry `schema_version` (`paper-skill-v2`), `outline_version`, `unit_version`, `meta_version`, the models used and a combined `pipeline_version`; the processor reuses a cached skill only when its `pipeline_version` matches the running code.
- **Generated code** records provider, model, prompt versions, selected resources and the review in `_generation_metadata.json`.
- **Agent 4 records** carry a schema version: `dataset_card_v1`, `execution_v1`, `evaluation_v1`. The runner stores a SHA-256 of the files it ran (`code_sha256`) and the evaluation report repeats it together with the prompt version and the model. Each revised bundle has a separate `run_id` and records its parent in the generation metadata. A verdict can therefore be matched to one version of the code.
- **Training runs** are recorded in [finetune/runs/](finetune/runs/) and in W&B; evaluation runs upload their inputs, outputs and code snapshot as a W&B artifact.

## 17. Limitations and next steps

- **Automated browser tests use a backend stub.** CI drives the real frontend in Chromium (section 10), but not the backend, processor, dataset agent and runner behind it. A browser run across all five services with real models is manual: the [local Compose run and screenshots](docs/LOCAL_COMPOSE_VALIDATION.md). The stream's stop-on-disconnect path is not covered by a test.
- **Generated code can avoid the prepared data.** Agent 3 is told to read data from `P2B_DATA_DIR`, but for some purposes it writes a program that makes its own data. The dataset agent then prepares nothing and the result says little; in the 2026-12-03 run (section 6.2) the evaluation marked this `suspicious` and the repair did not change it. Stating the expected files and columns in the purpose, as in the [local validation run](docs/LOCAL_COMPOSE_VALIDATION.md), avoids it.
- **The sandbox is a separate OS user, not a separate machine.** The generated program has network access and can read other runs in the shared data folder; memory is capped only if the container is (sections 6.2 and [runner/README.md](runner/README.md)).
- **Dataset choice.** Only Hub datasets with flat columns are fetched, image data is always generated, and the choice of a substitute dataset varies between runs (section 6.1).
- **Evaluator fallback.** If the Evaluator fails, `/pipeline` reports the evaluation error and uses the Runner checks to decide whether to repair.
- **Real-paper checks are small-scale.** Cloud and local runs now include Agent 3 code generated from real papers, alongside the fixture-based automated tests. The [local AdOGD browser run](docs/LOCAL_COMPOSE_VALIDATION.md) completed with execution `succeeded` and evaluation `ok`. These examples use synthetic data and do not establish benchmark reproduction or evaluator accuracy across papers.
- **`ok` means the code appears to work.** The run is short and on a small dataset. On generated data the only reference is the floor of a predictor that ignores its input; the paper's numbers are shown for context and not compared.
- **The plausibility check is a model judgment** and has not been measured against labelled cases.
- **Repository reuse is judged by the model.** When the ranking call marks a GitHub candidate as suitable with confidence ≥ 0.65, Agent 3 returns it instead of generating code; on the deployed system it found the official DDIM repository (`ermongroup/ddim`, confidence 0.98), but it has not yet been evaluated on the 30 dataset papers.
- **Agent 2 is not yet evaluated.** The "2–4 resources" range and the `v1`/`v2` judge prompts are configurable so that a hand-labelled set of paper–purpose pairs can be used to compare accuracy, tokens and latency.
- **Bounded revisions.** The initial Writer can revise twice in response to the Reviewer. Agent 4 execution feedback can trigger one additional repair and one re-execution.
- **Latency and recovery.** The local browser example took 6 min 13 s including generation, review and model-format recovery. Streaming provides stage events and heartbeats during the active request, but there is no durable job queue or resume API. Disconnecting can stop later stages; an in-flight external call may finish.
- **Tuning gains are small and mixed** on a 12-unit gold set; more labelled data and a human-checked test set would make the comparison meaningful.
