# Testing

This document describes how Paper2Baseline is tested: which tools are used, which kinds of tests exist, how to run them locally and how the same checks run in continuous integration (CI). Every command below runs from the repository root unless it starts with `cd`.

## 1. Principles

- **No test calls a model or a cloud service.** LLM answers, the GitHub API and Vertex AI are replaced by fakes, so the suites are free, offline and give the same result every time. No credentials are needed, locally or in CI.
- **We test our own code around the model:** what goes into a prompt, and what happens when an answer is wrong, incomplete or unsafe.
- **Each tested component has its own environment.** Its `pyproject.toml`, committed `uv.lock` and `tests/` folder keep dependencies and tests separate.
- **Cheap checks run first.** CI runs lint, then tests, then image builds and smoke tests, and stops early when an earlier step fails.
- **Nothing is deployed unless everything passed.** The deploy job runs only after the CI result is green, and only for a merge to `main` (section 6).

## 2. Tools

| Tool | Used for |
|---|---|
| [pytest](https://docs.pytest.org/) | Test runner for the six Python service/library suites |
| [Vitest](https://vitest.dev/) | Frontend unit tests: progress events, outcome and step details, stream reader, Recent list |
| [Playwright](https://playwright.dev/python/) (Chromium) | Browser end-to-end tests: a real browser clicks through the real frontend |
| `pytest-cov` (coverage.py) | Coverage measurement and the coverage gate |
| FastAPI `TestClient` (on `httpx`) | HTTP-level tests of the APIs without starting a server |
| pytest `monkeypatch`, `tmp_path` and fixtures | Replacing the model, GitHub and the data folder; one temporary `DATA_ROOT` per test |
| [ruff](https://docs.astral.sh/ruff/) | Lint (configuration in [`ruff.toml`](../ruff.toml)) |
| [uv](https://docs.astral.sh/uv/) | Creates each component's environment from `uv.lock` |
| Docker | Builds the service images and runs them for the smoke test |
| [`scripts/untested_report.py`](../scripts/untested_report.py) | Turns `coverage.xml` into the list of untested functions and modules ([UNTESTED.md](UNTESTED.md)) |
| GitHub Actions | Runs all of the above on every push and pull request ([`.github/workflows/ci.yml`](../.github/workflows/ci.yml)) |

## 3. Kinds of tests

| Level | What it checks | Where |
|---|---|---|
| Unit | One function or one guard on its own: resource names the model made up are dropped, an invalid decision falls back, unsafe file paths are rejected, metrics are flattened | `backend/tests/test_purpose_agent.py`, `test_code_agent.py`, `test_llm.py`; `agent1/tests/`; `finetune/tests/`; `runner/tests/test_spec.py` and others |
| API integration | A request through one service's HTTP API with the code behind it running against files on disk: status codes, the ZIP download, the evaluation endpoint | `backend/tests/test_api.py`, `test_api_errors.py`, `test_result_evaluator.py`; `paper_processor/tests/`; `runner/tests/test_api.py`; `dataset_agent/tests/test_api.py` |
| Service integration | The backend's `/pipeline` calls the **real** Dataset Agent and Code Runner over HTTP; all three share one data folder and the Runner executes the generated program. Only model calls are scripted | `backend/tests/test_integration_agent4.py` (CI job "Integration") |
| Frontend unit | Progress events to step states, outcome wording (execution success never implies evaluation approval), step details, the NDJSON stream reader with fallback and no-retry rules, the Recent list | `frontend/src/pipeline.test.js`, `api.test.js`, `history.test.js` |
| Browser end-to-end | A headless Chromium uses the real React frontend (its production build) like a user: inputs, upload, outcome, step details, ZIP download, error display, fallback, reset and Recent. The backend is a stub with fixed answers | `e2e/test_user_flows.py`, stub in `e2e/stub_backend.py` |
| Smoke | Each service image starts and answers its health endpoint | CI job "Build and smoke test" (section 6) |
| Manual browser acceptance | PDF upload through the real frontend, local five-service pipeline, metrics and evaluation | [Local Compose validation](LOCAL_COMPOSE_VALIDATION.md), including screenshots and actual JSON records |

Some tests deliberately run real code instead of fakes: the runner tests start real child processes for small hand-written programs (they need `uv` installed and are skipped otherwise), and the Agent 4 evaluation tests use real `result.json` files written by the runner (see `backend/tests/fixtures/agent4/README.md`).

The browser tests replace the backend with a stub, so they check the user flow
and the frontend-backend contract, not the services behind the backend. The
service integration tests cover the backend, Dataset Agent and Runner together;
all five services with real models are checked by hand (see section 8).

### Service integration tests

`backend/tests/test_integration_agent4.py` starts the Dataset Agent and the Code
Runner as real uvicorn servers, each in its own environment, on free ports, with
the same temporary `DATA_ROOT` as the backend. The backend's `/pipeline` then
calls them over real HTTP, exactly as in Compose and on GKE. Agent 1 is skipped by
answering the processor's `/process` call; Agents 2 and 3, the evaluator and the
Dataset Agent's model use scripted answers (`backend/tests/serve_dataset_agent.py`
starts the real Dataset Agent app with its model replaced).

| Test | Checked |
|---|---|
| `test_generated_code_runs_on_prepared_data_and_is_evaluated` | The Dataset Agent writes `train.csv`/`test.csv` with the requested columns; the Runner runs the generated program on that data in a child process and records its real accuracy; the evaluator reads the Runner's files and asks the model once with the real metrics; every record is on the shared volume |
| `test_failed_run_is_repaired_once_and_reuses_the_dataset` | A program that reads a missing column fails with a real `KeyError`; the evaluator marks it failed by rules (no model call); Agent 3's repair runs as a new run on the **same** dataset and succeeds |

They run only with `P2B_INTEGRATION=1`, so the normal backend suite skips them.

### Browser end-to-end flows

| Test | User action | Checked |
|---|---|---|
| `test_build_is_disabled_until_goal_and_paper_are_given` | Types a goal, uploads a PDF, then clears the goal to spaces | "Build baseline" is enabled only with both inputs; nothing is sent |
| `test_successful_run_shows_result_step_details_and_downloads_code` | Uploads two PDFs and runs the pipeline | "Your baseline is ready" with the sandbox status and the not-a-reproduction note; both files and the goal reach `/pipeline/stream`; all six steps open the stub's papers, relevance, code, dataset, run and evaluation; the downloaded ZIP is valid |
| `test_backend_error_is_shown_without_a_result` | Runs while the backend sends an error event | "The run stopped" with the server's message and the step it stopped at; no download; the request is not retried; goal and paper are kept |
| `test_older_backend_without_streaming_falls_back_to_pipeline` | Runs against a backend without `/pipeline/stream` (404) | The frontend falls back to `POST /pipeline` and shows the result |
| `test_start_a_new_baseline_clears_inputs_and_result` | Clicks "Start a new baseline" after a run | Goal, uploaded files and result are cleared; the button is disabled again |
| `test_recent_reopens_a_finished_baseline_after_a_reload` | Finishes a run, reloads the page, opens Recent | The saved baseline is listed, reopens with its step details and goal, and leaving it gives an empty form |

The stub chooses the scenario from a marker in the purpose text (`[fail]`,
`[legacy]`, otherwise success) and records every upload at
`GET /_stub/requests`, so a test can check what the browser actually sent.

## 4. Test suites

Test counts and coverage change with the code. The CI run for the submitted
commit is the source of current results: job summaries contain coverage tables,
and artifacts contain JUnit counts and `coverage.xml`.

| Component | Coverage gate | What the tests cover |
|---|---:|---|
| `backend/` | 70% | Pipeline and streaming events (including heartbeats and hidden internal errors), several uploaded papers, Agent 3 failure, recommended repositories skipping Agent 4, ZIP download and path traversal, the routes in `/openapi.json`, Agent 2 guards, Agent 3 writer/reviewer and repair, GitHub search, both model providers, data loader, JSON recovery, service authentication, evaluation rules and API |
| `paper_processor/` | 70% | `/process` with a fake Agent 1: caching by `pipeline_version`, rebuilding a corrupt cached manifest, file layout, 400 (not a PDF, empty, unparsable, scanned) and 502 (Agent 1 error, no resources) handling, `/health` |
| `runner/` | 70% | Run specification, sandboxed execution, timeouts, logs, result store, API and command line |
| `dataset_agent/` | 70% | Dataset requirement, resolving and preparing data, synthetic data, API and command line |
| `agent1/` | Report only | Outline and unit cutting, merge, metadata, a full run with a fake model |
| `finetune/` | Report only | Pipeline steps, evaluation harness, judge, test-set loader |
| `frontend/` | No coverage gate | Vitest unit tests of progress, outcome, step details, stream reading and the Recent list |
| `e2e/` | No coverage gate | Browser user flows on the real frontend against a backend stub (section 3) |
| `infra/` | No coverage gate | Deployment tooling: manifests, storage, identity boundaries, health checks during rollout (`unittest`, kubectl and gcloud faked) |

The 70% gate, required by Milestone 5, applies to the API and backend services;
their measured coverage is 94–100%. `agent1` is a library and `finetune` contains
scripts that run against cloud services, so coverage is reported but not gated.
Every function and module that no test runs is listed, with the reason, in
[UNTESTED.md](UNTESTED.md). Frontend regressions are a separate blocking CI job.
`pipeline/` and `finetune_data/` have no dedicated test suites; some pipeline-step
functions are exercised by `finetune/tests/test_pipeline_steps.py`.

## 5. Running the tests locally

Requirements: [uv](https://docs.astral.sh/uv/getting-started/installation/). uv downloads Python 3.11 itself if it is missing. Docker is only needed for the smoke test.

### One component

```bash
cd backend && uv sync && uv run pytest -q
```

The components are `backend`, `paper_processor`, `runner`, `dataset_agent`, `agent1` and `finetune`. `uv sync` installs the exact versions in `uv.lock`, including the test tools.

### Everything

```bash
for c in backend paper_processor runner dataset_agent agent1 finetune; do
  (cd "$c" && uv sync --frozen --group dev && uv run pytest -q) || break
done
(cd frontend && npm ci && npm test)
```

Frontend tests use Vitest on Node 22, not the pytest loop above. They do not
start a real browser or call the live model.

### Service integration tests

```bash
(cd dataset_agent && uv sync --frozen) && (cd runner && uv sync --frozen)
cd backend && P2B_INTEGRATION=1 uv run pytest tests/test_integration_agent4.py -v
```

The tests start and stop both servers themselves; nothing else needs to run, and
no credentials are used.

### Deployment tooling tests

```bash
uv run --project infra --frozen python -m unittest discover -s infra -p 'test_*.py' -v
```

### Browser end-to-end tests

```bash
(cd frontend && npm ci)
cd e2e && uv sync --frozen
uv run playwright install chromium     # once; add --with-deps on a fresh Linux machine
uv run pytest -v
```

The tests build the frontend, then start the backend stub (port 8765) and the built
site from `frontend/` with `vite preview` (port 8599, forwarding `/api/*` to the stub)
themselves and stop them at the end; nothing else needs to run.
Set `E2E_STUB_PORT` or `E2E_FRONTEND_PORT` if a port is taken, and
`E2E_HEADED=1` to watch the browser. A screenshot of the final page of every
test and both server logs are written to `e2e/artifacts/`; a failed test's
screenshot ends in `-FAILED.png`.

### With coverage

This is the command CI runs, with the coverage target and gate of the component (see the table above):

```bash
cd backend && uv run --with pytest-cov pytest -q \
  --cov=src --cov-report=term-missing --cov-report=xml --cov-fail-under=70
```

- `term-missing` prints the line numbers that no test reaches.
- `coverage.xml` is written for tools that read it; `coverage.xml`, `junit.xml` and `.coverage` are ignored by git.
- For `agent1` use `--cov=src/agent1`.
- The command exits with an error when the total is below the gate.
- `python3 ../scripts/untested_report.py coverage.xml` prints the untested functions by name.

### One test or one file

```bash
cd backend
uv run pytest tests/test_api.py -q
uv run pytest tests/test_api.py::test_pipeline_requires_purpose -q
uv run pytest -k evaluator -q          # tests whose name contains "evaluator"
```

### Lint

```bash
uvx ruff@0.17.6 check .
```

The rules are in `ruff.toml`: syntax errors, undefined names, unused imports and unused variables. Style rules such as line length and import order are not enforced.

### Smoke test

The smoke test starts the image that was just built and checks its health endpoint. For the backend:

```bash
docker build -t paper2baseline-backend:ci backend
docker run -d --name smoke -p 8000:8000 paper2baseline-backend:ci
curl --fail http://localhost:8000/health        # {"status":"ok"}
docker rm -f smoke
```

| Service | Build command | Port | Health endpoint |
|---|---|---:|---|
| backend | `docker build -t paper2baseline-backend:ci backend` | 8000 | `/health` |
| paper-processor | `docker build -f paper_processor/Dockerfile -t paper2baseline-paper-processor:ci .` | 8001 | `/health` |
| runner | `docker build -t paper2baseline-runner:ci runner` | 8002 | `/health` |
| dataset-agent | `docker build -t paper2baseline-dataset-agent:ci dataset_agent` | 8003 | `/health` |
| frontend | `docker build -t paper2baseline-frontend:ci frontend` | 8501 | `/healthz` (start it with `-e BACKEND_URL=http://127.0.0.1:8000`: nginx needs a backend address it can resolve at startup) |

The paper-processor image is built from the repository root because it also copies `agent1/`. The services do not need credentials to start, because model clients are created when a request arrives.

## 6. Continuous integration

[`.github/workflows/ci.yml`](../.github/workflows/ci.yml) runs on every push to `milestone4`, `milestone5` or `main`, on every pull request, and on demand from the Actions tab ("Run workflow"). A newer run on the same branch cancels the older one, except on `main` and for manual runs, which may be deploying. The test jobs need no secrets and only have read access to the repository.

```text
lint -> test (6 components) -> build and smoke test (5 images) -> CI result -> deploy to GKE
     -> frontend unit tests and build -----------------------> CI result      (push to main only)
     -> browser end-to-end ----------------------------------> CI result
     -> integration (backend + dataset agent + runner) ------> CI result
     -> deployment tooling tests ----------------------------> CI result
```

| Job | What it does | Fails when |
|---|---|---|
| Lint | `ruff check .` over the whole repository | A syntax error, undefined name, unused import or unused variable |
| Test (per component) | `uv sync --frozen` (exactly the versions in `uv.lock`), then pytest with coverage on Python 3.11; publishes the coverage table and the list of untested functions | A test fails, a package cannot be installed, or coverage is below the gate (70% for the four services) |
| Frontend unit tests and build | `npm ci`, `npm test` (Vitest), then `npm run build` | A logic assertion fails, `package-lock.json` does not match `package.json`, or the site does not build |
| Browser end-to-end | Installs Chromium, starts the backend stub and the frontend, runs `e2e/` with Playwright | A user flow fails: wrong page content, request contract, download or error display |
| Integration | Starts the real Dataset Agent and Code Runner servers and runs `backend/tests/test_integration_agent4.py` | The services disagree on a request, response or shared file, or the generated program does not run on the prepared data |
| Deployment tooling tests | `unittest` of `infra/` | A manifest, permission boundary or rollout check changed unexpectedly |
| Build and smoke test (per image) | Builds the Docker image, starts it, and checks its health endpoint for up to 60 seconds | The image does not build, the container stops, or the health endpoint does not answer |
| CI result | One status that is green only when all jobs above succeeded | Any job failed or was skipped |
| Deploy to GKE | Only after CI result, for a push to `main` (a merge) or a manual run with "deploy" ticked on `main`/`milestone5`: signs in with GitHub OIDC through Workload Identity Federation (no key), builds and pushes the five images tagged with the commit SHA, then `infra/ms5.py deploy --app-only` and waits for every rollout | Authentication, the image push or a rollout fails. A failed rollout leaves the old pods serving until new pods are ready |

Where to find results of a run (GitHub, Actions tab):

- The pass or fail mark of each job is shown on the run page.
- The **coverage table** of each component is on the job's summary.
- `coverage.xml` and `junit.xml` of each component are attached to the run as artifacts (`test-results-<component>`).
- When a smoke test fails, the container log is printed in the job output.
- Browser test screenshots, the stub and frontend logs and `junit.xml` are in the `e2e-artifacts` artifact.
- The **untested functions** of each component are listed below its coverage table.
- A deployment's commit, cluster and the resulting Deployments are in the "Deploy to GKE" job summary.

To reproduce a failing job, run the matching command from section 5 locally. CI uses the same commands, the same `uv.lock` files and Python 3.11.

## 7. Writing new tests

- Put tests in the `tests/` folder of the component, in a file named `test_*.py`.
- Name a test after the behavior it checks, for example `test_pipeline_requires_purpose`: the name says what is checked and what is expected.
- Never call a real model, GitHub or Google Cloud. Use the fakes in the component's `conftest.py` (for example `FakeLLM` in `backend/tests/conftest.py`) and pytest's `monkeypatch`.
- Use the `data_root` fixture (or `tmp_path`) for files, so tests do not share state and never write to `/data`.
- For every new function or endpoint, add at least one normal case and one error case.
- When you change behavior, update the tests that describe the old behavior.
- When you change dependencies in a `pyproject.toml`, run `uv lock` and commit the new `uv.lock`; CI installs with `--frozen`.
- A new component needs a row in the `test` matrix and in the `build` matrix of `ci.yml`.

## 8. Known gaps

- **The browser tests use a backend stub.** They drive the real frontend in a real browser, but not the backend, processor, dataset agent or runner behind it. A browser run across all five services is done by hand (next point).
- **No dedicated suites for `pipeline/` or `finetune_data/`.** Some pipeline-step behavior is covered under `finetune/tests/`.
- **Full-stack verification with real models is manual.** The [local browser acceptance run](LOCAL_COMPOSE_VALIDATION.md) exercised all five services. The service integration tests cover the backend, Dataset Agent and Runner together, but not the paper processor (Agent 1) or the frontend with a real backend, and they script every model answer.
- **Untested functions** are listed with reasons in [UNTESTED.md](UNTESTED.md).
- **External provider behavior is faked.** File-level coverage and untested lines are listed in each CI report; a coverage percentage does not validate real GitHub or model-provider behavior.
- **Coverage is line coverage**; branch coverage is not measured.
- **No real model, GitHub or Vertex AI call is made in CI.** Whether the real services work together is checked by hand on a real run.

## 9. Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `uv sync --frozen` fails, or a module is missing in CI | `pyproject.toml` was changed without updating `uv.lock`; `--frozen` installs only what the lock lists. Run `uv lock` and commit it |
| An integration test fails | The test output includes both servers' logs. Reproduce with the commands in section 5 |
| Deploy to GKE fails at authentication | The run is not a push to `main` or a manual run on `main`/`milestone5` (the identity pool accepts only those refs), or a repository variable is missing ([variables](milestone5/github-deployment-variables.json)) |
| `PermissionError: '/data'` when starting a service on your machine | The services create their folders under `DATA_ROOT`, which defaults to `/data`. Set it, for example `DATA_ROOT=/tmp/p2b uv run uvicorn src.main:app --port 8000` |
| Runner tests are skipped | `uv` is not installed or not on the path |
| Coverage fails the gate only in CI | CI runs Python 3.11; run `uv run --python 3.11 ...` locally to match |
| A browser test fails | Download `e2e-artifacts` from the run: the `-FAILED.png` screenshot shows the page at the failure and `frontend.log` / `stub_backend.log` show server errors. Reproduce with `E2E_HEADED=1 uv run pytest -k <test name>` in `e2e/` |
| Smoke test fails in CI | Open the job and read the printed container log; reproduce with the commands in section 5 |
