# Code Runner (Agent 4, execution)

Runs the code Agent 3 generated, once, in a contained child process, and records what happened: status, exit code, logs, the program's metrics file and the files it created. It does not judge the result; evaluation reads `result.json` and decides.

- Compose service `runner`, port 8002 (reachable from the other services only; its log lines carry the tag `[code-runner]`).
- Reads `DATA_ROOT/generated/<run_id>/` and never changes it.
- Writes `DATA_ROOT/executions/<run_id>/<execution_id>/`.
- Has no model access and needs no credentials.

## What the generated code has to follow

| Item | Convention |
|---|---|
| Entry command | `entry_command` in `_generation_metadata.json`: a list such as `["python", "main.py"]`, or one string. If it is missing, the first of `main.py`, `run.py`, `train.py` at the folder root is run with `python`. |
| Dependencies | `pyproject.toml` (else `requirements.txt`) at the folder root. |
| Metrics | Written by the program to `metrics.json` in its working directory. |
| Data | Read from the folder in the `P2B_DATA_DIR` environment variable (also reachable as `./data`). Agent 3 ships a helper, `_p2b_data.py`, with every generated project; it resolves files under that folder and raises when one is missing. |
| Revision number | Optional integer `code_revision` in `_generation_metadata.json`. |

Agent 3 writes `entry_command` (always starting with `python main.py`) and `code_revision` to the metadata. They are read in one place, `src/spec.py`.

A request can override the command, dependency file and metrics path, so a codebase that does not follow the conventions can still be run.

## What one execution does

1. Resolve the spec (request, then metadata, then fallback). Nothing runnable gives status `invalid_spec`.
2. Copy the program's files to a scratch folder on local disk. Agent 3's bookkeeping files (`_generation_*`, `_writer_*`, `_review*`) are left out. A SHA-256 over the copied files is recorded as `code_sha256`, so each result says exactly which code ran. A revised codebase gets a new `run_id`, with `parent_run_id` in its metadata.
3. Copy the dataset folder, if one was given, to `data/` in the scratch folder.
4. Create a venv with `uv`, then install the dependencies into it with the base interpreter's `pip` (with `uv` if that interpreter has no pip). From `pyproject.toml` only the dependency list is installed, so the project itself does not have to be buildable: `[project].dependencies`, else a `requirements.txt` next to it, else the names under `[tool.poetry.dependencies]`.
5. Run the entry command with a timeout.
6. Read the metrics file, copy back small files the program created, write `result.json`, delete the scratch folder.

## Isolation

| Measure | Detail |
|---|---|
| No credentials in the container | No ADC file, no `.env`. On Cloud Run the service has its own service account, whose only role is object access to the `runtime/` folder of the bucket that holds `/data`; it has no Vertex AI and no Secret Manager role (see the [Cloud Run configuration](../docs/OPERATIONS.md#15-deployment-on-cloud-run)). |
| Separate OS user | In the image the program and its dependency install run as the unprivileged `sandbox` user (`RUNNER_SANDBOX_USER`). The service itself is root so that it can write to the shared `/data` volume; the program cannot. |
| Clean environment | The child gets a fixed `PATH`, its own `HOME` and `TMPDIR`, and `P2B_DATA_DIR`. No variable of the service is inherited except locale and proxy settings. |
| Own process group | At the timeout the whole group gets SIGTERM, then SIGKILL after `RUNNER_KILL_GRACE` seconds. Child processes left behind after a normal exit are killed too. |
| Limits | File size (`RUNNER_MAX_FILE_MB`), and optionally address space (`RUNNER_MEMORY_MB`, Linux only) and process count (`RUNNER_MAX_PROCS`). Core dumps are off. |
| Capped logs | Each log file stops at `RUNNER_MAX_LOG_BYTES`; the rest is dropped and marked. |
| One at a time | Executions are queued and run one after another. |

Not covered: the program has network access (dependency install needs it), and it can read world-readable files in the container, including other runs under `/data`. The write protection of `/data` relies on file ownership, so it holds on a Docker volume but not on a bind mount from macOS, where every user can write. Memory is best capped on the container (`mem_limit` in Compose, the memory setting on Cloud Run).

## Output

```
DATA_ROOT/executions/<run_id>/<execution_id>/
  status.json    current state while it runs
  result.json    full result, written when it ends
  install.log    venv creation and dependency install
  stdout.log     stderr.log
  outputs/       metrics file and other small files the program created
  dataset_card.json   copy of the card of the dataset that was used, if any
```

`status` is one of:

| Status | Meaning |
|---|---|
| `queued`, `installing`, `running` | not finished |
| `succeeded` | program exited with code 0 |
| `failed` | program exited with a non-zero code |
| `timeout` | program was killed at the run timeout |
| `install_failed` | the venv or the dependencies could not be installed in time |
| `invalid_spec` | no entry command, or a path that leaves the run folder |
| `error` | the runner itself failed |

Fields of `result.json` (`schema_version` `execution_v1`):

| Field | Content |
|---|---|
| `run_id`, `execution_id`, `status`, `message` | identity and outcome |
| `code_sha256`, `code_revision` | which version of the code ran |
| `spec` | `command`, `dependency_file`, `metrics_path`, and `source` (`request`, `metadata` or `fallback`) |
| `dataset_id`, `data_dir` | dataset that was copied in, if any |
| `phases` | `install` and `run`, each with `command`, `exit_code`, `duration_s`, `timed_out`, `timeout_s`, log file names, log `tails` (last 4000 bytes) and `truncated` flags |
| `error_summary` | last Python traceback from stderr, or its last lines |
| `metrics_raw`, `metrics_error` | parsed content of the metrics file, unchanged, or why there is none |
| `output_files` | files the program created: `path`, `bytes`, `copied` |
| `limits` | limits that were applied |
| `created_at`, `started_at`, `finished_at` | UTC timestamps |

A program can succeed without metrics: `status` is `succeeded`, `metrics_raw` is `null` and `metrics_error` says the file was not written.

## API

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | liveness |
| POST | `/executions` | start an execution |
| GET | `/executions/{run_id}` | statuses of all executions of a run, oldest first |
| GET | `/executions/{run_id}/{execution_id}` | status while running, full result when finished |
| GET | `/executions/{run_id}/{execution_id}/logs` | log text from an offset |

`POST /executions` body:

```json
{
  "run_id": "4b65afb6efab",
  "dataset_id": "ds1",
  "spec": {"command": ["python", "main.py"], "dependency_file": "pyproject.toml", "metrics_path": "metrics.json"},
  "install_timeout": 300,
  "run_timeout": 600,
  "wait": false
}
```

Only `run_id` is required. `dataset_id` names a folder under `DATA_ROOT/datasets/<run_id>/`. The call returns 202 with the queued status and the `execution_id`; with `"wait": true` it blocks and returns the full result with 200. Errors: 404 for an unknown run, dataset or execution, 422 for ids with characters other than letters, digits, `_` and `-`.

Logs: `GET .../logs?stream=stdout&offset=0`, with `stream` one of `install`, `stdout`, `stderr`. The answer has `text`, `next_offset`, `size` and `finished`. To follow a running program, call again with `offset=next_offset` until `finished` is true and no new text comes back.

Interactive docs are at `http://localhost:8002/docs` when the service is started on its own (see "Run it"); the Compose stack does not publish this port.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `DATA_ROOT` | `/data` | root of `generated/`, `datasets/`, `executions/` |
| `RUNNER_WORK_DIR` | system temp dir (`/work` in the image) | scratch space, must be local disk |
| `RUNNER_INSTALL_TIMEOUT` | 300 | seconds for venv and dependencies |
| `RUNNER_RUN_TIMEOUT` | 600 | seconds for the program |
| `RUNNER_MAX_TIMEOUT` | 1800 | upper bound for timeouts sent in a request |
| `RUNNER_KILL_GRACE` | 5 | seconds between SIGTERM and SIGKILL |
| `RUNNER_MAX_LOG_BYTES` | 2000000 | cap per log file |
| `RUNNER_MAX_FILE_MB` | 1024 | largest file the program may write, 0 = off |
| `RUNNER_MEMORY_MB` | 0 | address-space limit, Linux only, 0 = off |
| `RUNNER_MAX_PROCS` | 0 | process limit for the sandbox user, 0 = off |
| `RUNNER_MAX_OUTPUT_MB` | 20 | total size of files copied to `outputs/` |
| `RUNNER_SANDBOX_USER` | empty (`sandbox` in the image) | OS user for the program; needs a root service |
| `RUNNER_BASE_PYTHON` | the service's interpreter | interpreter the per-run venv is built from |
| `RUNNER_KEEP_WORKDIR` | off | keep the scratch folder for inspection |

## Run it

Command line, no service needed:

```bash
cd runner && uv sync
uv run python -m src.cli tests/fixtures/runs/ok_metrics --out /tmp/p2b-demo
uv run python -m src.cli <run_dir> --data-dir <dataset_dir> --command "python train.py" --run-timeout 120
```

The result is printed as JSON and written under `<out>/executions/`. The exit code is 0 only if the program succeeded.

Service, locally:

```bash
DATA_ROOT=/tmp/p2b-demo uv run uvicorn src.main:app --port 8002
```

Container:

```bash
docker build -t code-runner runner
docker run --rm -p 8002:8002 -v <data folder>:/data code-runner
```

In [docker-compose.yml](../docker-compose.yml) the service is `runner`. It has no `env_file`, no credentials mount and no host port: only the backend calls it, at `http://runner:8002`. It sets no memory or CPU cap; `mem_limit` and `cpus` can be added to that service block.

The image has numpy, pandas, scikit-learn, scipy, matplotlib, tqdm and CPU-only torch preinstalled (`base-requirements.txt`). Each run's venv can see them and pip counts them as installed, so a program that needs only those installs in under a second. Other versions or packages are downloaded; `PIP_EXTRA_INDEX_URL` in the image points at the CPU-only torch wheels so a pinned torch does not pull the CUDA build.

## Tests

```bash
cd runner && uv sync && uv run pytest -q --cov=src
```

66 tests. They run the fixture programs in `tests/fixtures/runs/` as real child processes (success, crash, hang, heavy output, no entry point, entry from metadata). Nothing is downloaded and no model is called. The tests that create a venv need `uv` on the PATH and are skipped without it.

## Revised runs and their dataset

A revised codebase has a new `run_id`, and the dataset stays under the first run of the experiment. To reuse it, send `dataset_run_id` together with `dataset_id` to `POST /executions`. The owner must be the run itself, or the `parent_run_id` or `experiment_id` in the run's generation metadata.

The dataset card that was used is copied to `dataset_card.json` in the execution folder, so the result, the logs and the description of the data are in one place, whichever run owns the dataset.
