# Paper2Baseline

Paper2Baseline turns research papers into a working starting point. You upload
one or more PDFs and describe the experiment you want to build; the app reads the
papers, checks they fit your goal, finds or writes a baseline implementation,
prepares data, runs the code in a sandbox and evaluates the result.

**[Live application](http://34.133.236.188)** ·
[Video](https://youtu.be/QAmP7VJcDZw) ·
[Blog post](https://harvard-iacs.github.io/AC215-Projects/projects/ac215-fall-2026/paper2baseline/) ·
[Showcase QR](docs/milestone5/showcase-qr.png) ·
[GitHub Actions](https://github.com/YilinJiang7/ac215_Paper2Baseline/actions)

| Milestone 5 requirement | Section |
|---|---|
| Prerequisites and setup instructions | [3](#3-prerequisites-and-setup) |
| Usage details and examples | [4](#4-usage-and-examples) |
| Deployment instructions; Kubernetes; scaling | [5](#5-deployment) |
| CI/CD, 70% coverage, untested code | [5.2](#52-continuous-deployment), [6](#6-ci-and-testing) |
| ML workflow, metrics and thresholds | [7](#7-ml-workflow) |
| Known issues and limitations | [8](#8-known-issues-and-limitations) |

## 1. Overview and architecture

| Step in the app | What happens | Service |
|---|---|---|
| Read paper | Agent 1 splits each PDF into units, summarizes them with a fine-tuned Gemini model and writes a Paper Skill | Paper processor |
| Check relevance | Agent 2 checks each paper against your goal | Backend |
| Find or write code | Agent 3 recommends an existing repository or generates a codebase | Backend |
| Prepare data | Agent 4 finds or generates a dataset for the run | Dataset agent |
| Run in sandbox | Agent 4 runs the generated program as a non-root job | Runner |
| Evaluate | Agent 4 checks the run's metrics and logs | Backend |

```mermaid
flowchart LR
    Browser --> LB[Public LoadBalancer :80]
    LB --> Frontend[React + nginx :8501]
    Frontend -->|/api/| Backend[Backend :8000]
    Backend --> Processor[Paper processor + Agent 1 :8001]
    Backend --> Dataset[Dataset agent :8003]
    Backend --> Runner[Code runner :8002]
    Backend --- Data[(Shared bucket runtime prefix)]
    Processor --- Data
    Dataset --- Data
    Runner --- Data
    Processor -.-> Vertex[Vertex AI: Gemini + tuned endpoint]
    Backend -.-> Vertex
    Dataset -.-> Vertex
```

The five services run as separate containers. Agent 1 is a library inside the
paper processor image, not a sixth container. Model calls use Vertex AI through
GKE Workload Identity, with no key files. The frontend has no Google credentials,
and the runner has its own identity without model access. API reference:
[docs/API.md](docs/API.md).

## 2. Repository structure

```text
frontend/          React app served by nginx; proxies /api/* to the backend
backend/           FastAPI: Agents 2-4 and the /pipeline API
paper_processor/   FastAPI wrapper that runs Agent 1 on uploaded PDFs
agent1/            Agent 1 library: outline, unit summaries, Paper Skill
dataset_agent/     FastAPI: prepares datasets for a run
runner/            FastAPI: runs generated code in a sandbox
finetune/          Labelling, tuning, evaluation, quality gate, shadow test
pipeline/          Vertex AI retraining pipeline
infra/             GKE deployment, image builds, scaling and verification
e2e/               Browser end-to-end tests against a stub backend
docs/              API, testing, ML workflow, setup and evidence
.github/workflows/ CI/CD (ci.yml), retraining (retrain.yml), shadow test
docker-compose.yml Local stack with all five services
```

Each service has its own `pyproject.toml`, `uv.lock`, tests and Dockerfile.

## 3. Prerequisites and setup

| Need | For |
|---|---|
| Docker Desktop with Compose v2 | Running the app locally |
| [gcloud CLI](https://cloud.google.com/sdk/docs/install) and a Google account with access to project `paper2baseline` (Vertex AI) | Model calls, deployment |
| [uv](https://docs.astral.sh/uv/) | Running tests and deployment tools |
| `kubectl` and the GKE auth plugin | Inspecting or deploying the cluster |

Run the whole app locally:

```bash
git clone https://github.com/YilinJiang7/ac215_Paper2Baseline.git
cd ac215_Paper2Baseline
gcloud auth application-default login
gcloud auth application-default set-quota-project paper2baseline
cp .env.example .env
docker compose up --build -d --wait
```

The app is then at http://127.0.0.1:8501 and the backend's Swagger page at
http://127.0.0.1:8000/docs. Stop it with `docker compose down`. Ports, settings
and troubleshooting: [local setup guide](docs/LOCAL_SETUP.md). Tests:
`cd backend && uv run pytest`, and the same for each service
([testing guide](docs/TESTING.md)).

## 4. Usage and examples

### Web app

1. Open **http://34.133.236.188**.
2. Describe what you want to build and add one or more PDFs with selectable text.
3. Select **Build baseline**. The six steps show live progress; open any step for
   its details. A run takes about 6 minutes.
4. When it finishes, download the generated code as a ZIP, or open **Recent** to
   see your last five results in this browser.

| Input | Progress (live on GKE) |
|---|---|
| ![Experiment goal and PDF upload](docs/images/frontend-ms5-input.png) | ![Live pipeline steps on the deployed app](docs/images/frontend-ms5-live-running.png) |
| **Result (live on GKE)** | **Step details: Evaluate** |
| ![Finished run on the deployed app](docs/images/frontend-ms5-live-result.png) | ![Evaluation verdict and metrics](docs/images/frontend-ms5-result.png) |

The progress and result screenshots are from a live run on the deployed app on
December 14, 2026: one 21-page paper, finished in 3 min 36 s. The input and
Evaluate screenshots show the same interface with a recorded earlier run
([run record](docs/validation/local-compose/result.json)).

### API

The public app proxies `/api/*` to the backend:

```bash
curl http://34.133.236.188/api/health    # {"status":"ok"}
curl http://34.133.236.188/api/skills    # Paper Skills processed so far
curl --max-time 900 -X POST http://34.133.236.188/api/pipeline \
  -F "purpose=Implement the method from Section 4 as a runnable baseline" \
  -F "files=@paper.pdf;type=application/pdf"
```

`/api/pipeline/stream` returns the same result with live progress events. All
endpoints and response fields: [docs/API.md](docs/API.md).

### Model token usage and cost

Every model call writes one JSON line with its token counts (input, cached,
output, thinking) and estimated cost in dollars. GKE sends it to Cloud Logging
(filter `jsonPayload.event="llm_call"`); Agent 1 lines include `paper_id`, so
one paper's tokens and cost can be added up. Measured on December 14, 2026:

| Run | Calls | Input tokens | Output tokens | Est. cost |
|---|---|---|---|---|
| Agent 1 on one 21-page paper | 13 | 26,543 | 6,053 + 138 thinking | $0.038 |
| Full run on a new paper (typical) | ≈ 25 | ≈ 70,000 | ≈ 18,500 | ≈ $0.11 |
| Full run on a new paper (many code rounds) | ≈ 50 | ≈ 140,000 | ≈ 34,000 | ≈ $0.23 |

Full-run figures add the Agent 1 run to 30 days of earlier backend and
dataset-agent logs, which did not record thinking tokens, so actual usage is
somewhat higher. Fields, queries and prices: [docs/COST_LOGGING.md](docs/COST_LOGGING.md).

## 5. Deployment

### 5.1 Kubernetes on GKE

| Resource | Configuration |
|---|---|
| Project / cluster / zone | `paper2baseline` / `paper2baseline-ms5` / `us-central1-a` |
| Namespace / node | `paper2baseline` / one `e2-standard-4` |
| Images | Five Linux AMD64 images in Artifact Registry, tagged with the commit SHA |
| Public entry | Frontend LoadBalancer Service, port 80 → container 8501 |
| Internal services | Backend :8000, processor :8001, dataset agent :8003, runner :8002 (ClusterIP) |
| Storage | `gs://paper2baseline-data-2026/runtime/` mounted at `/data` in the four data services (GCS FUSE CSI) |
| Current model | ConfigMap `approved-model` (`AGENT1_UNIT_MODEL`), changed only by ML promotion |

Storage permissions, the FUSE mount and first-time cluster creation are in the
[operator guide](infra/README.md).

### 5.2 Continuous deployment

The `deploy-gke` job in [ci.yml](.github/workflows/ci.yml) deploys every merge
to `main`:

1. It starts only after **CI result** passes (all tests, lint and image builds).
2. It signs in with GitHub OIDC and Workload Identity Federation as
   `p2b-ms5-deployer`; there is no JSON key.
3. It builds the five images, tags them with the commit SHA and pushes them to
   Artifact Registry.
4. It runs `infra/ms5.py deploy --app-only`, which updates Deployments, Services
   and ConfigMaps and waits for every rollout.

CD does not change the `approved-model` ConfigMap, storage, identities or nodes.
Pull requests never get cloud access. A manual run with *deploy* ticked
(**Actions → CI → Run workflow**) deploys `main` or `milestone5`, and running it
on an earlier commit rolls back.

On December 15, 2026, merging [`d193857`](https://github.com/YilinJiang7/ac215_Paper2Baseline/commit/d1938579d7c6fa24ffc61136e7852a985904f538)
into `main` triggered a [successful GKE deployment](https://github.com/YilinJiang7/ac215_Paper2Baseline/actions/runs/49598795687).
All five services ran images tagged with that commit.

### 5.3 Manual deployment and inspection

```bash
export KUBECONFIG="$PWD/infra/gke.kubeconfig"
gcloud container clusters get-credentials paper2baseline-ms5 \
  --project=paper2baseline --zone=us-central1-a
uv run --project infra python infra/build_images.py
uv run --project infra python infra/ms5.py deploy --app-only \
  --context gke_paper2baseline_us-central1-a_paper2baseline-ms5
kubectl -n paper2baseline get deployments,pods,services
curl --fail http://34.133.236.188/api/health
```

### 5.4 Manual scaling: 1 → 3 → 1

Dataset-agent replicas were scaled from one to three and back to one; desired
and ready counts matched at every step
([terminal log](docs/milestone5/gke-bucket-scaling.log),
[pod names and timestamps](docs/milestone5/gke-bucket-scaling.json)).

```bash
for replicas in 1 3 1; do
  kubectl -n paper2baseline scale deployment/dataset-agent --replicas="$replicas"
  kubectl -n paper2baseline rollout status deployment/dataset-agent --timeout=180s
  kubectl -n paper2baseline get deployment/dataset-agent
done
```

`infra/ms5.py scale` runs the same demo and records the logs. More deployment
evidence (service health, storage, model access, permissions):
[cloud evidence](docs/milestone5/README.md).

## 6. CI and testing

[ci.yml](.github/workflows/ci.yml) runs on every pull request and every push to
`milestone5` or `main`:

```text
lint ─► unit tests + coverage (6 suites) ─► build + health-check 5 images ─┐
     ─► frontend unit tests + build ───────────────────────────────────────┤
     ─► browser end-to-end tests (stub backend) ───────────────────────────┼─► CI result ─► deploy to GKE (main only)
     ─► service integration (backend + dataset agent + runner) ────────────┤
     ─► deployment tooling tests ──────────────────────────────────────────┘
```

| Suite | Line coverage | Required |
|---|---|---|
| Backend | 97% | ≥ 70% |
| Paper processor | 100% | ≥ 70% |
| Dataset agent | 94% | ≥ 70% |
| Runner | 94% | ≥ 70% |
| Agent 1 / fine-tuning | 66% / 42% | Report only |

Coverage is from the CI run of December 14, 2026. Model calls are replaced by
fakes, so tests need no Google credentials. The integration job starts the real
Dataset Agent and Runner and sends a `/pipeline` request through them; only the
model answers are scripted. Untested functions and the reasons:
[docs/UNTESTED.md](docs/UNTESTED.md). Running the tests: [docs/TESTING.md](docs/TESTING.md).

## 7. ML workflow

Agent 1 summarizes each unit of a paper with a fine-tuned `gemini-3.5-flash-lite`,
trained on labels from `gemini-3.8-flash`. Retraining runs as a
[Vertex AI pipeline](pipeline/pipeline.py):

```text
trigger ─► new data ─► units ─► teacher labels ─► tuning ─► evaluation ─► gate ─┬─► candidate ─► shadow test ─► production
                                                                                └─► blocked: current model keeps serving
```

| Trigger | Condition |
|---|---|
| Code | A push that changes the unit prompt, outline or unit code, labelling, tuning or `dvc.lock` |
| New data | Every six hours, check for 25 eligible papers uploaded since the latest training cutoff across the production model and rejected candidates |
| Manual | `workflow_dispatch` in **Actions → Retrain** |

**Offline quality gate** on the fixed 61 test units. A model is registered as a
candidate only if every check passes:

| Check | Threshold | Production v1 |
|---|---|---|
| Output success rate | ≥ 0.95 | 1.00 |
| Fact quotes found in the source | ≥ 0.75 | 0.80 |
| Facts supported by the source (LLM judge) | ≥ 0.93 | 0.97 |
| Summary faithfulness (judge, 1–5) | ≥ 4.5 | 4.88 |
| Key detail coverage (judge, 1–5) / tag F1 | ≥ base model, same run | 3.97 / 0.51 |
| Judge errors | = 0 | 0 |

**Shadow test and promotion.** The candidate and production models summarize
the same units from the first 10 eligible papers uploaded after registration.
To replace the production model, the candidate must meet at least one
improvement threshold without scoring lower on any metric.

| Metric | Minimum improvement | Production | Candidate |
|---|---:|---:|---:|
| Summary faithfulness (1–5) | +0.2 | 4.92 | 4.76 |
| Key detail coverage (1–5) | +0.2 | 4.63 | 4.78 |
| Fact support rate | +5 percentage points | 100% | 98.24% |
| Output success rate | +5 percentage points | 100% | 100% |

**December 15, 2026 result.** The candidate passed offline evaluation but
scored lower on faithfulness and fact support in the 10-paper comparison above.
The team manually triggered [Shadow deployment](https://github.com/YilinJiang7/ac215_Paper2Baseline/actions/runs/49668392231).
The workflow automatically recorded the rejection in `history`, cleared
`candidate` and kept the production model serving users.

When a candidate passes, the workflow updates `approved-model` and rolls out
`paper-processor`. See the [ML workflow guide](docs/ML_WORKFLOW.md#candidate-and-promotion)
for the selection rules and registry updates.

## 8. Known issues and limitations

- **HTTP only.** The public endpoint has no HTTPS; do not upload confidential papers.
- **One node.** The cluster is not highly available. The scaling demo adds pod
  replicas on that node; it does not show node autoscaling or higher throughput.
- **The public IP can change** if the frontend Service is recreated; the URL and
  QR code then need updating.
- **Runs take minutes:** about 4–6 minutes for one paper, longer for several.
- **Results are a baseline, not a reproduction.** Evaluation runs on prepared or
  generated data, so metrics are not comparable with the paper's.
- **Costs are estimates.** Token costs use list prices; the cluster costs roughly
  $6–8 a day while running, whether or not it is used.
- **Uploads become training data.** Uploaded papers may be used for retraining
  and shadow tests; upload only papers you may share.
- **Model promotion.** The live run verified rejection. We have yet to verify
  a passing candidate's rollout to production or a rollback after a failed rollout.
