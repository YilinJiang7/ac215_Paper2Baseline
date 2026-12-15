# Legacy endpoint investigation

Investigated December 12, 2026 (Eastern time), using read-only GCP log and model metadata queries.

**The reason the old serving endpoint became unavailable is not established.** It returned 404, but no matching deletion, undeployment or expiration event was found. The available evidence does not identify a person or an automatic cleanup process responsible for its disappearance.

Target: `projects/959795059814/locations/us/endpoints/9195822673509220352`.

| Confirmed event | UTC timestamp | Eastern time | Evidence |
|---|---|---|---|
| Original deployment completed | November 9, 2026, 04:54:21 | November 8, 11:54:21 PM EST | Vertex AI Admin Activity `EndpointService.DeployModel`, completed operation |
| Last successful invocation found | December 2, 2026, 04:11:57 | December 1, 11:11:57 PM EST | Cloud Run processor log: original endpoint request returned HTTP 200 |
| Runtime diagnostic found endpoint unavailable | December 13, 2026; diagnostic started at 02:13:13 | December 12, evening | [Initial model-access check](gke-model-access-before-recovery.json), HTTP 404 |
| Operator credentials also received 404 | December 13, 2026 | December 12, evening | [Operator check](gke-original-endpoint-check.json) |

The last successful invocation and first observed failure bound an observation window; they do not determine the actual time the endpoint disappeared.

## Audit checks

- Searched 120 days of project logs for the complete endpoint ID, covering the endpoint's known lifetime.
- Searched Vertex AI deletion/undeployment events and broadened the search to lifecycle methods containing delete, undeploy, expire, cleanup or purge.
- Found the original deployment records and prior successful invocation logs, but no matching lifecycle-removal event for this endpoint.
- Other lifecycle events referenced different endpoint IDs and do not establish the cause of this endpoint's failure.
- Confirmed the project's `_Required` log bucket is active, locked and has 400-day retention. Missing evidence is therefore not explained merely by the endpoint being created a month ago. This does not guarantee that all provider-internal lifecycle actions are exposed in project audit logs. [Google's log retention documentation](https://docs.cloud.google.com/logging/docs/store-log-entries).

Reproduce the focused search without printing request payloads or principal identifiers:

```bash
gcloud logging read 'SEARCH("9195822673509220352")' \
  --project=paper2baseline --freshness=120d --limit=120 \
  --format='table(timestamp,protoPayload.methodName,protoPayload.resourceName,protoPayload.status)'
```

## Recovery and remaining question

The original model version `1610107235529129984@1`, checkpoint `2`, and successful tuning job `6959540267426775040` still existed. Serving for that same version/checkpoint was restored at endpoint `8538156390424772608`, with successful runtime prediction and synthetic PDF checks. [Recovery evidence](README.md#restored-agent-1-model-endpoint).

Recovery confirms the retained model can still serve requests; it does not establish why the old endpoint disappeared. A definitive root cause requires Google Cloud Support to inspect the provider-side lifecycle of the old endpoint. The old resource ID, timestamps above, tuning job and model version are the relevant diagnostic references. No support ticket or message has been sent.
