# Paper2Baseline — Milestone 5

Milestone 5 focuses on Kubernetes deployment, CI/CD, automated model retraining
and promotion, and the new React frontend. Paper2Baseline takes research PDFs
and an experiment goal, then recommends a repository or generates, runs and
checks a baseline implementation.

This README covers Milestone 5. Local development instructions are in the
[setup guide](docs/LOCAL_SETUP.md); detailed API and agent behavior remain in the
component documentation.

**[Live application](http://34.133.236.188)** ·
[Showcase QR](docs/milestone5/showcase-qr.png) ·
[Cloud evidence](docs/milestone5/README.md) ·
[Kubernetes operator guide](infra/README.md) ·
[GitHub Actions](https://github.com/YilinJiang7/ac215_Paper2Baseline/actions)

The public endpoint uses **HTTP on port 80**; HTTPS is not configured.
Status below is based on the code and deployment checked on December 12, 2026
(Eastern time). This milestone is still in progress.

## 1. Deliverables and current status

| Deliverable | Current status | Owner |
|---|---|---|
| Deploy the five application services to Kubernetes | Deployed on GKE; all five Deployments verified 1/1 ready | Mingjiao |
| Demonstrate manual replica scaling | Completed: dataset-agent **1 → 3 → 1**, with commands, timestamps and readiness logs | Mingjiao |
| GitHub deployment authentication and showcase QR | WIF provider, deploy identity and eight repository variables configured; QR generated. Actual GitHub OIDC exchange remains to be verified by the deployment workflow | Mingjiao / Tong |
| Keep `/data` on the existing shared bucket | Mounted through GCS FUSE CSI: existing `runtime/` prefix → `/data`; [roundtrip evidence](docs/milestone5/gke-bucket-storage.json) | Mingjiao |
| Unit/API integration tests and 70% API/backend coverage | CI enforces **70%** on backend, processor, dataset agent and runner (measured 94–100%); new service integration tests run the backend against the real Dataset Agent and Runner; [untested functions and modules](docs/UNTESTED.md) are listed with reasons and in every CI run | Tong |
| Automatic deployment after merge to `main` | `deploy-gke` job in [CI](.github/workflows/ci.yml): after every check passes, a push to `main` builds the five images and rolls them out with GitHub OIDC. Takes effect once `milestone5` is merged into `main`; the first run verifies the OIDC exchange | Tong |
| Automated retraining on new data or code | Pending integration: data preparation and tuning components exist; evaluation, triggers and candidate-model output still need wiring | Ylesia |
| Shadow testing, quality thresholds and model promotion | Pending: define and document metrics/thresholds, test candidates and connect promotion to the application | Hezi / Ylesia |
| Application reads the current promoted model | Pending: agree on `current.json` and implement runtime lookup; current deployment reads an endpoint from a ConfigMap | Ylesia / Hezi |
| New frontend and deployment | React/nginx frontend deployed on GKE; frontend tests/build and stub-backed browser tests are in CI | Yilin |

## 2. Kubernetes deployment

| Resource | Configuration |
|---|---|
| Google Cloud project | `paper2baseline` |
| Cluster / zone | `paper2baseline-ms5` / `us-central1-a` |
| Namespace | `paper2baseline` |
| Worker | One `e2-standard-4` node |
| Images | Five Linux AMD64 images in Artifact Registry; [tags and digests](docs/milestone5/gke-images.json) |
| Public entry | Frontend LoadBalancer Service, port 80 → container port 8501 |
| Internal services | Backend :8000, paper processor :8001, dataset agent :8003, runner :8002; all ClusterIP |
| Current storage | `gs://paper2baseline-data-2026/runtime/` mounted at `/data` in all four data services; former PVC retained for rollback |

```mermaid
flowchart LR
    Browser --> LB[Public TCP LoadBalancer :80]
    LB --> Frontend[React + nginx :8501]
    Frontend -->|/api/| Backend[Backend :8000]
    Backend --> Processor[Paper processor + Agent 1 :8001]
    Backend --> Dataset[Dataset agent :8003]
    Backend --> Runner[Code runner :8002]
    Backend --- Data[(Shared bucket runtime prefix)]
    Processor --- Data
    Dataset --- Data
    Runner --- Data
```

Agent 1 runs inside the paper-processor image; it is not a separate sixth
container. Model-calling services use GKE Workload Identity. The frontend has no
Google credentials, and the runner has a separate identity without model access.

### Shared bucket storage

All four data services mount the existing
`gs://paper2baseline-data-2026/runtime/` prefix at `/data` using the GKE Cloud
Storage FUSE CSI driver. Existing uploads, Paper Skills, datasets, generated
code and execution records are available through the same application paths.
The mount does not include the bucket's separate training-data prefixes.

The model-runtime identity and separate runner identity have Storage Object User
file access on the `runtime/` managed folder only. The CSI sidecar also needs
bucket metadata/object-list access; this does not grant object-content reads or
writes outside `runtime/`. nginx has no bucket mount or storage permissions. Metadata/list caches are disabled for cross-service file handoffs;
directory renames are enabled with a 10,000-object limit. On this flat bucket,
directory renames are not atomic; the application reads completed artifacts after
preparation returns. Generated programs run on local `/work`, not directly on FUSE.

The previous PVC was empty when inspected and is retained for rollback. Existing
bucket objects were not overwritten or deleted during the switch.
[Existing-artifact checksum and bidirectional bucket checks](docs/milestone5/gke-bucket-storage.json).

### Inspect the existing deployment

From the repository root, use an authorized Google Cloud account and installed
`gcloud`, the GKE auth plugin, `kubectl` and `uv`:

```bash
export KUBECONFIG="$PWD/infra/gke.kubeconfig"
gcloud container clusters get-credentials paper2baseline-ms5 \
  --project=paper2baseline --zone=us-central1-a
kubectl --context gke_paper2baseline_us-central1-a_paper2baseline-ms5 \
  -n paper2baseline get deployments,pods,services
curl --fail http://34.133.236.188/healthz
curl --fail http://34.133.236.188/api/health
```

For image builds and application updates, follow the [operator guide](infra/README.md).
Cluster creation is separate from application rollout; do not create a second
cluster just to inspect the running application.

### Manual scaling: 1 → 3 → 1

The completed demo increased dataset-agent replicas from one to three, then
returned to one. Desired and ready counts matched at every recorded stage.
[Terminal output and commands](docs/milestone5/gke-bucket-scaling.log) ·
[Pod names, counts and timestamps](docs/milestone5/gke-bucket-scaling.json).

To repeat the demo after connecting to the cluster:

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

`infra/ms5.py scale` records JSON and terminal logs automatically. This demo
scales pods on one node; it does not demonstrate node autoscaling, a load test or
higher throughput. The deployment retains its single-node placement for the course demo;
bucket storage does not establish that the stateful application can scale across nodes.

## 3. React frontend

Open **[http://34.133.236.188](http://34.133.236.188)**, enter an experiment goal,
upload paper PDFs and select **Build baseline**. The page shows live stage
progress, results and generated-code download. Step details can be opened during
a run; Recent keeps the last five finished results in that browser.

| Deployment setting | Value / behavior |
|---|---|
| Runtime | nginx serving a static React production build |
| `BACKEND_URL` | `http://agent-backend:8000`, without a trailing slash |
| `PORT` | `8501` inside the container |
| Health endpoint | `/healthz` |
| API routing | Browser uses same-origin `/api/*`; nginx proxies to the private backend |
| Credentials / CORS | No frontend Google credentials; no separate backend CORS configuration needed |
| Progress streaming | NDJSON; response buffering and caching disabled; backend heartbeat after 10 seconds without an event |
| Proxy timeouts | Read/send inactivity timeouts of 3600 seconds |
| Upload limit | `200m` (200 MiB for the entire multipart request) |

Runs can take several minutes. Any added HTTP proxy or Ingress must preserve
streaming, allow long requests and accept the upload size. The current GKE entry
point is a TCP LoadBalancer Service, with no HTTP Ingress. `PIPELINE_TIMEOUT` is
not used by this frontend. [Frontend source, tests and development guide](frontend/README.md).

| Input | Progress | Result |
|---|---|---|
| ![Experiment goal and PDF upload](docs/images/frontend-ms5-input.png) | ![Live pipeline steps](docs/images/frontend-ms5-running.png) | ![Result and evaluation details](docs/images/frontend-ms5-result.png) |

These screenshots are from the real React interface against a stub backend;
they are not screenshots of a complete live GKE model-assisted run. Public
HTTP/API checks passed, but a live GKE browser walkthrough has not yet been recorded.

## 4. CI/CD

[One GitHub Actions workflow](.github/workflows/ci.yml) tests every pull request
and every push to `milestone5` or `main`, and deploys after a merge to `main`:

```text
lint -> 6 Python test suites (coverage) -> build + health check of 5 images -> CI result -> deploy to GKE
     -> frontend unit tests + build ----------------------------------------> CI result    (push to main)
     -> browser end-to-end tests (stub backend) ----------------------------> CI result
     -> service integration (backend + dataset agent + runner) -------------> CI result
     -> deployment tooling tests -------------------------------------------> CI result
```

**Testing.** External model/provider calls are replaced by fakes, so tests need
no Google credentials. Backend, processor, dataset agent and runner must keep
**at least 70%** line coverage (measured 94–100%); Agent 1 and fine-tuning
coverage are report-only. Each test job's summary shows the coverage table and
the functions no test runs; [docs/UNTESTED.md](docs/UNTESTED.md) explains why
they are untested. The integration job starts the real Dataset Agent and Code
Runner servers and sends a `/pipeline` request through them: real HTTP calls,
real dataset files on a shared folder, the generated program running in the
Runner, and the evaluator reading its results; only model answers are scripted.
Details: [Testing guide](docs/TESTING.md).

**Deployment.** The `deploy-gke` job runs only after **CI result** passes, and
only for a push to `main` (a merged pull request) or a manual run with *deploy*
ticked on `main`/`milestone5`; pull requests never receive cloud access. It signs
in through GitHub OIDC and Workload Identity Federation as
`p2b-ms5-deployer` (no JSON key; [repository variables](docs/milestone5/github-deployment-variables.json)),
builds and pushes the five images tagged with the commit SHA, and runs
`infra/ms5.py deploy --app-only`, which updates Deployments, Services and
ConfigMaps and waits for every rollout. The promoted model (`approved-model`
ConfigMap), storage, identities and nodes are not changed by CI. When the ML
quality gate becomes a workflow job, it is added to the deploy job's `needs`.

Coverage/JUnit files are uploaded as `test-results-*` artifacts; browser
screenshots and logs are in `e2e-artifacts`; the deploy job's summary records the
deployed commit and the resulting Deployments.

## 5. ML retraining and model promotion

The intended Milestone 5 workflow is:

1. New data or a code update triggers preprocessing and retraining.
2. Evaluation produces candidate metrics and applies documented quality thresholds.
3. Shadow testing compares the candidate with the current model.
4. A passing candidate is promoted through an agreed `current.json` contract.
5. The application reads the promoted model; failing candidates do not replace it.

**Current implementation:** [the pipeline](pipeline/pipeline.py) contains data
preparation, teacher-label generation, tuning-file construction and supervised
tuning. Evaluation is not yet wired into that pipeline. Automated data/code
triggers, candidate output, shadow testing, threshold-based promotion and
`current.json` runtime lookup remain to be integrated. Ylesia and Hezi will agree
on the file location, schema and update/read behavior; those details are not yet
implemented in the deployed application. Final metrics and numeric thresholds
must be documented with the evaluation results before this requirement is complete.

The current GKE processor reads `AGENT1_UNIT_MODEL` from `approved-model`.
The existing tuned summarizer was restored to
`projects/959795059814/locations/us/endpoints/8538156390424772608`, using the same
original model version and checkpoint. Real model calls and synthetic PDF
processing passed. This confirms serving availability, not a new quality score
or the planned retraining/promotion gate.
[Model identity and recovery evidence](docs/milestone5/README.md#restored-agent-1-model-endpoint).

## 6. Validation and evidence

| Check | Recorded result / evidence |
|---|---|
| Five services, internal routing and storage | Healthy services, nginx API proxy, shared-file checks, invalid-upload rejection and non-root runner execution on the bucket-backed deployment; [verification](docs/milestone5/gke-bucket-verification.json) |
| Original bucket storage | Existing skill checksum and GCS ↔ all four service mounts; [roundtrip checks](docs/milestone5/gke-bucket-storage.json) |
| Public endpoint | HTML, `/healthz`, `/api/health` and `/api/skills` returned HTTP 200; [record](docs/milestone5/gke-public-http.json) |
| Replica scaling | Dataset-agent 1/1 → 3/3 → 1/1; [log](docs/milestone5/gke-bucket-scaling.log) |
| Model serving | Foundation and tuned endpoint calls passed; [record](docs/milestone5/gke-model-access.json) |
| Agent 1 in the deployed container | Synthetic PDF processed with structured resources and no missing units; [record](docs/milestone5/gke-paper-processing.json) |
| Deployment identity | App rollout and permission-boundary checks; [log](docs/milestone5/gke-rbac-rollout.log), [permissions](docs/milestone5/gke-rbac-permissions.json) |

To repeat infrastructure verification without paid model calls:

```bash
uv run --project infra python infra/ms5.py verify \
  --context gke_paper2baseline_us-central1-a_paper2baseline-ms5 \
  --out infra/evidence/gke
uv run --project infra python -m unittest discover -s infra -p 'test_*.py' -v
```

Model/PDF smoke commands and their billing scope are in the
[cloud evidence guide](docs/milestone5/README.md#reproduce-the-checks).
Infrastructure checks and synthetic PDF processing do not establish a full cloud
PDF-to-baseline run, model accuracy or reproduction of a paper's results.

The service IP can change if the frontend Service is recreated; update the URL
and QR afterward. The cluster uses one node and is not highly available.
Running cloud resources continue to incur charges; follow the operator guide
for cleanup after saving the required evidence.

## 7. Milestone 5 team responsibilities

| Member | Responsibility | Dependencies |
|---|---|---|
| Mingjiao Diao | Kubernetes deployment; replica scaling demo; GitHub deployment authentication; QR; keep `/data` on the existing bucket | Infrastructure handoff for CI/CD and frontend integration |
| Tong Zhou | Raise CI coverage to 70%; document untested code; API integration tests; automatic deployment; merge to `main` | Deployment identity and cluster handoff from Mingjiao |
| Ylesia Wu | Retraining triggers, new-data handling, evaluation and threshold checks; candidate model output; make the app read the current model | Agree on `current.json` with Hezi; use Mingjiao's GitHub/cloud identity setup |
| Hezi Jiang | Shadow testing and model upgrade; confirm thresholds; consolidate the README | Agree on `current.json` with Ylesia; deployment and frontend sections from Mingjiao and Yilin |
| Yilin Jiang | New frontend, frontend deployment and frontend README section | Coordinate deployment and recording with Mingjiao |
