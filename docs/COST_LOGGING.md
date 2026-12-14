# Model token usage and cost logging

Every model call made by Agent 1 (paper processor), the backend (Agents 2 and 3,
result evaluation) and the dataset agent writes one JSON line to the container's
stderr. GKE sends it to Cloud Logging as `jsonPayload`, so no extra logging
service is needed. The code is at the end of each service's `llm.py`
([Agent 1](../agent1/src/agent1/llm.py), [backend](../backend/src/llm.py),
[dataset agent](../dataset_agent/src/llm.py)); the three copies are identical.

## Fields

| Field | Meaning |
|---|---|
| `event` | Always `llm_call` |
| `component`, `model`, `location` | Service, model or tuned endpoint, and Vertex AI location |
| `input_tokens`, `cached_tokens` | Prompt tokens from the response's `usage_metadata`; `input_tokens` includes the cached ones |
| `output_tokens`, `thinking_tokens` | Answer and thinking tokens; both are billed at the output price |
| `cost_usd` | Estimated cost; `null` when the model has no price in the table |
| `status` | `ok`, or `invalid_response` when the answer could not be parsed (still billed) |
| `latency_ms`, `attempt` | Call time; `attempt` is the backend's format-retry number |
| `paper_id`, `schema` | Agent 1 only: the paper, and the step (`TagResponse`, `OutlineResponse`, `RepairResponse`, `UnitOutput`, `PaperMetadata`) |

A real line from Agent 1 (one unit summary; the `message` field is left out):

```json
{"severity": "INFO", "event": "llm_call", "component": "agent1", "model": "projects/959795059814/locations/us/endpoints/8538156390424772608", "location": "us", "status": "ok", "input_tokens": 1796, "cached_tokens": 0, "output_tokens": 418, "thinking_tokens": 0, "cost_usd": 0.00261327, "latency_ms": 2911, "paper_id": "2006.14372v1", "schema": "UnitOutput"}
```

## Prices

Model APIs return token counts, not prices, so `cost_usd` = tokens × the
[Vertex AI list price](https://cloud.google.com/model-garden/pricing),
checked December 14, 2026 (USD per 1M tokens, global endpoint):

| Model | Input | Cached input | Output and thinking |
|---|---|---|---|
| `gemini-3.8-flash` (introductory price until December 31, 2026) | 0.75 | 0.075 | 3.75 |
| `gemini-3.5-flash-lite` | 0.30 | 0.03 | 2.50 |
| Tuned endpoints (tuned 3.5 Flash-Lite in `us`: 1.5 × the regional base price) | 0.495 | 0.0495 | 4.125 |

Base models on a regional endpoint cost 10% more. Override any price without a
rebuild by setting `LLM_PRICES_JSON` on a Deployment, for example when Gemini 3.8
Flash moves to its standard price on January 1, 2027:

```bash
LLM_PRICES_JSON='{"gemini-3.8-flash": {"input": 1.5, "cached": 0.15, "output": 7.5}}'
```

The tuned-endpoint price is the least certain. Billing → Reports, grouped by
SKU, shows the actual charges (with up to a day's delay).

## Reading the logs

```bash
# All model calls in the last day
gcloud logging read 'jsonPayload.event="llm_call"' --project=paper2baseline --freshness=1d
# One paper's Agent 1 calls
gcloud logging read 'jsonPayload.event="llm_call" AND jsonPayload.paper_id="2006.14372v1"' \
  --project=paper2baseline
# Directly from a pod
kubectl -n paper2baseline logs deployment/paper-processor | grep '"llm_call"'
```

In Logs Explorer, use the same filter. A log-based metric on
`jsonPayload.cost_usd` charts the cost over time.

## Measured costs (December 14, 2026)

| Run | Calls | Input tokens | Output tokens | Est. cost |
|---|---|---|---|---|
| Agent 1 on `2006.14372v1` (21 pages): tags, 11 unit summaries on the tuned endpoint, metadata | 13 | 26,543 | 6,053 + 138 thinking | $0.038 |
| One backend call with a minimal prompt | 1 | 13 | 5 + 43 thinking | $0.00019 |
| One dataset-agent call with a minimal prompt | 1 | 13 | 5 + 36 thinking | $0.00016 |
| Full run on a new paper (typical), from 30 days of earlier backend and dataset-agent logs plus the Agent 1 run | ≈ 25 | ≈ 70,000 | ≈ 18,500 | ≈ $0.11 |
| Full run on a new paper (many code-generation rounds) | ≈ 50 | ≈ 140,000 | ≈ 34,000 | ≈ $0.23 |

The full-run figure excludes thinking tokens, which earlier log lines did not
record, so the actual cost is somewhat higher. Agent 1 runs once per paper; a
cached paper skips it.
