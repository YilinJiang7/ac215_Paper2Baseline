# Milestone 5 — live GKE deployment and evidence

Verified December 12, 2026 (Eastern time). **The application is deployed on GKE:** [http://34.133.236.188](http://34.133.236.188). [Showcase QR](showcase-qr.png) · [URL text](showcase-qr.txt) · [Operator guide](../../infra/README.md).

## Deployment

Project `paper2baseline`, cluster `paper2baseline-ms5`, zone `us-central1-a`, namespace `paper2baseline`. One `e2-standard-4` worker runs the five services. Four data services mount the existing `gs://paper2baseline-data-2026/runtime/` prefix at `/data` through GCS FUSE CSI. The previous empty 20 GiB disk PVC is retained for rollback. The React/nginx frontend is public; the other services are ClusterIP. GKE uses Linux AMD64 images built from the integrated React application. Exact application commit, image digests and cluster configuration are recorded in the JSON evidence below.

File read/write permissions are scoped to `runtime/` for the model-runtime service account and separate runner Kubernetes identity. The managed CSI sidecar also requires bucket metadata/list permission, granted with `roles/storage.legacyBucketReader`; that role does not allow object-content access outside `runtime/`. Existing bucket files are reused without copying or overwriting them. The initial cloud checks below predate this storage change and used a PVC; the new checks are listed separately so the evidence is not confused.

### Bucket-backed deployment update

- [GCS/mount roundtrip](gke-bucket-storage.json): existing Paper Skill checksum matches in all four services; direct GCS writes are visible through `/data`, and each service's `/data` writes are readable through GCS. Non-empty directory rename/publication also passed.
- [Service/storage/runner verification](gke-bucket-verification.json): health/API routing, cross-service file reads, invalid upload and actual non-root code execution after the switch.
- [Replica scaling after the switch](gke-bucket-scaling.json), [terminal log](gke-bucket-scaling.log): dataset-agent 1 → 3 → 1 with FUSE-backed pods.
- [File access boundaries](gke-bucket-access-boundaries.json): backend and runner receive HTTP 403 when requesting an existing training object outside `runtime/`.
- [Migration summary](gke-bucket-migration.json): old PVC retained, application image versions and model ConfigMap unchanged.

The operator helper is `infra/bucket_storage.py`. The application still uses the `approved-model` ConfigMap; this update does not implement `current.json` or promote a new model.


This is a single-node deployment with pod replica scaling within that node's capacity. It does not claim node scaling, high availability, throughput improvement, or complete reproduction of a paper's results. The first local kind rehearsal remains separately labelled as local evidence.

## Initial GKE results (before the bucket switch)

| Check | Observed result | Evidence |
|---|---|---|
| Cluster/node configuration | Running GKE Standard; one worker | [gke-cluster.json](gke-cluster.json) |
| Application images | All five commit-tagged images uploaded to Artifact Registry | [gke-images.json](gke-images.json) |
| Five Deployments | All 1/1 ready | [gke-verification.json](gke-verification.json) |
| Internal HTTP routing | Five service health routes and nginx-to-backend `/api/health` returned HTTP 200 | [gke-verification.json](gke-verification.json) |
| Public access | HTML, `/healthz`, `/api/health`, `/api/skills` returned HTTP 200 from outside GCP | [gke-public-http.json](gke-public-http.json) |
| Shared filesystem | Processor-created marker readable by all four data services | [gke-verification.json](gke-verification.json) |
| Invalid upload | Real processor API returned HTTP 422 | [gke-verification.json](gke-verification.json) |
| Real runner execution | Dependency-free synthetic program succeeded and returned a non-root sandbox UID | [gke-verification.json](gke-verification.json) |
| Replica scaling | Dataset agent desired/ready 1/1 → 3/3 → 1/1 | [gke-scaling.json](gke-scaling.json), [terminal output](gke-scaling.log) |
| Runtime model access | Workload Identity used `p2b-ms5-runtime`; foundation and restored tuned endpoint both returned predictions | [gke-model-access.json](gke-model-access.json) |
| Actual Agent 1 processing | One synthetic PDF processed, structured resources returned, no missing units | [gke-paper-processing.json](gke-paper-processing.json) |
| Deploy permissions | Actual GKE application rollout succeeded under the proposed deploy identity | [gke-rbac-rollout.log](gke-rbac-rollout.log) |
| Permission boundaries | Deployment patch allowed; direct Secret/node/PVC/RBAC/promoted-model access denied | [gke-rbac-permissions.json](gke-rbac-permissions.json) |
| GitHub setup | WIF provider, deploy service account, namespace RBAC and eight repository variables configured | [non-secret variables](github-deployment-variables.json) |

Automated code checks: **18 infrastructure contract tests** and **28 existing Agent 1 tests passed**. These counts are not a coverage report for the entire application. The initial model-access and PDF smoke tests and the storage-update acceptance checks exercise real services; they do not replace the team's model-quality evaluation or full PDF-to-trained-baseline tests.

The browser automation preview was blocked by the browser client, so no live browser screenshot is claimed. Public HTTP and API responses were checked directly. Existing frontend screenshots elsewhere in the repository are not presented as new GKE browser evidence.

## Restored Agent 1 model endpoint

The historical endpoint `projects/959795059814/locations/us/endpoints/9195822673509220352` returned 404 using both runtime and operator credentials. The model and successful tuning records were still present. Recovery reused the **same original model version and final checkpoint**:

| Property | Value |
|---|---|
| Original tuning job | `projects/959795059814/locations/us/tuningJobs/6959540267426775040` |
| Model version | `projects/959795059814/locations/us/models/1610107235529129984@1` |
| Checkpoint | `2` |
| Restored serving endpoint | `projects/959795059814/locations/us/endpoints/8538156390424772608` |

No new training, model copy, dedicated machine, or GPU was provisioned. The endpoint uses shared managed-Gemini serving. [Google documents token-based prediction billing and no separate endpoint charge](https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/deploy/overview).

The runtime `approved-model` ConfigMap and the repository defaults now use the restored endpoint. Application-only CI rollouts preserve that ConfigMap. Historical evaluation JSON files retain the endpoint used when those results were measured; this recovery does not invent a new accuracy score or independently certify the team's future performance gate.

Recovery records: [initial runtime failure](gke-model-access-before-recovery.json), [operator diagnostic](gke-original-endpoint-check.json), [resumable recovery record](gke-summarizer-recovery.json), [actual deployed model identity](gke-restored-endpoint.json), and [successful runtime checks](gke-model-access.json).

[Legacy endpoint investigation](endpoint-investigation.md): prior successful calls were found, but no matching deletion/undeployment event. The cause of the old endpoint's unavailability remains unconfirmed.

## Handoff

- **Tong:** insert [the inactive deployment job fragment](../../infra/deploy-job.yml.example) after the actual unit/integration/ML-gate jobs. The identity and variables are ready. A real GitHub OIDC token exchange and automatic deployment still need verification when that workflow is integrated. The actual GKE permission test used Kubernetes impersonation, not a GitHub-issued OIDC token.
- **Ylesia:** integrate retraining triggers, new data, evaluation/threshold checks and candidate-model output; implement the application's current-model lookup after agreeing on `current.json` with Hezi. GitHub/cloud identity setup is available for workflow integration.
- **Hezi:** implement shadow testing and model upgrades, confirm quality thresholds, and consolidate the README with the deployment/frontend sections. Agree on the `current.json` location/schema and promotion behavior with Ylesia. The deployed application currently reads `approved-model`, not `current.json`; promotion/runtime integration is pending. The serving recovery reused the original evaluated weights.
- **Yilin:** the deployed build includes the React frontend from `milestone5`; retain `BACKEND_URL=http://agent-backend:8000`, port 8501 and `/healthz` in future image updates.
- **Showcase:** use the live URL/QR, record the real interface workflow, and use the GKE scaling logs as cloud evidence. The public service address can change if the Service is recreated; regenerate the QR then.

The cluster, disk, load balancer, IP and image storage continue to accrue charges until the relevant resources are removed. Save required data and evidence before cleanup. Preserve pre-existing Cloud Run services, Vertex AI models and training artifacts.

## Reproduce the checks

From the repository root, use an authenticated operator with cluster permissions:

```bash
export KUBECONFIG="$PWD/infra/gke.kubeconfig"
gcloud container clusters get-credentials paper2baseline-ms5 --project=paper2baseline --zone=us-central1-a
uv run --project infra python infra/bucket_storage.py verify --context gke_paper2baseline_us-central1-a_paper2baseline-ms5
uv run --project infra python infra/ms5.py verify --context gke_paper2baseline_us-central1-a_paper2baseline-ms5 --out infra/evidence/gke
uv run --project infra python infra/ms5.py scale --context gke_paper2baseline_us-central1-a_paper2baseline-ms5 --out infra/evidence/gke
# The following make small billable model calls:
uv run --project infra python infra/model_smoke.py --context gke_paper2baseline_us-central1-a_paper2baseline-ms5
uv run --project infra python infra/paper_smoke.py --context gke_paper2baseline_us-central1-a_paper2baseline-ms5
uv run --project infra python -m unittest discover -s infra -p 'test_*.py' -v
uv run --project agent1 --python 3.11 pytest agent1/tests -q
```

[Rendered GKE manifest](kubernetes.example.yaml) · [Resource creation plan](cloud-plan.txt). The plan is a review artifact, not an execution log.

## Earlier local rehearsal

The initial local rehearsal used application source `ea2a39f0f6c172ab9379f7bad9eb1891ad57185e`, kind v1.37.0 on Docker Desktop ARM64, with a Streamlit frontend. It preserved the user's six uncommitted frontend/e2e changes in the original checkout. That temporary kind cluster was deleted after collecting evidence.

[Local HTTP/storage/runner verification](local-verification.json) · [Local scaling](local-scaling.json) · [Local rollout](local-rbac-rollout.log) · [Local permission checks](local-rbac-permissions.json). These historical files are not GKE evidence.
