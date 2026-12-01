# Agent 4: evaluation

Agent 4 has three steps. The Dataset Agent prepares a small dataset
([dataset_agent/](../dataset_agent/)), the Code Runner executes the generated code and
records what happened ([runner/](../runner/)), and the evaluation step described here
decides what that record means: does the run count as working, can its numbers be
compared with the paper, and should Agent 3 revise the code.

```text
Agent 3            generated/<run_id>/                     code + _generation_metadata.json
Dataset Agent      datasets/<run_id>/<dataset_id>/         data + dataset_card.json
Code Runner        executions/<run_id>/<execution_id>/     result.json, logs, copy of dataset_card.json
Evaluation         evaluations/<run_id>/<execution_id>.json
                     verdict ok            -> done
                     needs_repair = true   -> Agent 3 revises the code (new run_id), run again
```

Code: [backend/src/result_evaluator.py](../backend/src/result_evaluator.py), prompt
[backend/src/prompts/evaluation/result_eval_v1.txt](../backend/src/prompts/evaluation/result_eval_v1.txt).
It is a module of the agent backend, not a separate service: it needs the backend's
Gemini client and Paper Skill loader, and the runner is kept free of credentials.

## What it reads

Everything is a file under `DATA_ROOT`, the volume the services share, so the backend
does not call the runner or the dataset agent over HTTP.

| File | Written by | Fields used |
|---|---|---|
| `executions/<run_id>/<execution_id>/result.json` (`execution_v1`) | Code Runner | `status`, `message`, `error_summary`, `metrics_raw`, `metrics_error`, `spec.metrics_path`, `dataset_id`, `code_sha256`, `code_revision`, the `run` phase's `command`, `duration_s`, `tails.stdout` |
| `executions/<run_id>/<execution_id>/dataset_card.json` (`dataset_card_v1`) | Dataset Agent, copied by the Code Runner | `mode`, `source`, `notes`, `requirement.task`, per file `path`, `format`, `split`, `rows`, `columns`, `label_stats` |
| `generated/<run_id>/_generation_metadata.json` | Agent 3 | `experiment_purpose`, `paper_ids`, `metrics_expected` |
| `skills/<paper_id>/references/results.json`, `experiments.json` | Agent 1 | unit `path`, `summary`, facts with `text` and `quote` |

The card is read from the execution folder because a revised codebase gets a new
`run_id` while its dataset stays under the first run of the experiment, so
`datasets/<run_id>/` of a revision is empty. The runner copies the card it used into
every execution folder. For an execution written before the runner did this, the
evaluation falls back to `datasets/<run_id>/<dataset_id>/dataset_card.json`.

A missing dataset card, metadata file or Paper Skill does not stop the evaluation; the
report then has `dataset: null`, `comparability: "unknown"` or no `paper_reported`.

## How the verdict is reached

1. **Did it run?** Decided from the runner's `status`, without a model call.

   | Runner `status` | `verdict` | `failed_stage` | Agent 3 is asked to |
   |---|---|---|---|
   | `failed` | `failed` | `run` | fix the error in `error_summary` |
   | `timeout` | `failed` | `run` | make the default run finish quickly on a CPU |
   | `install_failed` | `failed` | `install` | fix the dependency list |
   | `invalid_spec` | `failed` | `spec` | provide an entry command or a `main.py` |
   | `error` | `inconclusive` | `runner` | nothing: the runner broke, not the code |
   | `succeeded` | continue with step 2 | | |

   For a failure in the `run` stage the suggestions also list the data files and columns
   that were actually in the data folder, taken from the dataset card.

2. **Are there metrics?** `metrics_raw` is flattened to `name -> number` (nested objects
   become dotted names). No numeric value, or a value that is NaN, infinite or null,
   gives `suspicious` without a model call. One exception: when Agent 3 declared
   `metrics_expected: false` for the codebase (it does not evaluate anything), a clean
   exit without metrics is `ok`.

3. **Can the numbers be compared with the paper?** From the dataset card's `mode`:

   | Card `mode` | `comparability` |
   |---|---|
   | `paper_dataset_subset` | `same_dataset_subset` |
   | `substitute_dataset` | `substitute_dataset` |
   | `synthetic` | `not_comparable` |
   | `none`, or no card | `unknown` |

   A trivial `baseline` is computed from the card's `label_stats`, preferring the test
   split: for class labels the share of the largest class and `1 / number of classes`;
   for a numeric target its variance (the mean squared error of predicting the mean).

4. **Are the numbers plausible?** One Gemini call (temperature 0) sees the purpose, the
   metrics, the end of the program's output, the dataset summary, `comparability`, the
   baseline, and the paper's results and experiments sections with an id on every fact.
   It answers `ok` or `suspicious`, a reason, suggestions, and the ids of the facts that
   report the matching numbers.

Checks on the model's answer:

- A verdict other than `ok` or `suspicious` is treated as `suspicious`.
- `comparability` is never taken from the model.
- A cited fact id that is not in the Paper Skill is dropped. For the ids that remain the
  code attaches the fact text, its section and the paper's own `quote`, so a reported
  number can be followed from the evaluation to the sentence in the paper.
- Suggestions are kept only for a `suspicious` verdict, as non-empty strings, at most five.

## Report (`evaluation_v1`)

| Field | Content |
|---|---|
| `run_id`, `execution_id`, `code_sha256`, `code_revision` | which code and which execution were judged |
| `execution_status` | the runner's status |
| `verdict` | `ok`, `suspicious`, `failed` or `inconclusive` |
| `needs_repair` | `true` for `failed` and `suspicious` |
| `failed_stage` | `install`, `run`, `spec`, `runner` or `null` |
| `reason` | one or two sentences |
| `suggestions` | what Agent 3 should check or change |
| `error_summary` | the runner's last traceback, passed on unchanged |
| `metrics`, `invalid_metrics` | usable numbers; names of values that are not finite |
| `metrics_expected` | what Agent 3 declared for this codebase (`true`, `false`, or `null` when not declared) |
| `comparability`, `baseline` | see step 3 |
| `paper_reported` | per fact: `fact_id`, `metric`, `value`, `paper_id`, `resource`, `section`, `text`, `quote` |
| `dataset` | `dataset_id`, `mode`, `source`, `task`, `files` (path, format, split, rows, columns), `notes` |
| `evaluated_by` | `rules` or `llm` |
| `prompt_version`, `model` | set when the model was called |
| `created_at` | UTC timestamp |

The report is the feedback for Agent 3: `needs_repair`, `suggestions`, `error_summary`
and `dataset.files` are the parts a revision needs. It is stored outside
`generated/<run_id>/` because the runner copies that folder into the sandbox and hashes
it; an extra file there would change `code_sha256`.

A real report for the runner's `crash` fixture (rules only, no model call):

```json
{
  "schema_version": "evaluation_v1",
  "run_id": "crash",
  "execution_id": "20261201T000349-274443",
  "execution_status": "failed",
  "verdict": "failed",
  "needs_repair": true,
  "failed_stage": "run",
  "reason": "The program exited with an error. (program exited with code 1)",
  "suggestions": ["Fix the runtime error shown in error_summary."],
  "error_summary": "Traceback (most recent call last):\n  File \"main.py\", line 8, in <module>\n ...\nValueError: expected column 'label' in data/train.csv",
  "metrics": {},
  "comparability": "unknown",
  "baseline": null,
  "paper_reported": [],
  "dataset": null,
  "evaluated_by": "rules",
  "prompt_version": null
}
```

## Calling it from the backend

The pipeline code runs in the same service, so it calls the function directly:

```python
from .result_evaluator import evaluate_execution

report = evaluate_execution(run_id, execution_id, llm=llm)
if report["needs_repair"]:
    ...  # give the report to the Writer: reason, suggestions, error_summary, dataset["files"]
```

- Call it after the runner has returned the finished result (`wait: true`); the function
  reads `result.json` from disk.
- `execution_id` may be omitted; the newest execution of the run is then used.
- `llm` is optional. Passing the pipeline's `LLMClient` avoids creating a second client.
  The model is called only for a run that succeeded with metrics.
- It raises `FileNotFoundError` (unknown run or execution), `ExecutionNotFinished`
  (no result yet) and `ValueError` (unsafe id); a failed model call raises whatever
  the client raises. A caller that must not stop on these should catch `Exception`
  and fall back to the runner's status.
- A revised codebase has its own `run_id`: evaluate each execution under the `run_id`
  it ran with.

## API

`POST /evaluations` on the agent backend (port 8000):

```bash
curl -sS -X POST http://localhost:8000/evaluations \
  -H "Content-Type: application/json" \
  -d '{"run_id": "4b65afb6efab"}'
```

`execution_id` is optional; without it the newest execution of the run is evaluated.
The call returns the report and stores it. Calling it again evaluates again and
replaces the stored report.

| Code | When |
|---|---|
| `200` | report returned |
| `404` | unknown run or execution |
| `409` | the execution has not finished |
| `422` | an id with characters other than letters, digits, `_` and `-` |
| `500` | the model call failed |

A failed or metric-less execution needs no model call, so it can be evaluated without
Google credentials.

Log line, one per evaluation:

```text
Evaluation run=text_clf execution=20261201T000341-faa639 status=succeeded verdict=ok evaluated_by=llm prompt=result_eval_v1
```

## Tests

```bash
cd backend && uv sync && uv run pytest -q tests/test_result_evaluator.py
```

29 tests, no model call. The execution results and the dataset card in
[backend/tests/fixtures/agent4/](../backend/tests/fixtures/agent4/) are real output of
the Code Runner and the Dataset Agent; the README in that folder lists the commands
that produced them.

## Limits

- The evaluation judges one short run on a small dataset. `ok` means the code appears
  to work, not that it reproduces the paper.
- On synthetic data only the trivial baseline is a reference; the paper's numbers are
  shown for context and are not compared.
- The plausibility check is a model judgment and has not been evaluated against
  labelled cases.
