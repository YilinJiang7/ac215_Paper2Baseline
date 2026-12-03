# API reference and execution evidence

Requests, response fields, error codes and the MS4 result screenshot.
Commands below run from the repository root with the configured local ports.
See [setup](../README.md#4-setup-and-local-run) and [architecture](ARCHITECTURE.md).

## 8. API

`POST /pipeline/stream` accepts the same multipart input as `/pipeline` and
returns newline-delimited JSON (`application/x-ndjson`). Events are `progress`
(`stage`, `state`, `message`), `heartbeat`, and one terminal `result` or `error`.
Input errors return HTTP 400/422 before streaming; errors after the stream starts
are represented by terminal error events. The existing `/pipeline` JSON API
remains compatible. A disconnected stream stops future stages when its next
progress callback is reached; an in-flight external call may still finish.

The backend is a FastAPI service. Interactive documentation is generated from the code at `/docs` (Swagger UI) and `/openapi.json`, locally at http://localhost:8000/docs and on Cloud Run at https://backend-62fjn5gcrq-uc.a.run.app/docs. The paper processor, the code runner and the dataset agent are FastAPI services too, with the same pages on their own ports.

![Swagger UI of the agent backend](images/api-docs.png)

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
| `POST` | `/datasets`                    | dataset agent `:8003` | Agent 4: prepare a dataset for a run, see [dataset_agent/README.md](../dataset_agent/README.md)                                       |
| `POST` | `/executions`                  | `runner` `:8002`      | Agent 4: start an execution; status, result and logs are read with `GET /executions/...`, see [runner/README.md](../runner/README.md) |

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

The same pipeline can be run from the deployed web UI at
https://frontend-62fjn5gcrq-uc.a.run.app. The frontend normally uses
`/pipeline/stream` for live progress; both endpoints return the same final
pipeline result structure.

Response (`200`) fields:

| Field | Shape / meaning |
|---|---|
| `experiment_purpose` | Submitted experiment description (string) |
| `papers` | Array of processed Paper Skill manifests |
| `purpose_matches` | Array of relevance decisions and explanations |
| `selected_paper_ids` | Array of paper IDs sent to Agent 3 |
| `code_result` | Repository recommendation or generated bundle; `null` if no paper is selected |
| `code_result.validation` | For generated code with Agent 4 configured: dataset card, up to two execution attempts and final status |

`decision` is one of `relevant`, `partially_relevant`, `not_relevant`; the first
two go on to Agent 3. `code_result.mode` is `existing_repository` (with
`repository_search.repositories`) or `generated_codebase`.
`code_result.generated` identifies the latest bundle with a returned execution
result. An existing repository is recommended without being executed.

**Milestone 4 example — actual local browser run.** The Run & evaluation tab
below shows an AdOGD small-scale logistic-regression experiment from the real
five-service Compose stack. Run `eb7f5a624f05` completed in 6 min 13 s, with one
successful execution and evaluation `ok`. Test accuracy was **76.6%**. The
program's training-majority predictor scored **49.4%** on the test set; the
Evaluator's test-majority reference was **50.6%**. The synthetic data makes this
`not_comparable` to the paper's original benchmark results. No execution-driven
repair was needed in this run.

![Milestone 4 frontend: execution status, dataset, computed metrics and evaluation](images/local-compose-result.jpg)

See the [local browser validation report](LOCAL_COMPOSE_VALIDATION.md),
[experiment input](validation/local-compose/experiment.json), and
[saved generation, dataset, execution and evaluation records](validation/local-compose/result.json).
The saved records were exported from the local shared volume; they are an
evidence bundle, not the raw `/pipeline` HTTP response.
The earlier [Milestone 3 response](sample_pipeline_response.json) remains
available as historical evidence and predates Agent 4 validation.

Download the generated code:

```bash
# Replace RUN_ID with code_result.generated.run_id from your own response.
RUN_ID=eb7f5a624f05
curl -sS --fail "http://localhost:8000/generated/$RUN_ID/download" -o generated.zip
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

The Milestone 4 example above took 6 min 13 s end to end. Timing, dataset details
and the distinction between the two baseline values are documented in the
[local validation report](LOCAL_COMPOSE_VALIDATION.md). The earlier
[Milestone 3 log](sample_run_ms3.log) is retained as historical evidence.

### `POST /evaluations`

Request: JSON with `run_id` and optionally `execution_id`. Without `execution_id` the newest execution of the run is evaluated.

```bash
curl -sS -X POST http://localhost:8000/evaluations \
  -H "Content-Type: application/json" \
  -d '{"run_id": "2aa20574c5b8"}'
```

Response (`200`): the evaluation report shown in [the evaluation contract](AGENT_WORKFLOWS.md#63-evaluation). The fields a caller needs are `verdict` (`ok`, `suspicious`, `failed`, `inconclusive`), `needs_repair`, `reason` and `suggestions`. The report is also stored under `evaluations/`; calling the endpoint again evaluates again and replaces it.

| Code  | When                                                                               |
| ----- | ---------------------------------------------------------------------------------- |
| `404` | Unknown run or execution                                                           |
| `409` | The execution has not finished yet                                                 |
| `422` | `run_id` or `execution_id` with characters other than letters, digits, `_` and `-` |
| `500` | The model call failed                                                              |
