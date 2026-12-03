# Paper2Baseline — Milestone 4 Architecture

Paper2Baseline accepts PDFs and an experiment purpose, builds reusable Paper Skills,
selects relevant methods, and recommends a repository or generates reviewed code.
Generated code goes through dataset preparation, execution and evaluation, with one
optional repair. Execution success and scientific comparability are separate results.

Agent 4 is a workflow, not a synonym for the Runner: its Dataset Agent and Runner
are independent services, while its Evaluator runs inside the backend.

## 1. Solution architecture

| Compose service | Container port | Responsibility | Main source |
|---|---:|---|---|
| `frontend` | 8501 | Upload form, live progress, four result tabs, downloads | `frontend/app.py`, `agent4_ui.py`, `progress_ui.py` |
| `agent-backend` | 8000 | Orchestration, Agent 2, Agent 3 and Agent 4 evaluation | `backend/src/main.py`, `purpose_agent.py`, `code_agent.py`, `validation.py`, `result_evaluator.py` |
| `paper-processor` | 8001 | PDF extraction; Agent 1 outline, unit summaries, merge and metadata | `paper_processor/src/`, `agent1/` |
| `dataset-agent` | 8003 | Infer data requirements, prepare a small dataset, write a dataset card | `dataset_agent/src/` |
| `runner` | 8002 | Install dependencies, execute code, capture logs and computed metrics | `runner/src/` |

Services follow operational responsibilities rather than one container per agent.
Agents 2 and 3 share an LLM provider adapter and Paper Skill retrieval code.
Evaluation stays in the backend so its repair decision can immediately control the
Writer. Runner has no model credentials. Dataset and execution APIs can be used
and tested independently of the frontend.

```mermaid
flowchart LR
    User[Researcher] --> UI[Streamlit frontend]
    UI -->|POST /pipeline/stream: PDFs and purpose| B[FastAPI backend: Agents 2 and 3 plus Evaluator]
    B -->|NDJSON progress, heartbeats and terminal result or error| UI
    B -->|POST /process| P[Paper Processor: Agent 1]
    B -->|POST /datasets| D[Dataset Agent]
    B -->|POST /executions| R[Code Runner]
    P --> Vertex[Vertex AI / Gemini]
    B --> Vertex
    D --> Vertex
    B --> GitHub[GitHub repository search]
    D --> Hub[Hugging Face datasets]
    P <--> Store[(Shared artifacts)]
    B <--> Store
    D <--> Store
    R <--> Store
    R --> Child[Unprivileged child process: venv and timeout]
```

Locally the artifact store is a Docker named volume mounted at `/data`. Cloud Run
uses Cloud Storage FUSE: services use `/data/runtime`, while Runner mounts only
the bucket's `runtime/` prefix at `/data`.

## 2. User interface and primary flow

The application uses an upload-and-results interface: its inputs are PDFs and an
experiment specification. The implemented wireframe is:

```text
Paper2Baseline                              Research → implementation
[Hero: From research paper to your next baseline]
[Understand papers] [Match goal] [Find/build code] [Validate]
┌──────────────────────────────┬──────────────────────────────────┐
│ Describe your experiment     │ Add your papers                  │
│ Task, method and constraints │ PDF upload and selected files    │
└──────────────────────────────┴──────────────────────────────────┘
[Generate baseline →] [New experiment]
[Current stage | completed stages | elapsed time | event history]
[Paper Skills | Relevance | Code & download | Run & evaluation]
```

1. Enter a purpose and upload at least one PDF. Generate is disabled if either is missing.
2. Submit once; follow backend stage events and ten-second connection heartbeats.
   The progress bar counts four completed/skipped stages, not time remaining.
3. Inspect Paper Skills and relevance. A repository recommendation skips execution.
4. For generated code, inspect/download the ZIP, actual metrics, dataset files and
   columns, evaluator report, installation/runtime log excerpts and JSON records.
5. New experiment resets purpose, uploads and displayed results. It does not delete
   stored artifacts. Editing inputs clears previous results to prevent stale results
   being presented as belonging to the new inputs.

The UI uses neutral backgrounds, blue primary actions, muted stage cards, and a
brief paper illustration animation that respects reduced-motion preferences.

### Evolution from the original design

The original MS1 wireframe shows submission, progress and result/download screens.
These responsibilities now appear in the Streamlit form, live progress panel and
result tabs. The implemented wireframe above describes the current layout; the
mockup's proposed `/jobs` pages and resumable jobs were not implemented as APIs.

![Original Milestone 1 wireframe](images/milestone1-wireframe.png)

The MS2 frontend implemented PDF upload and purpose input; it returned Paper
Skills, matching and recommended/generated code, without Agent 4 execution.

![Milestone 2 upload interface](images/milestone2-input.png)

Both historical assets are restored from tracked `docs/images/` files in the
team's local milestone2 checkout at commit `d4ac90bd36473e8071d5cb0a1eda04bc8ad427b7`.
The [previous MS4 interface screenshot](images/frontend-ms4.jpg)
is retained as additional implementation history. Local MS4 verification and
current screenshots are recorded in [the Compose validation report](LOCAL_COMPOSE_VALIDATION.md).

| State | Visible behavior |
|---|---|
| Empty inputs / no results | Instructions, disabled Generate and result placeholder |
| Running | Stage and substage history, elapsed time, connection heartbeats |
| Invalid model JSON | Bounded format retry, recovery or explicit final error |
| Existing repository | Notice that Agent 4 did not execute the recommended repository |
| Execution succeeded | Separate evaluator verdict; no implied evaluation approval |
| Missing evaluation / failed repair | Warning or error with the available attempt records |
| Synthetic data | Warning that the result does not establish paper reproduction |

## 3. Technical architecture and code organization

- **Frontend:** Streamlit session state; `app.py` owns input/reset and result tabs,
  `progress_ui.py` consumes the response stream, and `agent4_ui.py` renders records.
- **HTTP APIs:** FastAPI, Pydantic request models and requests-based service clients.
  `main.py` shares one pipeline implementation between JSON and streaming endpoints.
- **Paper understanding:** PyMuPDF extracts text; the `agent1` package separates
  outline detection, unit summaries, merge and metadata from HTTP/file handling.
- **Retrieval:** hierarchical manifests → relevance → selected named reference
  sections. There is no vector database. `selected_resources` makes retrieval auditable.
- **Generation:** `code_agent.py` handles GitHub metadata ranking and Writer/Reviewer
  orchestration. Artifact/path, entry command, dependency and Python syntax checks
  precede publication. A code review is not evidence that code was executed.
- **LLM access:** shared provider adapter in `backend/src/llm.py`, Gemini on Vertex
  AI by default, optional OpenAI provider. Prompts are versioned files under `src/prompts/`.
- **Data preparation:** requirement inference, dataset resolution, preparation and
  provenance are separate modules in `dataset_agent/src/`.
- **Execution:** `spec.py` validates execution specifications; `executor.py` prepares
  work directories, environments and outputs; `sandbox.py` controls child processes;
  `store.py` persists execution status and records.
- **Offline work:** `finetune_data/`, `finetune/` and `pipeline/` separate data
  construction, tuning/evaluation and Vertex pipeline work from application serving.

The streaming endpoint runs blocking pipeline work in a worker thread and emits
queued NDJSON events on the active HTTP response. The JSON endpoint also uses the
worker pool. This is not a durable background-job/resume API: after a disconnect,
future stages stop at their next progress callback; an in-flight external call may
still finish. The frontend does not automatically restart interrupted experiments.

## 4. End-to-end data flow and contracts

```mermaid
flowchart TD
    Input[PDFs and purpose] --> Extract[Extract text and URLs]
    Extract --> Skills[Versioned Paper Skills and named references]
    Skills --> Match[Agent 2 relevance]
    Match --> Search[Agent 3 search and ranking]
    Search -->|Suitable repository| Recommend[Recommend; skip Agent 4]
    Search -->|No suitable repository| Writer[Writer and Reviewer; static checks]
    Writer --> Bundle[Code bundle and generation metadata]
    Bundle --> Data[Dataset files and dataset card]
    Data --> Run[Install and execute with P2B_DATA_DIR]
    Run --> Results[Execution result, logs and actual metrics]
    Results --> Eval[Evaluator: quality, baseline and comparability]
    Eval -->|needs_repair; once only| Repair[Writer sees schema, execution and evaluation suggestions]
    Repair --> New[New run_id; reuse dataset]
    New --> Run
    Eval -->|No repair, or repair already attempted| Output[Final code and attempt reports]
    Output --> UI[Frontend results and downloads]
    Recommend --> UI
```

No relevant papers means generation and validation are skipped. A dataset card can
also use mode `none` when no external data is required. Synthetic and downloaded
data retain their provenance; a synthetic task is not comparable to original paper
benchmarks merely because the program executes successfully.

| Shared path | Producer | Contents / consumers |
|---|---|---|
| `uploads/` | Paper Processor | Original PDF snapshots |
| `skills/<paper_id>/` | Agent 1 | Manifest, `SKILL.md`, references; matching, generation and evaluation |
| `generated/<run_id>/` | Agent 3 | Code, dependencies, `_generation_metadata.json`, review, writer draft |
| `datasets/<run_id>/<dataset_id>/` | Dataset Agent | Files and `dataset_card.json`: splits, columns, row counts, provenance |
| `executions/<run_id>/<execution_id>/` | Runner | `result.json`, status, logs, copied dataset card, output files including computed metrics |
| `evaluations/<run_id>/<execution_id>.json` | Backend Evaluator | Verdict, repair decision, comparability, baseline and suggestions |

The generation metadata declares an entry-command argument array starting with
`["python", "main.py"]` and whether metrics are expected. Runner supplies
`P2B_DATA_DIR` pointing to copied input data. The shipped helper and prompts support
this contract; arbitrary generated code is not assumed to obey it automatically.
`metrics.json` must be produced during execution, not bundled as precomputed output.

Repair creates a new `run_id`, retains `experiment_id`, sets `parent_run_id` and
increments `code_revision`. Backend passes the original dataset owner ID when
re-executing. Runner snapshots the dataset card into the repaired execution folder
so evaluation does not depend on a dataset directory under the new code run ID.

## 5. Runtime sequence

```mermaid
sequenceDiagram
    actor U as Researcher
    participant UI as Streamlit
    participant B as Backend
    participant P as Paper Processor / Agent 1
    participant D as Dataset Agent
    participant R as Runner
    participant E as Evaluator inside Backend
    U->>UI: Purpose and PDFs; Generate
    UI->>B: POST /pipeline/stream (multipart)
    B-->>UI: Progress and periodic heartbeats
    loop Each PDF
        B->>P: POST /process
        P->>P: Extract; versioned cache; summarize when needed
        P-->>B: Paper Skill manifest
    end
    B->>B: Agent 2 resource selection and relevance
    alt No relevant paper
        B-->>UI: Result with generation and validation skipped
    else Relevant paper
        B->>B: GitHub discovery and ranking
        alt Suitable repository
            B-->>UI: Repository recommendation; execution skipped
        else Generate implementation
            B->>B: Writer, static checks, Reviewer; up to two review revisions
            B->>D: POST /datasets with run_id
            D-->>B: Dataset card and file locations
            B->>R: POST /executions; wait=true; dataset IDs
            R->>R: Copy code/data; install; execute; persist logs and metrics
            R-->>B: Finished execution record
            B->>E: evaluate_execution(run_id, execution_id)
            E-->>B: Verdict, needs_repair, comparability, suggestions
            opt Repair requested, at most once
                B->>B: Writer gets schema, execution and evaluation; save new run_id
                B->>R: Execute repaired code using original dataset
                R-->>B: Re-execution record
                B->>E: Evaluate repaired execution
                E-->>B: Final evaluation report
            end
            B-->>UI: Terminal result: code plus validation attempts
        end
    end
    UI-->>U: Four result tabs, ZIP and JSON downloads
```

Progress/heartbeat events continue during long steps; the diagram shows one
illustrative arrow. `/pipeline` returns the same final object without events.

## 6. API contract summary

Every FastAPI service exposes `/docs` and `/openapi.json`. Only frontend, backend
and processor ports are published locally; Dataset Agent and Runner are internal.
See [API request and response examples](API.md) for sample payloads.

| Service | Method / endpoint | Request | Response |
|---|---|---|---|
| Backend | `GET /health`, `GET /skills` | None | Health / stored Paper Skill manifests |
| Backend | `POST /pipeline` | Multipart `purpose` and one or more PDF `files` | Papers, matching decisions, code result, validation attempts |
| Backend | `POST /pipeline/stream` | Same multipart input | NDJSON `progress`, `heartbeat`, one terminal `result` or `error` |
| Backend | `GET /generated/{run_id}/download` | Run ID | Generated code ZIP |
| Backend | `POST /evaluations` | `run_id`, optional `execution_id` | Evaluation report for a finished execution |
| Processor | `POST /process` | Multipart PDF `file` | Paper Skill manifest |
| Dataset Agent | `POST /datasets` | `run_id`; optional requirement, force, synthetic_only | Prepared dataset card |
| Dataset Agent | `GET /datasets/{run_id}` | Run ID | Latest dataset card |
| Runner | `POST /executions` | `run_id`, optional dataset IDs/overrides; `wait` defaults to `false` | Default: HTTP 202 with queued status; `wait=true`: HTTP 200 with the completed execution record |
| Runner | `GET /executions/{run_id}` | Run ID | Execution records |
| Runner | `GET /executions/{run_id}/{execution_id}` | IDs | One execution record |
| Runner | `GET /executions/{run_id}/{execution_id}/logs` | IDs and stream selection | Recorded log stream |

Input errors return HTTP 400/422 before streaming. Once a stream starts, errors
are terminal NDJSON events even though HTTP is already 200. Missing artifacts use
404. Frontend never directly calls private Agent 4 services.

## 7. Failure handling and interpretation

- In the backend's shared `LLMClient` (`backend/src/llm.py`), invalid model JSON
  gets at most two format retries per call (three attempts). This applies to
  Agents 2 and 3 and model-based evaluation; it is not a system-wide retry policy
  for Agent 1 or Dataset Agent, which use separate model clients.
  Whole-response fences/BOMs can be removed; truncated bundles are not guessed.
  This is independent of Writer/Reviewer and execution-driven code repair.
- Writer/Reviewer permits two review revisions. Agent 4 permits one repair and at
  most two executions, including when successful code yields suspicious metrics.
- Repair receives actual filenames/columns, execution results and evaluator
  suggestions. Evaluator errors fall back to execution/metrics checks; the UI
  explicitly shows unavailable evaluation rather than claiming approval.
- `succeeded` means successful program exit. `ok` is the evaluator's small-run
  verdict. `not_comparable` means data/protocol cannot directly substantiate the
  original paper's reported performance.
- Install and run have separate timeouts. Process groups are terminated on timeout.
  Logs have size caps; returned excerpts contain the last 4,000 bytes per stream.

## 8. Local and cloud deployment boundaries

Locally UI calls `agent-backend:8000`; backend calls `paper-processor:8001`,
`dataset-agent:8003` and `runner:8002`. Host ports are configurable through
`P2B_FRONTEND_PORT`, `P2B_BACKEND_PORT`, `P2B_PROCESSOR_PORT`; internal URLs do not
change. Host bindings use localhost. Health checks and `service_healthy`
dependencies let `docker compose up --build -d --wait` wait for a ready stack.

Processor, backend and Dataset Agent mount local Google ADC read-only. Missing
ADC fails as a missing file rather than creating a directory. Runner receives
neither that file nor `.env`. Programs run as `sandbox` in a per-run virtual
environment, with an environment allow-list and configured resource limits.
This is process/container containment, not VM isolation or a complete multi-tenant
security boundary. Outbound networking is not isolated per generated program.

Cloud Run uses attached service accounts. Dataset Agent and Runner require
backend ID tokens (`AGENT4_GOOGLE_AUTH=true`); local service calls do not use that
flag. Runner's separate account has runtime-folder storage permissions without
Vertex AI or Secret Manager access. No credentials are baked into images or
written into generated bundles.

One-time local Google sign-in is a prerequisite. Console browser login alone does
not create laptop ADC. Follow [README setup](../README.md#4-setup-and-local-run)
for initialization, URLs and troubleshooting. Named-volume artifacts survive
normal `docker compose down`; removing the volume would remove local artifacts.

CI covers lint, component tests, frontend AppTest, Playwright browser tests,
image builds and health smoke checks. The Playwright job drives the real Streamlit
frontend in headless Chromium against a backend stub, checking user flows without
calling real models or the other application services. It is a required CI check.
See [the test guide](TESTING.md) for commands, scenarios and report locations.
The browser run across all five real services remains manual and is recorded in
[the local Compose validation report](LOCAL_COMPOSE_VALIDATION.md). Neither AppTest
nor the stub-backed browser suite establishes full-stack acceptance by itself;
local Compose evidence must come from local containers, not be inferred from
Cloud Run success.
