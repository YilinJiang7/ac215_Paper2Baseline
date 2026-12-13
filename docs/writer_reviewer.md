# Writer and reviewer

The backend `/pipeline` route uses this loop when no suitable repository is found:

1. The Writer selects paper resources and generates the initial code bundle.
2. The backend checks Python syntax and the artifact contract. The Reviewer
   independently selects paper evidence for the current draft and returns
   actionable findings and external blockers.
3. When there are actionable or static findings, the Writer gets the draft,
   feedback, and paper evidence and returns a complete revised bundle.
4. The Reviewer checks the resulting draft after every revision. The loop
   allows two Writer revisions and up to three reviews. It stops early if
   there are no actionable or static findings. External blockers alone are
   reported without triggering a revision.

The prompts are versioned under `backend/src/prompts/code/`. The Writer
produces all code versions, including the one saved for download.

New generated Python bundles use root-level `main.py` as the experiment entry
point and `pyproject.toml` as the source of runtime dependencies. The README
documents the experiment arguments and inputs. With uv available, run these
commands from the extracted ZIP directory:

```sh
uv sync --no-dev --no-install-project
uv run --no-sync python main.py --help
```

The API response and `_generation_metadata.json` include an `artifact` object
with the relative entry point and dependency file, install and run argument
arrays, and the declared Python version range and dependencies when available.
The top-level `entry_command` is the Runner's argument array, such as
`["python", "main.py", "--split", "test"]`. The local `artifact.run_command`
includes the same arguments and adds the uv prefix. Generated bundles include
`_p2b_data.py`. For experiments using prepared data, the generated entry point
uses this helper to resolve inputs under `P2B_DATA_DIR` and report missing
paths or columns. Bundled samples require an explicit local `--demo` invocation.
An invalid or missing entry command is sent back to the Writer for revision.

For experiments with evaluation, the generated code writes its computed
metrics to `metrics.json` in the project working directory. The Reviewer
follows the entry command to check that the evaluation path writes the file.
Agent 4 verifies the file and its contents during execution.

The ZIP also contains `_writer_draft.json` and `_review.json`. The latter
records Writer changes, the revision count, per-review feedback, and final
findings. The frontend shows final findings, including unresolved issues,
Python syntax errors and `artifact_errors`. Any unresolved
issue, syntax error or artifact error sets `review.status` to
`needs_attention`. Static checks cover the root entry point, documented
commands and dependency declaration syntax. Dependency resolution, import
coverage and experiment execution require runtime verification.

Offline verification from `backend/` uses `uv run pytest -q`. The tests cover
the generation flow, ZIP contents, invalid dependency declarations, missing
entry points, unsafe paths and incomplete reviewer responses.

## Agent 4 validation and repair

Docker Compose connects the backend, Dataset Agent, and Runner through the
shared data volume. Configure both `DATASET_AGENT_URL` and `RUNNER_URL` when
running the backend outside Compose. The backend waits for the validation
result as part of `POST /pipeline`. Adjust `AGENT4_REQUEST_TIMEOUT` for slower
runs; the frontend's nginx waits up to 3600 s (`frontend/nginx.conf.template`).

For a generated bundle, Agent 4 prepares one dataset and runs the bundle once.
Each completed execution goes to the Evaluator. A runtime, dependency, entry-spec, timeout, or required-metrics failure can trigger one Writer repair. For successful runs, the Evaluator can also request a repair based on the reported metrics. If evaluation fails, the backend uses the Runner checks. The Writer gets the original files, paper evidence,
dataset card, structured execution result, and any available evaluation report, including the verdict and suggestions. The dataset card supplies actual file paths and column names. The revised bundle passes static checks before it goes directly
to the Runner with the same dataset. The loop ends after the second execution
or earlier if the first succeeds or a service or repair fails.

The response includes `code_result.validation` with the dataset card, execution
attempts, evaluation reports or errors, and final status. The first bundle starts a new
`experiment_id`. The repaired bundle keeps that experiment ID and records a
new `run_id`, its `parent_run_id`, `code_revision`, and
`feedback_execution_id`. Both ZIPs remain downloadable by their own IDs.
`code_result.generated` points to the latest bundle with a returned execution
result. If the second request fails before a result is available, the response
keeps the first bundle there and reports the candidate as `revised_run_id`.

Agent 4 validation checks execution and, when expected, the presence of a
metrics object. The dataset card identifies synthetic data and paper-data
subsets so the execution results can be interpreted in context.

## Historical smoke check for the single-pass reviewer

Run `4b65afb6efab` used `gemini-3.8-flash` and the existing paper skill
`88ea9452a3e0` for a scoped standard-library replay-buffer utility. Writer and
Reviewer both selected the `training` and `implementation` resources. Reviewer
modified `src/replay_buffer/buffer.py` and `tests/test_buffer.py`, and added
`tests/test_cli.py`. All final Python files parsed, and no TODO, FIXME or
NotImplementedError markers remained. The generated program was not executed.

The Reviewer also reported a note about omitted future prioritization schemes
under `unresolved`; consequently the run is conservatively marked
`needs_attention`, not automatically approved. Inspect the full draft, final
files and review under
`finetune/data/writer-review-smoke/generated/4b65afb6efab/`.
