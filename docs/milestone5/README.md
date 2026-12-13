# Milestone 5 deployment evidence

Status recorded December 12, 2026 (Eastern time): infrastructure implementation and local Kubernetes rehearsal are complete. **GKE provisioning, cloud IAM/GitHub OIDC setup, public URL/QR, and an actual GitHub cloud deployment run remain pending.** The GKE API was not enabled when the project console was inspected. No cloud resources or IAM bindings were created during this rehearsal.

## Actual local results

Application source: `ea2a39f0f6c172ab9379f7bad9eb1891ad57185e` (`milestone4` baseline). Five images were built from the clean isolated checkout. The user's existing uncommitted frontend edits were preserved in the original checkout and are not included in these images. The final cloud deployment must build the integrated frontend commit.

Environment: isolated kind cluster `p2b-ms5-check`, Kubernetes v1.37.0 on Docker Desktop (Linux ARM64). GKE builds explicitly target Linux AMD64. This local environment cannot prove cloud IAM, external load-balancer access or Vertex AI authorization.

| Acceptance check | Observed result | Evidence |
|---|---|---|
| Five Deployments | All 1/1 ready | [local-verification.json](local-verification.json) |
| Actual frontend/backend/processor/dataset/runner health routes | HTTP 200 from all five | [local-verification.json](local-verification.json) |
| Backend `/skills` | Real API returned an empty initial list | [local-verification.json](local-verification.json) |
| Invalid processor upload | HTTP 422 | [local-verification.json](local-verification.json) |
| Shared filesystem | Processor-created marker readable by all four data services | [local-verification.json](local-verification.json) |
| Runner sandbox/API | Synthetic program succeeded and returned `smoke_passed=1`, non-root `sandbox_uid` | [local-verification.json](local-verification.json) |
| Replica scaling | `dataset-agent`: desired/ready 1/1 → 3/3 → 1/1, all pods on one node | [local-scaling.json](local-scaling.json) |
| Namespaced CI rollout | Actual application rollout succeeded while impersonating the proposed deploy identity | [local-rbac-rollout.log](local-rbac-rollout.log) |
| CI permission boundaries | Deployment patch allowed; direct Secret, node, PVC, RBAC and promoted-model access denied | [local-rbac-permissions.json](local-rbac-permissions.json) |
| Infrastructure contracts | 12 unittest cases passed | Run the command below |

These results establish infrastructure routing, data handoffs, replica changes and synthetic execution. They do not establish a complete PDF-to-baseline run, model accuracy, a retraining gate, API/backend 70% coverage, cloud deployment success or throughput improvement.

```bash
uv sync --project infra --frozen
uv run --project infra python -m unittest discover -s infra -p 'test_*.py' -v
```

## Review and remaining cloud work

- [Implementation and operator instructions](../../infra/README.md)
- [Exact proposed cloud creation commands](cloud-plan.txt) — contains no secrets; not an execution log
- [Rendered Kubernetes example](kubernetes.example.yaml) — review snapshot, not proof that cloud images were pushed
- [Tong's deployment job fragment](../../infra/deploy-job.yml.example) — inactive until incorporated into passing CI

Next steps: review/approve the cost and access plan, authenticate the cloud operator, provision GKE and IAM, build/push AMD64 images, deploy the integrated frontend/application, repeat `verify` and `scale` against the explicit GKE context, and record the actual public URL/QR. Then validate OIDC and deployment in GitHub Actions after Tong connects the job behind the tests and ML gate. Keep the local evidence labelled separately from the GKE results.
