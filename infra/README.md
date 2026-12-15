# Milestone 5 — Kubernetes deployment (Mingjiao)

This directory implements the deployment, replica demo, GitHub authentication setup, and showcase QR tooling. It does not replace Tong's tests/coverage pipeline or the ML evaluation/promotion work owned by Ylesia and Hezi.

## What is deployed

```mermaid
flowchart LR
    User --> LB[Public LoadBalancer :80]
    LB --> F[React + nginx frontend :8501]
    F --> B[Backend :8000]
    B --> P[Paper processor + Agent 1 :8001]
    B --> D[Dataset agent :8003]
    B --> R[Code runner :8002]
    P --- V[(Shared bucket runtime prefix)]
    D --- V
    R --- V
    B --- V
    P --> AI[Existing Vertex AI models]
    D --> AI
    B --> AI
```

All four data services mount `gs://paper2baseline-data-2026/runtime/` at `/data` through the GKE Cloud Storage FUSE CSI driver. The model-runtime Google service account and the runner Kubernetes identity have Storage Object User access on that managed folder only, plus bucket-level `roles/storage.legacyBucketReader` for the managed sidecar’s unprefixed bucket probe. That metadata/list role does not include `storage.objects.get/create/update/delete`; file-content access outside `runtime/` is not granted. The frontend has no storage permissions or mount. No new bucket is created and existing objects are not overwritten. `DATA_ROOT=/data` maps to the same runtime artifacts used by the other deployment.

`only-dir=runtime` limits the mounted view. Metadata, negative lookup and kernel listing caches are disabled so files written by one service are visible to the others. `rename-dir-limit=10000` supports the application's completed-directory publication; directory renames on the flat bucket are not atomic. Readers should consume artifacts after preparation completes. Root-only mount modes keep the runner's non-root generated program from reading `/data` directly; it executes a copied program/data set on local `/work`.

The cloud manifests no longer create or reference a disk PVC. The former 20 GiB PVC was empty at migration and remains untouched for rollback; it still incurs disk charges. Local kind mode retains its ReadWriteOnce PVC. The cloud deployment keeps the existing single-node placement; storage alone does not make stateful services highly available.

Frontend sessions, backend in-memory tasks, and runner executions are stateful. Only the dataset service is used for the replica demo. The current course deployment keeps one node; do not treat bucket storage as proof that the stateful application supports arbitrary replica or node scaling. The cluster is configured to retain the node label on replacement and upgrade without surge nodes.

Only the React/nginx service is exposed publicly. Backend services are ClusterIP. Model access uses a dedicated Workload Identity service account. The runner has a separate Kubernetes identity, no model environment/secret, and executes generated programs as the existing `sandbox` user. The synthetic acceptance test checks the non-root UID. This does not establish a complete security boundary for hostile generated code.

## Files and prerequisites

| File | Purpose |
|---|---|
| `bucket_storage.py` | Enable the existing cluster’s GCS FUSE addon, grant runtime-folder access, and verify bidirectional bucket/mount I/O |
| `ms5.py` | Render/apply manifests; inspect cloud; record service/storage/runner checks and replica counts; create a QR only after HTTP 200 |
| `paper_smoke.py` | Process a synthetic PDF through the real Agent 1 container; remove only its own test files |
| `model_smoke.py` | Two tiny live predictions to check runtime Workload Identity and model availability; not quality evaluation |
| `restore_summarizer.py` | Operator recovery of the original evaluated model version/checkpoint on a shared Gemini endpoint |
| `build_images.py` | Build all five images; processor uses repository-root context so Agent 1 is included; GKE images target AMD64 |
| `github_oidc.py` | Print/apply repo-scoped short-lived GitHub authentication plus namespace rollout RBAC |
| `deploy-job.yml.example` | The reviewed deploy-job fragment; active as `deploy-gke` in `.github/workflows/ci.yml` |
| `test_deployment.py` | Storage placement, identity separation, model preservation, context and failure-recovery tests |
| `../docs/milestone5/` | Actual validation evidence and cloud deployment status |

Use Python 3.11+, uv, Docker/buildx, kubectl, gcloud and the GKE auth plugin. Install the plugin with `gcloud components install gke-gcloud-auth-plugin` where component management is supported. Use a kubectl version compatible with the target cluster. No global kubectl context is selected by these tools; every operation takes an explicit context. Keep a separate `KUBECONFIG` for this deployment.

```bash
cp infra/config.example.json infra/config.json
python3 - <<'PY'
import json, subprocess
from pathlib import Path
p=Path('infra/config.json'); c=json.loads(p.read_text())
c['image_tag']=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()
p.write_text(json.dumps(c,indent=2)+'\n')
PY
uv sync --project infra --frozen
uv run --project infra python -m unittest discover -s infra -p 'test_*.py' -v
uv run --project infra python infra/ms5.py render > /tmp/p2b-kubernetes.yaml
uv run --project infra python infra/ms5.py plan
```

The JSON config, evidence working directory, kubeconfigs, and generated credentials are ignored by git. Image tags identify the application checkout being built; use the integrated frontend commit for the final deployment. The initial local proof used the clean `milestone4` baseline. The cloud deployment integrates the React frontend from `milestone5`.

## Cloud plan and cost review

Target project: `paper2baseline` (`959795059814`). New resources:

- One zonal GKE Standard cluster, `paper2baseline-ms5` in `us-central1-a`, with one `e2-standard-4` worker, 30 GB standard boot disk, and a 20 GiB balanced persistent data disk via `standard-rwo`.
- One Artifact Registry Docker repository, `us-central1/paper2baseline` (reuse if present).
- One public frontend LoadBalancer and its dynamically allocated address. The public URL serves the course demo over HTTP; do not enter confidential documents or private credentials.
- Dedicated node, model-runtime, and GitHub-deployer service accounts. GitHub federation trusts numeric repository ID `1396323217`, owner ID `230962506`, and only `main`/`milestone5` refs.
- Enable the GKE, Compute, Artifact Registry, IAM, Cloud Resource Manager, IAM Credentials and STS APIs. Vertex AI continues using the project's existing models.

Budget estimate checked December 12, 2026: roughly **US$6–8/day before credits** for an idle, continuously running deployment, excluding model calls, internet egress, image retention and unusual usage. This is an estimate, not a cap. The worker alone is about $3.22/day at the published Iowa on-demand rate; GKE management is $2.40/day before any eligible billing-account credit. Add disks, forwarding rules and external IP charges. Verify the final resources and billing account before creation. Sources: [GKE pricing](https://cloud.google.com/kubernetes-engine/pricing), [VM pricing](https://cloud.google.com/compute/all-pricing), [network pricing](https://cloud.google.com/vpc/network-pricing), [load balancer pricing](https://cloud.google.com/load-balancing/pricing).

The GKE cluster is now running and the React application is reachable at **http://34.133.236.188**. Actual cloud evidence is in `docs/milestone5/gke-*`. The initial local evidence is retained separately. The legacy Agent 1 endpoint returned 404. The same original model version 1 / checkpoint 2 is now restored at `projects/959795059814/locations/us/endpoints/8538156390424772608`; live model calls and synthetic PDF processing have passed. Full evidence and model provenance are in the evidence README. `plan`, `render`, and `github_oidc.py` without `--execute` do not create cloud resources. Explicitly review the access/cost plan before running the creation commands below.

## First cloud deployment — operator

```bash
gcloud auth login
uv run --project infra python infra/ms5.py preflight
uv run --project infra python infra/ms5.py bootstrap --execute
export KUBECONFIG="$PWD/infra/gke.kubeconfig"
gcloud container clusters get-credentials paper2baseline-ms5 \
  --project=paper2baseline --zone=us-central1-a
gcloud auth configure-docker us-central1-docker.pkg.dev --quiet
uv run --project infra python infra/build_images.py
uv run --project infra python infra/bucket_storage.py prepare --execute
uv run --project infra python infra/ms5.py deploy \
  --context gke_paper2baseline_us-central1-a_paper2baseline-ms5
```

Bootstrap skips existing resources rather than resizing or reconfiguring them. Inspect existing resources before reuse. It stops on failed inspection instead of treating access failures as absence. It does not change the existing Cloud Run deployment. The first operator deployment initializes `approved-model` only if absent; subsequent application deployments preserve it. The ML promotion workflow owns changes to that ConfigMap and should roll out/restart `paper-processor` when promoting a new endpoint. This infrastructure does not certify the initial existing endpoint against the new performance gate.

`application-secrets` is optional for the backend's `GITHUB_TOKEN`; create it separately if private GitHub source retrieval is needed. Never pass tokens in command arguments or commit them. No Google service-account key file is needed. The current model/provider defaults come from the baseline application and must be verified by the ML owners in an actual model-assisted cloud run.

## Bucket mount setup and rollback

The operator must enable the GCS FUSE CSI addon and grant the two runtime identities managed-folder file access and bucket metadata/list access before rolling out bucket-backed pods. These operations are separate from the restricted application-only CI rollout:

```bash
uv run --project infra python infra/bucket_storage.py prepare          # print plan
uv run --project infra python infra/bucket_storage.py prepare --execute
uv run --project infra python infra/bucket_storage.py verify \
  --context gke_paper2baseline_us-central1-a_paper2baseline-ms5
```

Set `data_bucket` and `data_prefix` in `infra/config.json`; the defaults are the existing `paper2baseline-data-2026` bucket and `runtime` prefix. The helper refuses to create a missing bucket/folder. The managed sidecar performs an additional unprefixed bucket probe, so `skipCSIBucketAccessCheck` alone is not sufficient for folder-only IAM on this GKE version. Its verification reads one existing Paper Skill, compares its SHA-256 in all four pods, and tests fresh marker files in both directions through GCS and FUSE, including publication by non-empty directory rename. It deletes only its own random test prefix and markers; it never copies, rewrites or deletes existing artifacts. Workload identities still enforce folder permissions when the CSI driver's redundant upfront bucket check is skipped.

The migration's original Deployment specs and model ConfigMap are saved in the ignored operator evidence directory. Keep the old PVC until the team no longer needs rollback. Restoring the previous storage spec returns to that empty disk; it does not automatically copy newly written bucket data back. Never delete or clear the shared bucket as part of rollback.

See [Google's CSI mount guide](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/cloud-storage-fuse-csi-driver-ephemeral) and [mount tuning/semantics](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/cloud-storage-fuse-csi-driver-perf).

## Acceptance evidence and scaling

```bash
uv run --project infra python infra/ms5.py verify \
  --context gke_paper2baseline_us-central1-a_paper2baseline-ms5 \
  --out infra/evidence/gke
uv run --project infra python infra/ms5.py scale \
  --context gke_paper2baseline_us-central1-a_paper2baseline-ms5 \
  --out infra/evidence/gke
```

`verify` calls all five service health routes, lists skills through the backend API, checks invalid upload handling, writes a unique marker in the processor and reads it from all four data services, then submits a small synthetic program to the real runner API and checks its returned metrics and non-root UID. It deletes only its own marker and synthetic run. There are no paid model calls. A successful verification is infrastructure acceptance, not an end-to-end PDF-to-baseline/model-quality evaluation.

The optional cloud model-access smoke test makes two small billable prediction requests, confirms the runtime service-account identity, and records model availability. It does not judge response quality or replace the ML gate:

```bash
uv run --project infra python infra/model_smoke.py \
  --context gke_paper2baseline_us-central1-a_paper2baseline-ms5
uv run --project infra python infra/paper_smoke.py \
  --context gke_paper2baseline_us-central1-a_paper2baseline-ms5
```

`scale` issues these commands (with the explicit context added):

```bash
kubectl -n paper2baseline scale deployment/dataset-agent --replicas=1
kubectl -n paper2baseline rollout status deployment/dataset-agent --timeout=300s
kubectl -n paper2baseline scale deployment/dataset-agent --replicas=3
kubectl -n paper2baseline rollout status deployment/dataset-agent --timeout=300s
kubectl -n paper2baseline scale deployment/dataset-agent --replicas=1
kubectl -n paper2baseline rollout status deployment/dataset-agent --timeout=300s
```

It saves UTC timestamps, exact commands, desired/ready counts and pod/node names in `scaling.json` plus per-stage JSON files. It waits for terminating pods to disappear and attempts to restore the original count on error. This demonstrates replica scaling; it does not claim measured throughput improvement. Record the terminal during the real GKE run and add those actual outputs to the submission separately from the local evidence.

## GitHub credentials — handoff to Tong

The operator runs the identity tool **after** cloud/bootstrap deployment:

```bash
uv run --project infra python infra/github_oidc.py \
  --context gke_paper2baseline_us-central1-a_paper2baseline-ms5
# Review the printed IAM/RBAC policy; then apply the same plan:
uv run --project infra python infra/github_oidc.py \
  --context gke_paper2baseline_us-central1-a_paper2baseline-ms5 --execute
```

The eight non-secret variables are already configured for this project. For another setup, copy the variables printed by the script into GitHub Settings → Secrets and variables → Actions → Variables. These identifiers are not private keys. Do not create a JSON service-account key.

| Variable | Planned value |
|---|---|
| `GCP_PROJECT_ID` | `paper2baseline` |
| `GKE_CLUSTER` | `paper2baseline-ms5` |
| `GKE_ZONE` | `us-central1-a` |
| `GKE_NAMESPACE` | `paper2baseline` |
| `AR_LOCATION` | `us-central1` |
| `AR_REPOSITORY` | `paper2baseline` |
| `GCP_WIF_PROVIDER` | `projects/959795059814/locations/global/workloadIdentityPools/p2b-ms5-github/providers/github` |
| `GCP_DEPLOY_SERVICE_ACCOUNT` | `p2b-ms5-deployer@paper2baseline.iam.gserviceaccount.com` |

The deploy identity gets cluster metadata viewing, image push access on this repository, and a namespaced rollout Role. It cannot directly read Secrets, mutate nodes/volumes/identities, or change RBAC. Application deployment authority still permits changing running application code; restrict repository write access accordingly. Both local and actual GKE validation exercised a rollout while impersonating this identity and checked denied permissions. Cloud IAM and the WIF provider are configured. A real GitHub OIDC token exchange still needs verification when Tong integrates the deployment job.

The fragment is now the `deploy-gke` job in [`.github/workflows/ci.yml`](../.github/workflows/ci.yml). It needs `ci-ok` (every test, integration, deployment-tooling and image job), runs for a push to `main` or a manual run with *deploy* ticked on `main`/`milestone5`, and keeps the `push` to `main` condition; add the ML gate job to its `needs` once it exists. `deploy-job.yml.example` is kept as the reviewed original. Do not grant cloud credentials to PR tests. The `milestone5` ref is allowed for a manual rehearsal (Actions → CI → Run workflow on `milestone5` with *deploy* ticked); pushes to `milestone5` never deploy. Use `deploy --app-only` in CI so node labels, ServiceAccounts, storage, namespace and promoted models remain operator/ML-owned. The role assumes operator-created `application-config` already exists.

The `main` branch initially has only a README. The team needs to integrate/review the milestone branch into `main` before relying on a main-merge deployment. No force push or main merge is performed by these tools.

## Showcase URL and QR

```bash
kubectl --context gke_paper2baseline_us-central1-a_paper2baseline-ms5 \
  -n paper2baseline get service frontend -o wide
uv run --project infra python infra/ms5.py qr \
  --url http://ACTUAL_EXTERNAL_IP --out infra/showcase-qr.png
```

The QR tool rejects private/loopback IPs and embedded credentials, then requires HTTP 200 before writing the image and URL text. Check the resulting address from a phone on cellular data before submission. Ephemeral addresses can change if the Service is recreated; regenerate the QR then. No placeholder QR is a deployment deliverable.

For the React frontend, keep `BACKEND_URL=http://agent-backend:8000` (no trailing slash), `PORT=8501`, and the `/healthz` route, or update the manifest generator together with the frontend change. The frontend has no Google credentials and does not use `PIPELINE_TIMEOUT`. Rebuild/redeploy the integrated frontend image. Do not overwrite uncommitted UI work while synchronizing branches.

The current public endpoint is **HTTP on port 80**, not HTTPS. Only the frontend Service is public; nginx forwards `/api/*` to the backend ClusterIP. The deployed nginx config disables response buffering/caching, sets proxy read/send inactivity timeouts to 3600 seconds, and allows `200m` request bodies (200 MiB including multipart overhead). The backend emits NDJSON progress and a heartbeat after 10 seconds without an event. No HTTP Ingress is deployed. If one is added, its timeout, streaming and upload settings must support the same traffic; a run can take several minutes. See the [frontend deployment guide](../frontend/README.md#production-deployment).

`deploy-ms4.sh` is the historical Cloud Run script with pinned older images, including Streamlit. It is not used for this React/GKE deployment.

## Local rehearsal

With kind installed, keep an isolated kubeconfig and cluster:

```bash
export KUBECONFIG="$PWD/infra/local.kubeconfig"
kind create cluster --name p2b-ms5-check --kubeconfig "$KUBECONFIG"
uv run --project infra python infra/build_images.py --local
# Load all five paper2baseline-SERVICE:IMAGE_TAG images, using the config's tag:
kind load docker-image paper2baseline-frontend:IMAGE_TAG \
  paper2baseline-agent-backend:IMAGE_TAG paper2baseline-paper-processor:IMAGE_TAG \
  paper2baseline-dataset-agent:IMAGE_TAG paper2baseline-runner:IMAGE_TAG --name p2b-ms5-check
uv run --project infra python infra/ms5.py deploy --local --context kind-p2b-ms5-check
uv run --project infra python infra/ms5.py verify --local --context kind-p2b-ms5-check --out infra/evidence/local
uv run --project infra python infra/ms5.py scale --local --context kind-p2b-ms5-check --out infra/evidence/local
```

Use `kubectl --context kind-p2b-ms5-check -n paper2baseline port-forward service/frontend 8505:80` for local UI access. That localhost address is not a showcase URL. Remove only this rehearsal cluster with `kind delete cluster --name p2b-ms5-check` after collecting evidence.

## Stopping charges after the showcase

Only delete resources created for this milestone after saving the required files/evidence and obtaining team agreement. Deleting a PVC can delete its persistent disk. Deleting the cluster does not necessarily remove retained volumes, image storage, IAM bindings or unrelated resources. Inspect remaining disks, forwarding rules, external addresses and Artifact Registry images afterward. Do not delete existing Vertex AI endpoints or the project's previous Cloud Run services as part of this cleanup.

Sources for implementation: [Google's GitHub federation guide](https://docs.cloud.google.com/iam/docs/workload-identity-federation-with-deployment-pipelines), [GitHub auth action](https://github.com/google-github-actions/auth), [GKE credentials action](https://github.com/google-github-actions/get-gke-credentials), [kind quick start](https://kind.sigs.k8s.io/docs/user/quick-start/).

## Restored model serving

The historical Agent 1 endpoint `9195822673509220352` returned 404 with both operator and runtime credentials. Its model still exists: `projects/959795059814/locations/us/models/1610107235529129984@1`, checkpoint `2`, tuning job `6959540267426775040`. Serving was restored to `projects/959795059814/locations/us/endpoints/8538156390424772608`. The same model version/checkpoint is used; no training, model copy, dedicated VM or GPU was provisioned. Historical evaluation outputs retain their original endpoint identifier. This recovery does not claim a new quality score or replace the team's ML deployment gate.

`restore_summarizer.py` is an operator-only, project-specific recovery tool with model identity checks and resumable operation state in `infra/evidence/gke/summarizer-recovery.json`. It refuses a different tuning job, version or checkpoint. The restored model uses a shared managed-Gemini endpoint; [Google documents per-token prediction billing and no separate endpoint cost](https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/deploy/overview). Existing serving has already been recovered; do not create another endpoint for routine app deployments.
