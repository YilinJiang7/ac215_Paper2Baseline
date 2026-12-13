# Agent workflows and limitations

Detailed generation, dataset, Runner and evaluation contracts, with recorded
examples. For setup and the MS4 submission overview, see the [README](../README.md).

## Agent 3: executable output and revision

Generated ZIPs include a root `main.py`, a `pyproject.toml` with runtime dependencies, and a README with setup and launch instructions. Generation metadata exposes the Runner's argument array as `entry_command`, for example `["python", "main.py", "--split", "test"]`. Programs that need prepared data read `P2B_DATA_DIR`. Evaluation commands write their computed metrics to `metrics.json`.

For the initial bundle, the Reviewer traces the documented commands and sends findings to the Writer. The Writer can revise twice, with a review after each revision. The backend checks Python syntax and the artifact contract for each bundle.

A repairable execution failure, invalid required metrics, or a successful execution whose Evaluator report requests repair can trigger a Writer revision. The Writer receives the original files, dataset card, Runner result and available evaluation report, including actual filenames, column names, execution errors and evaluation suggestions. One Writer repair passes static checks and goes directly to the Runner on the same dataset. Each evaluated code version has its own `run_id` and ZIP. The repaired version shares the first version's `experiment_id` and records `parent_run_id` and `feedback_execution_id`.

See [docs/writer_reviewer.md](writer_reviewer.md) for the metadata and feedback contract.

## Agent 4: dataset, execution, evaluation

Agent 4 runs generated code on a small dataset. When the Writer repairs a bundle, the Runner checks the new version on the same dataset. A finished execution can be submitted to the evaluation endpoint for a verdict and a comparison with paper results. The three steps are separate so that the step that executes model-written code has no credentials and no model access.

### Dataset agent

Generated code needs data to run on. The dataset agent ([dataset_agent/](../dataset_agent)) prepares one small dataset for a generated codebase and describes it in a dataset card. It runs after Agent 3 has written the code, so the files can follow what that code reads. It is its own service because it calls a model and the Hugging Face Hub, and the runner must be able to do neither.

It works in four steps and makes at most two model calls:

1. **What does the code read?** One Gemini call reads the README and the Python files of `generated/<run_id>/` and returns a requirement: file names, format, delimiter, header, column names and types, label classes ([prompt](../dataset_agent/src/prompts/dataset_requirement_v1.txt)). A program that creates its own data needs none, and the card has mode `none`.
2. **Where does the data come from?** One Gemini call sees the requirement and what the Paper Skill says about the paper's datasets. It answers with a Hugging Face dataset and a column mapping, or asks for generated data ([prompt](../dataset_agent/src/prompts/dataset_plan_v1.txt)).
3. **Files.** From the Hub: at most 2,000 rows per file, sampled from a shuffled window of the first 20,000 rows of a split and read by streaming, so the dataset is never downloaded whole. Generated: a seeded generator driven by the column schema. Columns are renamed and ordered as the code expects, and delimited text is written with the delimiter and header the code splits on.
4. **Card.** `dataset_card.json` is written next to the files.

The model's plan is checked by code before it is used, and anything doubtful becomes generated data:

| Situation                                                        | Result                                         |
| ---------------------------------------------------------------- | ---------------------------------------------- |
| Repository not on the Hub, private or gated                      | generated                                      |
| No split given for an expected file                              | generated                                      |
| Expected column missing after the mapping, or a nested value     | generated, available columns in the card notes |
| Image or array data (`npz`)                                      | generated, the model is not asked              |
| The model cannot be reached or returns an invalid plan           | generated                                      |

Generated data is a stand-in for checking that the code runs end to end. Features depend on the label, and 20% of the rows get a random class, so a working model scores above chance but not perfectly. No model-written code is executed in this service.

The card's `mode` tells the evaluation step (6.3) how far a result can be compared with the paper:

| `mode`                 | Data                                         | Comparable with the paper |
| ---------------------- | -------------------------------------------- | ------------------------- |
| `paper_dataset_subset` | a sample of the dataset the paper used       | on a subset               |
| `substitute_dataset`   | another real dataset for the same task       | no, same task only        |
| `synthetic`            | generated from the column schema             | no                        |
| `none`                 | the program makes its own data               | not decided (`unknown`)   |

The card also lists every file with its rows, columns and label counts (for example `{"0": 1027, "1": 973}`), from which the evaluation computes what a predictor that ignores its input would score. It records the requirement that was used, the column mapping, the row and size caps, the seed and the reasons for any fallback.

**Evidence.** Three runs on code that Agent 3 generated from real papers:

| Run | What the code reads | Dataset agent's result |
| --- | ------------------- | ---------------------- |
| `35f1d36f300a`, sentiment classifier, 2026-11-30 | `train.txt` and `valid.txt`, tab-separated without a header, columns `text` and `label` | `substitute_dataset`: GLUE SST-2 from the Hub, 2,000 and 872 rows, written tab-separated without a header. Started with its `--data_dir` argument, the program trained on these files (validation accuracy 0.62) |
| `eb7f5a624f05`, AdOGD logistic regression, 2026-12-01 ([record](LOCAL_COMPOSE_VALIDATION.md)) | `train.csv` and `test.csv` with `x1`–`x4` and `label` | `synthetic`: 500 rows per file; test accuracy 0.766 against a majority share of 0.506 |
| `66f5b00b0ef0`, sentiment classifier, 2026-12-03 | nothing: the program builds its own review corpus | `none`: a card without files, and the runner was given no dataset |

In an earlier run on the first codebase the model chose a different substitute (Rotten Tomatoes), so the choice of a substitute dataset is not deterministic. The third run shows a limit of the whole flow rather than of this step: when Agent 3 writes a program that makes its own data, there is nothing to prepare, and the program scored 1.0 on its own corpus. The evaluation step marked that run `suspicious`.

Limits: only Hub datasets stored as plain data files with flat columns can be fetched, so image data is always generated; the requirement is inferred from the code and is only as good as the code is explicit about its files. Request format, card fields, settings and tests: [dataset_agent/README.md](../dataset_agent/README.md).

### Code runner

The code runner ([runner/](../runner)) executes one generated codebase once and records what happened. It does not judge the result. It has no model access and holds no credentials, because it is the only service that runs model-written code.

One execution:

1. **Resolve what to run.** The entry command comes from `entry_command` in Agent 3's `_generation_metadata.json`, the dependencies from `pyproject.toml`, the metrics from `metrics.json`. A request can override all three. Nothing runnable gives status `invalid_spec`.
2. **Copy.** The code is copied to a scratch folder on local disk and hashed (`code_sha256`); Agent 3's own bookkeeping files are left out. The dataset is copied to `data/` in that folder and `P2B_DATA_DIR` points at it. `generated/<run_id>/` is never changed.
3. **Install.** A fresh virtual environment per execution, then the project's dependency list. The image already contains numpy, pandas, scikit-learn, scipy, matplotlib, tqdm and CPU-only torch, and the environment can see them, so a project that needs only those installs in about a second.
4. **Run** the entry command with a timeout (default 600 s; 300 s for the install).
5. **Record.** `result.json`, the three log files, the metrics file and other small files the program created, and a copy of the dataset card go to `executions/<run_id>/<execution_id>/`. The scratch folder is deleted.

Isolation of the program:

| Measure            | Detail                                                                                                                                           |
| ------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------ |
| No credentials     | The container has no Google credentials file and no `.env`. On Cloud Run it has its own service account without Vertex AI or Secret Manager roles |
| Separate OS user   | The program and its dependency install run as an unprivileged `sandbox` user. The service itself can write to `/data`; the program cannot         |
| Clean environment  | The child process gets a fixed `PATH`, its own `HOME` and temp folder, and `P2B_DATA_DIR`; no variable of the service is passed on                 |
| Own process group  | At the timeout the whole group gets SIGTERM, then SIGKILL after 5 s; child processes left behind after a normal exit are killed too               |
| Limits             | Largest file the program may write (1 GB), no core dumps, optional caps on memory and process count                                               |
| Capped logs        | Each log file stops at 2 MB; the rest is dropped and marked                                                                                       |
| One at a time      | Executions are queued and run one after another                                                                                                   |

Not covered: the program has network access, because installing dependencies needs it, and it can read other runs under `/data`. The write protection of `/data` relies on file ownership, which holds on a Docker volume. Memory is not capped by default.

The result is one of `succeeded`, `failed` (non-zero exit), `timeout`, `install_failed`, `invalid_spec` or `error` (the runner itself failed). `result.json` (`execution_v1`) holds the status, the command that ran and where it came from, exit code and duration of the install and the run, the last 4,000 bytes of each log, the last Python traceback (`error_summary`), the parsed metrics file unchanged (`metrics_raw`), the files the program created and the limits that applied. A program can succeed without metrics: the status is `succeeded` and `metrics_error` says the file was not written. Whether that is acceptable is decided in 6.3.

A repaired codebase has a new `run_id`, and its dataset stays under the first run of the experiment. The backend sends that run's id as `dataset_run_id`; the runner accepts it when it is the run's `parent_run_id` or `experiment_id`.

**Evidence.**

- *Real request, 2026-12-03, local Compose stack built from this branch.* `POST /pipeline` with one paper returned 200 after 5 min 18 s. The runner executed the first codebase (`66f5b00b0ef0`: install 0.6 s, run 14.1 s, `succeeded`, 13 metrics read from `metrics.json`). The evaluation called it `suspicious`, Agent 3 repaired it, and the runner executed the repaired codebase under its new `run_id` (`5897cb6b746a`: install 0.6 s, run 14.1 s, `succeeded`).
- *Dataset of a repaired run, same stack.* A request for `5897cb6b746a` with the dataset of its own experiment was accepted and the card was copied into the execution folder; the same request with a dataset of another experiment was refused with 422.
- *Isolation, checked inside the container.* On 2026-12-03 the running container had no `/secrets` mount and no Google, GitHub or token variable. On 2026-11-30 a probe program run through the runner reported the `sandbox` user without supplementary groups, saw none of the service's variables, and could not write to `/data` or to the service's code. After a timeout no process of the program was left.

API, all result fields, settings and tests: [runner/README.md](../runner/README.md).

### Evaluation

The runner records what happened and does not judge it. The evaluation step reads that record and answers three questions: did the code work, can its numbers be compared with the paper, and should Agent 3 revise the code. It is a module of the agent backend, [backend/src/result_evaluator.py](../backend/src/result_evaluator.py), called directly by the pipeline and exposed through `POST /evaluations` (see the [API reference](API.md)).

It reads files from the shared data folder and calls no other service:

| File                                                            | Written by                          | Used for                                                                       |
| --------------------------------------------------------------- | ----------------------------------- | ------------------------------------------------------------------------------ |
| `executions/<run_id>/<execution_id>/result.json`                | code runner                         | status, error, metrics, end of the program's output, hash of the code that ran |
| `executions/<run_id>/<execution_id>/dataset_card.json`          | dataset agent, copied by the runner | where the data came from, file and column names, label counts                  |
| `generated/<run_id>/_generation_metadata.json`                  | Agent 3                             | experiment purpose, paper ids                                                  |
| `skills/<paper_id>/references/results.json`, `experiments.json` | Agent 1                             | what the paper reports, with the source quote of every fact                    |

The dataset card is read from the execution folder, where the runner copies it. A revised codebase gets a new `run_id`, but its dataset stays under the first run of the experiment, so `datasets/<run_id>/` of a revision is empty. Executions written before the runner made this copy fall back to `datasets/<run_id>/<dataset_id>/`.

The verdict is reached in four steps. The first three are plain code.

1. **Did it run?** The runner's status decides:

   | Runner status    | Verdict        | Feedback for Agent 3                                                                  |
   | ---------------- | -------------- | ------------------------------------------------------------------------------------- |
   | `failed`         | `failed`       | fix the error in the traceback; the data files and columns that were actually present |
   | `timeout`        | `failed`       | make the default run finish quickly on a CPU                                          |
   | `install_failed` | `failed`       | fix the dependency list                                                               |
   | `invalid_spec`   | `failed`       | provide an entry command or a `main.py`                                               |
   | `error`          | `inconclusive` | none, because the runner broke and not the code                                       |
   | `succeeded`      | go to step 2   |                                                                                       |

2. **Are there metrics?** The program's `metrics.json` is flattened to name → number. If it holds no number, or a value is NaN, infinite or null, the verdict is `suspicious`. A codebase that Agent 3 declared as not producing metrics (`metrics_expected: false`) may finish without them and is `ok`.

3. **Can the numbers be compared with the paper?** This follows from the dataset card and is never left to the model: a sample of the paper's own dataset gives `same_dataset_subset`, another real dataset for the same task gives `substitute_dataset`, generated data gives `not_comparable`. From the card's label counts the code also computes what a predictor that ignores its input would score (the share of the largest class), as a floor for the metrics.

4. **Are the numbers plausible?** One Gemini call sees the purpose, the metrics, the floor from step 3, the dataset summary and the paper's results and experiments sections. It answers `ok` or `suspicious` with a reason, suggestions for Agent 3, and the ids of the paper facts that report the matching numbers.

Only a run that finished and reported numbers reaches the model. A failed run is evaluated without a model call, so it needs no Google credentials.

Checks on the model's answer:

- A verdict other than `ok` or `suspicious` counts as `suspicious`.
- The model cites paper facts by id. An id that is not in the Paper Skill is dropped. For the others the code adds the fact text, its section in the paper and the paper's own sentence, so a number in the report can be followed back to the paper.
- Suggestions are kept only for a `suspicious` verdict, at most five.

`needs_repair` is true for `failed` and `suspicious`. The report is stored as `evaluations/<run_id>/<execution_id>.json`. It is not written into `generated/<run_id>/`, because the runner copies that folder into the sandbox and hashes it, and an extra file would change the hash of the code.

**Evidence.** Two calls with Gemini 3.8 Flash on 2026-11-30. The input is a real runner result: a bag-of-words classifier run on a 500-row generated dataset from the dataset agent, accuracy 0.90 on a test split where always predicting the larger class scores 0.506. The Paper Skill in this check is a one-fact test fixture, not a real paper.

| Accuracy in the runner result | Verdict                            | Reason given by the model                                                                                                                              |
| ----------------------------- | ---------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------ |
| 0.90 (as measured)            | `ok`                               | "The model substantially outperforms the majority baseline (0.90 vs 0.506) on the synthetic test set without producing degenerate or trivial results." |
| 0.51 (edited by hand)         | `suspicious`, `needs_repair: true` | "The model achieved an accuracy of 0.51 on synthetic data, which is essentially equal to the chance baseline of 0.50 and majority baseline of 0.506."  |

For the second case the model suggested checking that the text features reach the model and that the training step updates the weights. The report of the first case, abridged:

```json
{
  "schema_version": "evaluation_v1",
  "run_id": "text_clf",
  "execution_id": "20261201T000341-faa639",
  "code_sha256": "7fef6edaae00...",
  "execution_status": "succeeded",
  "verdict": "ok",
  "needs_repair": false,
  "reason": "The model substantially outperforms the majority baseline (0.90 vs 0.506) ...",
  "suggestions": [],
  "metrics": { "accuracy": 0.9, "n_test": 500 },
  "comparability": "not_comparable",
  "baseline": {
    "file": "test.csv",
    "label": "label",
    "n_classes": 2,
    "majority_accuracy": 0.506,
    "chance_accuracy": 0.5
  },
  "paper_reported": [
    {
      "fact_id": "paper1:results:u7:0",
      "metric": "Accuracy",
      "value": "91.3%",
      "section": "5 Experiments > 5.2 Main results",
      "text": "Accuracy on IMDb is 91.3%.",
      "quote": "our model reaches 91.3% accuracy on IMDb"
    }
  ],
  "dataset": {
    "mode": "synthetic",
    "files": [
      { "path": "train.csv", "rows": 500, "columns": ["text", "label"] },
      "..."
    ]
  },
  "evaluated_by": "llm",
  "prompt_version": "result_eval_v1",
  "model": "gemini-3.8-flash"
}
```

All fields are described in [docs/agent4_evaluation.md](agent4_evaluation.md).

## Frontend

The React frontend ([frontend/](../frontend/README.md)) accepts PDFs and an experiment
goal, then calls `POST /pipeline/stream` by default, with `/pipeline` as the legacy
fallback. The browser sends these requests to the frontend container under `/api`;
nginx forwards them to the backend, so the backend needs no CORS configuration.

One screen changes state: inputs, a live track of steps, then the outcome. The steps are
Read paper, Check relevance, Find or write code, Prepare data, Run in sandbox and
Evaluate; Fix and re-run appears only when the backend starts a repair. Each step follows
the backend's stage events (`papers`, `matching`, `code` with `search` / `writer` /
`reviewer`, `dataset`, `execution`, `evaluation`, and `repair` / `reexecution` /
`reevaluation`), with ten-second connection heartbeats in between. There is no
percentage or time estimate. A finished step can be opened during the run to read the
backend's messages for it.

The outcome separates program exit status from the Evaluator verdict: "ready" requires
a succeeded execution and an `ok` evaluation. A suspicious result, a missing evaluation
and a failed repair are shown as a warning or a failure, and a recommended repository is
shown as not run. After the run, each step opens its details from the final result:
prepared dataset files and columns, run command, exit code, durations and the last lines
of output returned by the Runner, metrics, evaluation suggestions and comparability; the
first attempt stays under Run in sandbox and Evaluate, the repaired one under Fix and
re-run. Full server logs are not fetched through the browser, and the JSON records are
not offered as downloads; the generated code ZIP is. The last five finished baselines
can be reopened from **Recent**, which is stored in the browser only. An older backend
without the streaming route falls back to `/pipeline` with a notice that live steps are
unavailable. An interrupted stream is not automatically retried, to avoid starting a
duplicate experiment.

Agents 2 and 3 retry an unreadable model JSON response at most twice (three
attempts total), preserving the original request and strengthening the JSON
format instruction. The UI shows format retries and recovery. A UTF-8 BOM or
a Markdown fence enclosing the complete JSON object is removed before parsing;
empty, truncated, and non-object responses are rejected. Logs record response
length, finish/block reasons and token counts, without recording response text.
Transport and authentication errors are not retried as JSON format failures.

Frontend logic is unit-tested in CI with Vitest. To run locally:

```bash
cd frontend
npm ci
npm test
```

These tests cover progress events, outcome and step-detail logic, the stream reader and
the Recent list, without a browser. Browser
end-to-end tests in [e2e/](../e2e) drive this frontend in headless Chromium
against a backend stub ([tests](TESTING.md)); a browser run against all five real
services is in the [Compose validation record](LOCAL_COMPOSE_VALIDATION.md).

## Limitations and next steps

- **Automated browser tests use a backend stub.** CI drives the real frontend in Chromium ([CI](../README.md#10-continuous-integration)), but not the backend, processor, dataset agent and runner behind it. A browser run across all five services with real models is manual: the [local Compose run and screenshots](LOCAL_COMPOSE_VALIDATION.md). The stream's stop-on-disconnect path is not covered by a test.
- **Generated code can avoid the prepared data.** Agent 3 is told to read data from `P2B_DATA_DIR`, but for some purposes it writes a program that makes its own data. The dataset agent then prepares nothing and the result says little; in the 2026-12-03 run ([Code runner](#code-runner)) the evaluation marked this `suspicious` and the repair did not change it. Stating the expected files and columns in the purpose, as in the [local validation run](LOCAL_COMPOSE_VALIDATION.md), avoids it.
- **The sandbox is a separate OS user, not a separate machine.** The generated program has network access and can read other runs in the shared data folder; memory is capped only if the container is ([Code runner](#code-runner) and [runner/README.md](../runner/README.md)).
- **Dataset choice.** Only Hub datasets with flat columns are fetched, image data is always generated, and the choice of a substitute dataset varies between runs ([Dataset agent](#dataset-agent)).
- **Evaluator fallback.** If the Evaluator fails, `/pipeline` reports the evaluation error and uses the Runner checks to decide whether to repair.
- **Real-paper checks are small-scale.** Cloud and local runs now include Agent 3 code generated from real papers, alongside the fixture-based automated tests. The [local AdOGD browser run](LOCAL_COMPOSE_VALIDATION.md) completed with execution `succeeded` and evaluation `ok`. These examples use synthetic data and do not establish benchmark reproduction or evaluator accuracy across papers.
- **`ok` means the code appears to work.** The run is short and on a small dataset. On generated data the only reference is the floor of a predictor that ignores its input; the paper's numbers are shown for context and not compared.
- **The plausibility check is a model judgment** and has not been measured against labelled cases.
- **Repository reuse is judged by the model.** When the ranking call marks a GitHub candidate as suitable with confidence ≥ 0.65, Agent 3 returns it instead of generating code; on the deployed system it found the official DDIM repository (`ermongroup/ddim`, confidence 0.98), but it has not yet been evaluated on the 30 dataset papers.
- **Agent 2 is not yet evaluated.** The "2–4 resources" range and the `v1`/`v2` judge prompts are configurable so that a hand-labelled set of paper–purpose pairs can be used to compare accuracy, tokens and latency.
- **Bounded revisions.** The initial Writer can revise twice in response to the Reviewer. Agent 4 execution feedback can trigger one additional repair and one re-execution.
- **Latency and recovery.** The local browser example took 6 min 13 s including generation, review and model-format recovery. Streaming provides stage events and heartbeats during the active request, but there is no durable job queue or resume API. Disconnecting can stop later stages; an in-flight external call may finish.
- **Tuning gains are small and mixed** on a 12-unit gold set; more labelled data and a human-checked test set would make the comparison meaningful.
