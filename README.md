# Paper2Baseline — Milestone 5

> **Milestone 5 status: work in progress.** Done: the React frontend
> ([section 7](#7-frontend)), GKE deployment, replica scaling evidence and GitHub
> deployment identity setup ([cloud evidence](docs/milestone5/README.md)). Remaining:
> deployment on merge to `main`, the 70% coverage gate (the gate is still 50%), and the evaluation step, threshold and
> automatic trigger of the ML pipeline. See the [requirement checklist](#11-milestone-5-deliverables).

Paper2Baseline turns research PDFs and an experiment goal into a repository
recommendation or a generated, reviewed codebase. Agent 4 prepares data, executes
generated code and evaluates its actual metrics, with at most one automatic repair.
The goal is a runnable experimental baseline; execution success does not establish
reproduction of a paper's published results.

[Design document](docs/ARCHITECTURE.md) · [Local validation](docs/LOCAL_COMPOSE_VALIDATION.md) ·
[Test guide](docs/TESTING.md) · [GitHub Actions](https://github.com/YilinJiang7/ac215_Paper2Baseline/actions)

[Live GKE application](http://34.133.236.188) · [Showcase QR](docs/milestone5/showcase-qr.png) ·
[Kubernetes operator guide](infra/README.md)

## 1. What changed

**Milestone 5 so far.** The Streamlit frontend is replaced by a React frontend served by
nginx ([frontend/](frontend/README.md)). It is one screen that moves from the inputs to a
live track of the pipeline steps to the outcome, with one primary output, the code
download. Details of each step open on demand, and the last five finished baselines can
be reopened from Recent. The backend services and their APIs are unchanged. CI runs the
frontend's unit tests and build, and the browser tests drive the new interface.

**Milestone 4** added dataset preparation, code execution and evaluation with
feedback-driven repair; live progress and reset/error states in the frontend; and CI
with unit, integration, frontend, browser and container smoke checks.

## 2. System overview

| Service | Container port | Responsibility / source |
|---|---:|---|
| `frontend` | 8501 | React site served by nginx: inputs, live step progress, result, step details and code download; forwards `/api/*` to the backend; [frontend/](frontend/) |
| `agent-backend` | 8000 | Orchestration, Agent 2 matching, Agent 3 generation, Agent 4 evaluation; [backend/](backend/) |
| `paper-processor` | 8001 | Agent 1 extracts reusable Paper Skills; [paper_processor/](paper_processor/) and [agent1/](agent1/) |
| `dataset-agent` | 8003 | Prepare data and provenance; [dataset_agent/](dataset_agent/) |
| `runner` | 8002 | Install and execute generated code; record logs and metrics; [runner/](runner/) |

In local Compose, services share a named volume at `/data`; Dataset Agent and Runner
have no published host ports. On GKE, the four data services share a 20 GiB
ReadWriteOnce PVC on one labelled node. The frontend is the only public Service;
nginx forwards `/api/*` to the internal backend, which calls the other services
using Kubernetes Service DNS. The paper-processor image includes and runs Agent 1;
Agent 1 is not a separate sixth container.

[finetune_data/](finetune_data/), [finetune/](finetune/) and
[pipeline/](pipeline/) contain offline data, training/evaluation and ML pipeline work.

## 3. Application design

[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) contains all seven design deliverables:
MS1/MS2 wireframes/screenshots and user flows, solution architecture, technical
architecture, data-flow diagram, sequence diagram, API contracts and code organization.

## 4. Setup and local run

**Prerequisites:** Docker Desktop with Compose v2, the [gcloud CLI](https://cloud.google.com/sdk/docs/install),
and a Google account authorized for project `paper2baseline` and its Vertex AI
models/tuned endpoint. The default model configuration uses Vertex AI, without an API key.

**First-time setup on a new machine** (skip this if the repository, ADC and `.env` are already configured):

```bash
git clone --branch milestone5 https://github.com/YilinJiang7/ac215_Paper2Baseline.git
cd ac215_Paper2Baseline
gcloud config set project paper2baseline
gcloud auth application-default login
gcloud auth application-default set-quota-project paper2baseline
test -f .env || cp .env.example .env  # preserve an existing local configuration
```

Allow the requested Google Cloud scope during ADC authorization. Cloud Console
login alone does not create local ADC. Compose mounts ADC read-only in processor,
backend and Dataset Agent; Runner receives neither the credential file nor `.env`.
Credentials stay outside git. The optional `GITHUB_TOKEN` in `.env` raises search
rate limits; other model and prompt settings are listed in [.env.example](.env.example).

**Daily startup**, from your existing repository directory; no cloning, ADC login
or `.env` copying is needed again while those settings and credentials remain valid:

```bash
docker compose up --build -d --wait
docker compose ps
```

| Host endpoint | Default URL | Port setting in `.env` |
|---|---|---|
| Frontend | http://127.0.0.1:8501/ | `P2B_FRONTEND_PORT=8501` |
| Backend / Swagger | http://127.0.0.1:8000/docs | `P2B_BACKEND_PORT=8000` |
| Paper Processor / Swagger | http://127.0.0.1:8001/docs | `P2B_PROCESSOR_PORT=8001` |

Host ports bind to localhost. If one is occupied, change these settings before
startup; the [documented acceptance run](docs/LOCAL_COMPOSE_VALIDATION.md) used
8502 / 8800 / 8801. Internal service URLs stay unchanged. Health checks and
dependency ordering wait for readiness.

```bash
# Use your configured host ports if different from the defaults.
curl --fail http://127.0.0.1:8501/healthz
curl --fail http://127.0.0.1:8000/health
curl --fail http://127.0.0.1:8001/health
docker compose logs --tail=100
```

**Stop when finished:** `docker compose down` preserves the shared volume and
saved artifacts. Do not use `--volumes` unless you intend to delete that data.

If `.env` or ADC is missing, complete the one-time setup. For permission errors,
check the account's project/Vertex access and ADC quota project. For port conflicts,
change the three host ports and open the matching Compose frontend. Removing the named volume deletes local artifacts.

## 5. Agent 3: executable output and revision

Generated bundles declare `main.py`, dependencies, an `entry_command` argument
array and whether metrics are required. Prepared-data programs use `P2B_DATA_DIR`
and write computed metrics to `metrics.json`. Writer/Reviewer allows two review
revisions. A repairable execution failure, invalid required metrics, or a successful
run judged `suspicious` can trigger one further repair using the dataset schema,
execution record and evaluation suggestions. Revised code receives a new `run_id`
and reuses the dataset. See [contracts and examples](docs/AGENT_WORKFLOWS.md) and
[Writer/Reviewer design](docs/writer_reviewer.md).

## 6. Agent 4: dataset, execution, evaluation

1. **Dataset Agent:** infer the code's input requirements; prepare a Hugging Face
   dataset sample or synthetic data; write filenames, columns and provenance to a dataset card.
2. **Runner:** create an execution environment, install dependencies, run with
   timeouts, and record status, log excerpts and actual metrics.
3. **Evaluator inside the backend:** assess execution, metrics, baseline and
   comparability, then return `needs_repair` and suggestions.

A successful exit and evaluation `ok` are separate signals. Synthetic data is
`not_comparable` to the paper's original benchmark results. See the
[Dataset Agent](dataset_agent/README.md), [Runner](runner/README.md),
[Evaluator](docs/agent4_evaluation.md) and [detailed workflows](docs/AGENT_WORKFLOWS.md).

## 7. Frontend

The frontend is a React site served by nginx. Source and its own guide:
[frontend/](frontend/) and [frontend/README.md](frontend/README.md). To use it, start
Compose and open the frontend URL from [section 4](#4-setup-and-local-run)
(http://127.0.0.1:8501/ by default).

1. Describe what you want to build, add one or more paper PDFs, then select **Build baseline**.
2. Watch the steps finish live: Read paper, Check relevance, Find or write code,
   Prepare data, Run in sandbox, Evaluate, plus Fix and re-run when a repair starts.
   Steps follow real backend stage events, not estimated time. A finished step can be
   opened while the run continues.
3. When the run ends, the page states the outcome and offers **Download code**. Open any
   step for its details: paper facts, relevance reasons, generated files and review,
   dataset files and columns, run command and log excerpt, metrics, evaluator conclusion
   and comparability with the paper.
4. **Start a new baseline** clears the inputs. **Recent** reopens one of the last five
   finished baselines; the list is stored in the browser only.

"Ready" is shown only when execution succeeded and the evaluation is `ok`. A suspicious
result, a missing evaluation or a failed repair is shown as a warning or a failure.
Repository recommendations are not executed. JSON-format retries appear in the live
status; interrupted streams are not automatically restarted. The page offers the
generated code as its one download; the JSON records (dataset card, execution,
evaluation) remain in the pipeline response and on the shared volume.

| Inputs | Live steps | Outcome and step details |
|---|---|---|
| ![Goal and paper PDF entered, with the six steps previewed](docs/images/frontend-ms5-input.png) | ![Step track while the code is being reviewed](docs/images/frontend-ms5-running.png) | ![Finished baseline with the Evaluate step opened](docs/images/frontend-ms5-result.png) |

These screenshots show the real interface in the browser-test setup: a stand-in backend
replays the recorded AdOGD result described below. The metrics are the recorded ones;
the elapsed time on the last screenshot (seconds) is not the time of a real run.

**Real local runs.** An AdOGD experiment on the local five-service stack completed in
**6 min 13 s**, with execution `succeeded`, evaluation `ok`, test accuracy **76.6%**, and
synthetic data marked `not_comparable`; it did not need execution-driven repair
([recorded input](docs/validation/local-compose/experiment.json),
[saved execution and evaluation records](docs/validation/local-compose/result.json)).
That run was made in Milestone 4, before the interface changed. On 2026-12-12 the same
paper and goal were run through this frontend on the same stack: the steps updated live
and the generated ZIP downloaded. No JSON record was saved for that second run.

**Public deployment.** The React/nginx frontend is deployed on GKE at
**[http://34.133.236.188](http://34.133.236.188)**. This endpoint serves HTTP on port 80;
HTTPS is not configured. The old Cloud Run deployment is separate and has not been
updated by the Kubernetes deployment. See [section 11](#11-milestone-5-deliverables)
for cloud evidence and scaling commands.

**Frontend deployment settings:**

| Setting | Current GKE value / behavior |
|---|---|
| `BACKEND_URL` | `http://agent-backend:8000`, without a trailing slash |
| `PORT` | `8501` inside the container; the public Service listens on port 80 |
| Health check | `GET /healthz` |
| Browser API requests | Same-origin `/api/*`, forwarded by nginx; no separate backend public URL or CORS configuration |
| Credentials | None mounted in the frontend; Google model access belongs to the backend services |
| Streaming | nginx response buffering and caching disabled; proxy read/send timeouts set to 3600 seconds |
| Upload size | nginx request-body limit is `200m` (200 MiB for the entire multipart request) |

Runs can take several minutes (the recorded local run above took 6 min 13 s).
The backend sends NDJSON progress and a heartbeat after 10 seconds without an event.
The current GKE entry point is a TCP LoadBalancer Service, with no HTTP Ingress in
front of nginx. If an HTTP proxy or Ingress is added, configure it to allow long
requests, preserve streaming responses and accept the upload body size. nginx's
3600-second read/send settings are inactivity timeouts, not a total job deadline.
The frontend does not use `PIPELINE_TIMEOUT`.

## 8. API

FastAPI services expose `/docs` and `/openapi.json`. Backend examples below use
the default host port; adjust it to your `.env` configuration.

| Method / path | Purpose / response |
|---|---|
| `GET /health` | Backend health response |
| `GET /skills` | Stored Paper Skill manifests |
| `POST /pipeline` | Multipart `purpose` + PDF `files`; returns papers, relevance, selected IDs and code/validation results |
| `POST /pipeline/stream` | Same inputs; NDJSON progress, heartbeats and one terminal result/error; used by the frontend |
| `GET /generated/{run_id}/download` | Generated code ZIP |
| `POST /evaluations` | JSON `run_id`, optional `execution_id`; returns a finished execution's evaluation |

```bash
curl --fail -N http://127.0.0.1:8000/pipeline/stream \
  -F 'purpose=Describe your experiment, expected files and columns' \
  -F 'files=@paper.pdf;type=application/pdf'
```

The frontend falls back to `/pipeline` if an older backend lacks streaming.
[API reference](docs/API.md) includes response fields, request/download examples,
error codes and evidence; [architecture](docs/ARCHITECTURE.md#6-api-contract-summary)
also lists Dataset Agent, Runner and Processor contracts.

## 9. Tests

Install [uv](https://docs.astral.sh/uv/) for local test execution; the frontend and
browser tests also need Node 22. CI uses Python 3.11, Node 22 and committed lockfiles. Automated suites fake external model/provider calls;
no cloud credentials are needed to run them.

```bash
# From the repository root: service and library tests.
for c in backend paper_processor runner dataset_agent agent1 finetune; do
  (cd "$c" && uv sync --frozen --group dev && uv run pytest -q) || break
done
(cd frontend && npm ci && npm test)

# Browser tests: they use the frontend dependencies installed above.
# Chromium installation is a one-time step.
(cd e2e && uv sync --frozen && uv run playwright install chromium && uv run pytest -v)
```

On a fresh Linux machine, use `playwright install --with-deps chromium`.
[docs/TESTING.md](docs/TESTING.md) explains test strategy, individual commands,
coverage, browser setup, reports and troubleshooting.

## 10. Continuous integration

[GitHub Actions](.github/workflows/ci.yml) runs on pushes to `milestone4` / `milestone5` / `main`,
pull requests and manual dispatch. It runs Ruff lint, six pytest suites with
coverage, frontend unit tests and build, Playwright browser flows, and builds/health-checks
all five images. Backend, processor, Dataset Agent and Runner each enforce
**at least 50% line coverage**; Agent 1 and fine-tuning coverage are report-only.

**CI result** passes only when every required job passes. Actions job summaries
and `test-results-*` artifacts contain coverage/JUnit reports; `e2e-artifacts`
contains browser screenshots and server logs.

## 11. Milestone 5 deliverables

Status checked December 12, 2026 (Eastern time). The deployment and replica demo
are complete; the remaining items below still need implementation or verification.

| Requirement | Status and evidence |
|---|---|
| Deploy the application to Kubernetes | Complete: five GKE Deployments, all 1/1 ready; [cluster and live service checks](docs/milestone5/README.md#actual-gke-results) |
| Manually scale replicas up and down | Complete: `dataset-agent` desired/ready **1/1 → 3/3 → 1/1**; [commands and terminal output](docs/milestone5/gke-scaling.log), [pod counts and timestamps](docs/milestone5/gke-scaling.json) |
| Unit tests across containers | Existing CI runs six Python suites, frontend unit tests/build and smoke checks for all five images; [workflow](.github/workflows/ci.yml) |
| API integration tests on every PR | Existing service/API tests run on every PR; browser E2E uses a stub backend. Full-stack cloud checks are currently operator-run, not a PR job; [test guide](docs/TESTING.md) |
| At least 70% API/backend line coverage and untested-code documentation | Incomplete: current blocking gates are **50%**, not 70%; coverage reports identify missing lines. Complete the threshold and module/function gap documentation before submission |
| Deploy after merge to `main` | Incomplete: cloud identity and repository variables are configured, but [the deployment job fragment](infra/deploy-job.yml.example) is inactive; GitHub OIDC exchange and automatic deployment still need verification |
| Integrated preprocessing, training and evaluation | Partial: the [existing Vertex pipeline](pipeline/README.md) includes data preparation and tuning; its evaluation step is not yet integrated |
| Retraining triggered by new data/code, with a performance gate before deployment | Incomplete: automated triggers, documented metrics/thresholds and gated promotion need integration. Restoring model serving does not establish this requirement |

### Access and deployment checks

Project `paper2baseline`; cluster `paper2baseline-ms5`; zone `us-central1-a`;
namespace `paper2baseline`. The application runs on one `e2-standard-4` worker.
From the repository root, an authorized operator can inspect the existing cluster:

```bash
export KUBECONFIG="$PWD/infra/gke.kubeconfig"
gcloud container clusters get-credentials paper2baseline-ms5 \
  --project=paper2baseline --zone=us-central1-a
kubectl --context gke_paper2baseline_us-central1-a_paper2baseline-ms5 \
  -n paper2baseline get deployments,pods,services
curl --fail http://34.133.236.188/healthz
curl --fail http://34.133.236.188/api/health
```

[Operator setup and image deployment](infra/README.md) ·
[Cloud verification records](docs/milestone5/README.md) ·
[Showcase QR](docs/milestone5/showcase-qr.png).
The external IP may change if the frontend Service is recreated; update the URL
and QR then. Public HTTP/API checks passed; a live GKE browser walkthrough has not
yet been recorded. The screenshots in section 7 come from the browser-test setup.

### Reproduce the replica demo

These commands change the dataset-agent replica count and wait for readiness at
each stage. The saved evidence records the completed run; rerunning is optional.

```bash
for replicas in 1 3 1; do
  kubectl --context gke_paper2baseline_us-central1-a_paper2baseline-ms5 \
    -n paper2baseline scale deployment/dataset-agent --replicas="$replicas"
  kubectl --context gke_paper2baseline_us-central1-a_paper2baseline-ms5 \
    -n paper2baseline rollout status deployment/dataset-agent --timeout=180s
  kubectl --context gke_paper2baseline_us-central1-a_paper2baseline-ms5 \
    -n paper2baseline get deployment/dataset-agent
done
```

For timestamped JSON and terminal logs, use `infra/ms5.py scale` as described in
the [operator guide](infra/README.md#acceptance-evidence-and-scaling). This is pod
replica scaling on one node, not a load test, node autoscaling or proof of higher
throughput. Shared storage and in-memory state limit multi-node scaling.

Earlier Milestone 4 evidence remains in the [design document](docs/ARCHITECTURE.md),
[local Compose validation](docs/LOCAL_COMPOSE_VALIDATION.md), [API reference](docs/API.md)
and [test guide](docs/TESTING.md).

## 12. Limitations and further reference

Browser CI drives the real frontend against a **backend stub**.
The five-real-service browser run is manual and documented separately. Generated
code may ignore the prepared data, evaluation is partly model-based, and the
Runner is process/container containment with network access, not VM isolation.
Long requests have progress events but no durable job/resume API. See
[detailed limitations](docs/AGENT_WORKFLOWS.md#limitations-and-next-steps).

The GKE deployment uses one node and shared ReadWriteOnce storage; it is not highly
available. Model-access and synthetic PDF smoke tests establish serving availability,
not model quality or a complete cloud PDF-to-baseline run. Remaining Milestone 5
work is listed in [section 11](#11-milestone-5-deliverables).

Monitoring, training, evaluation, the Vertex Pipeline and historical Cloud Run
deployment are covered in [docs/OPERATIONS.md](docs/OPERATIONS.md). `deploy-ms4.sh`
pins the older Cloud Run images, including the Streamlit frontend; it is not the
React/GKE deployment command. Current Kubernetes operations use [infra/](infra/README.md).

## 13. Team

Main responsibility in Milestone 4:

| Member        | Main responsibility                                                                                       |
| ------------- | --------------------------------------------------------------------------------------------------------- |
| Hezi Jiang    | Upgrade Agent 3: executable output (entry command, dependencies), revision from Agent 4 feedback |
| Ylesia Wu     | Agent 4: dataset agent and code runner                                                                    |
| Yilin Jiang   | Agent 4: evaluation step, `POST /evaluations`, evaluation tests                                           |
| Tong Zhou     | CI: tests, lint, container builds, coverage; API tests; browser end-to-end tests                          |
| Mingjiao Diao | Frontend, Docker Compose, integration of the full flow, design document, screenshots                      |
