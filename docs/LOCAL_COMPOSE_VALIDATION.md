# Local Compose validation — Milestone 4

> This is the Milestone 4 record. It was made with the Streamlit frontend, which
> Milestone 5 replaced with the React frontend in `frontend/`. The backend services,
> their APIs and the saved JSON evidence are unchanged.

This record distinguishes the local application stack from the earlier Cloud Run
experiments. All five application services run in Docker Desktop on this laptop;
model inference still uses the project's configured Vertex AI models, including
the tuned Agent 1 summarizer. No Cloud Run application URL is used by this stack.

## Startup and local URLs

After one-time ADC authorization and creating the ignored `.env` file:

```bash
docker compose up --build -d --wait
```

The default host ports are documented in the [local setup guide](LOCAL_SETUP.md). For this validation, `.env`
sets the following ports to preserve other applications already using port 8000
and the previous standalone Streamlit server:

| Component | Local address |
|---|---|
| Frontend | http://127.0.0.1:8502/ |
| Backend API / Swagger | http://127.0.0.1:8800/docs |
| Paper Processor / Swagger | http://127.0.0.1:8801/docs |
| Dataset Agent | `http://dataset-agent:8003` inside Compose |
| Runner | `http://runner:8002` inside Compose |

## Readiness and routing

The startup command completed successfully. All five services reported `healthy`.
The frontend, backend and processor host health endpoints returned HTTP 200;
backend calls to processor, dataset and runner health endpoints also succeeded.
The saved [health and routing record](validation/local-compose/health.json) contains
service state, selected host URLs and internal routes without credentials.

The frontend's actual `BACKEND_URL` is `http://agent-backend:8000`. The backend's
actual service URLs are `http://paper-processor:8001`, `http://dataset-agent:8003`
and `http://runner:8002`. Cloud Run ID-token mode is disabled locally.

The Runner was checked directly: no ADC mount, no
`GOOGLE_APPLICATION_CREDENTIALS` environment variable, no `GITHUB_TOKEN`, and
`RUNNER_SANDBOX_USER=sandbox`. ADC is mounted read-only only in processor, backend
and Dataset Agent. The credential file and local `.env` are not repository assets.

## Browser end-to-end run

The AdOGD paper (`arXiv:2608.03546`) was uploaded through the local Streamlit
frontend, with a CPU NumPy logistic-regression experiment using `P2B_DATA_DIR`,
four numeric columns and a binary label, seed 42 and 500 iterations. Generate
was clicked in the browser. This is a real model-assisted run, not a fixture or
an API-only simulation.

End-to-end result: **passed**, December 1, 2026 (EST), with a browser-reported
elapsed time of **6 minutes 13 seconds**. Paper processing, purpose matching,
generation/review, dataset preparation, execution and evaluation all completed
through the local containers. A malformed model response recovered through the
bounded JSON retry; one Writer revision followed Reviewer feedback. There was
one execution and no execution-driven repair (`needs_repair: false`).

| Record | Observed result |
|---|---|
| Paper ID | `76956e5107a5` |
| Code run | `eb7f5a624f05` |
| Dataset | `20261202T043732-5fa03f`, mode `synthetic` |
| Files | `train.csv` and `test.csv`, 500 rows each |
| Columns | `x1`, `x2`, `x3`, `x4`, `label` |
| Execution | `20261202T043732-833313`, `succeeded` |
| Entry command | `python main.py` |
| Evaluation | `ok`; `needs_repair: false`; `not_comparable` |
| AdOGD loss | `0.688229` → `0.470476` |
| AdOGD / GD test accuracy | `0.766` / `0.766` |
| Program baseline accuracy | `0.494` |
| Evaluator test-majority reference | `0.506` |
| Program-reported compute runtime | `0.1069` seconds; excludes model calls and installation |

The two baseline values have different definitions: the generated program chooses
the majority class from training labels (class 0, 261/500) and predicts it on the
test set (247/500 = 49.4%). The evaluator's reference uses the test set's own
majority count (class 1, 253/500 = 50.6%). Both are preserved in the evidence.

The [experiment input and PDF checksum](validation/local-compose/experiment.json)
and [actual generation, dataset, execution and evaluation records](validation/local-compose/result.json)
are saved alongside the health record. These records were exported from the
local shared volume after the browser showed the final result.

![Completed local execution and evaluation](images/local-compose-result.jpg)

![Local browser run in progress](images/local-compose-progress.jpg)

## Scope

The local smoke checks verify readiness and routing. The browser run checks the
real five-service user flow. This manual acceptance evidence does not replace
the team's planned automated browser E2E suite in CI. Synthetic validation data
cannot establish reproduction of the original paper's benchmark results. This
successful run did not exercise the execution-driven repair branch; it does not
claim browser acceptance coverage for every failure or repair path.
