# Writer and reviewer

Code generation now performs one Writer → Reviewer/edit pass:

1. Select Writer resources from the relevant paper skills.
2. Writer returns complete files for the requested experiment.
3. Reviewer selects its own resources using the draft and each skill's discovery metadata.
4. Load those resources; Reviewer completes missing code and returns the entire edited codebase.

The prompts are versioned under `backend/src/prompts/code/`. They require complete
implementations within the user's requested scope, consistent dependencies and
entry points, and explicit assumptions when paper evidence is incomplete.
Missing external inputs must be configurable and validated rather than invented.
No training, deployment or milestone restrictions are embedded in these prompts.

The normal backend `/pipeline` route invokes this automatically when generation
runs. Writer and Reviewer use the existing configured backend LLM provider/model.
This adds two model calls to the earlier resource-selection + generation flow.
There is one edit pass and no unbounded revision loop.

The generated download contains final files plus:

- `_writer_draft.json`: the initial Writer bundle, before Reviewer edits.
- `_review.json`: changes, unresolved issues, Reviewer resource selection and Python syntax errors.
- `_generation_metadata.json`: model/provider, prompt versions and the review record.

`review.status` is `needs_attention` if unresolved issues or Python syntax errors
remain; otherwise it is `reviewed`. This means a review pass completed, not that
the generated program passed execution or reproduced the paper. The backend only
parses Python syntax; it never executes generated code. The frontend displays
Reviewer changes and any outstanding issues.

Offline verification from `backend/`: `python -m pytest -q`. Tests cover complete
flow, independent resource selection, final-file persistence, unresolved issues,
syntax errors, unsafe paths and incomplete Reviewer responses.

## Live smoke check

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
