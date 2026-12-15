# ML workflow: retraining the Agent 1 unit summarizer

Agent 1 step 2 summarizes every unit of an uploaded paper with a fine-tuned
`gemini-3.5-flash-lite` (the student), trained on labels from `gemini-3.8-flash`
(the teacher). The deployed model is the one in the Kubernetes ConfigMap
`approved-model` (`AGENT1_UNIT_MODEL`), currently v1. This document describes how a
new model is trained, checked and proposed without anyone editing the code.

```
trigger ─► new data ─► step 1 ─► teacher labels ─► tuning files ─► tune ─► evaluate ─► gate ─┬─► candidate ─► shadow test ─► production
(GitHub)                                                                                     └─► blocked: v1 keeps serving
```

| Part | Where |
|---|---|
| Trigger | `.github/workflows/retrain.yml` |
| Pipeline | `pipeline/pipeline.py` (Vertex AI Pipelines), submitted by `pipeline/run.py` |
| New data | `finetune/src/retrain_data.py` |
| Labels for a new dataset | `finetune/src/retrain_labels.py` (runs `label_units.py` without touching `finetune-v1`) |
| Evaluation | `finetune/src/evaluate_step.py`, running `evaluate.py` and `judge_evaluation.py` |
| Quality gate | `finetune/src/gate.py` |
| Model record | `finetune/src/model_registry.py`, `gs://paper2baseline-data-2026/models/unit_summarizer/current.json` |
| Shadow test and promotion | `.github/workflows/shadow-deployment.yml` and `finetune/src/shadow_deployment.py` |

## Why retrain

v1 was trained once, on 211 units from 30 papers in three fields. It keeps serving
unless something makes a new model worthwhile:

- **The code changed what the model must do.** The model is trained for one unit
  prompt (`unit_v1`) and one way of cutting papers into units. A new prompt or a
  new step 1 makes the old model mismatched. Step 1 already moved from
  `outline_v1` (v1's training data) to `outline_v2`.
- **Users brought new papers.** Papers uploaded to the app are new training data
  from the fields people actually use. The teacher labels them, as it labelled
  the original 30.

## Triggers

| Trigger | Condition | Runs on |
|---|---|---|
| Code | A push that changes `agent1/src/agent1/unit_prompt.py`, `outline.py`, `units.py`, `finetune/src/label_units.py`, `build_jsonl.py`, `tune.py` or `dvc.lock` | `main`, `milestone5` |
| Data | Every six hours, check for **25** eligible papers (`RETRAIN_EVERY`) uploaded after the latest `trained_until` across production and rejected candidates | `main` (the default branch) |
| Manual | `workflow_dispatch`: retrain, report counts, evaluate an existing endpoint, or run `shadow-check` | GitHub must register the workflow on the default branch; dispatch can select `main` or `milestone5` |

No retraining starts while a candidate is waiting for its shadow test, so a
candidate is never replaced before it has been tested. 25 papers is roughly 275
new units, more than the 211 v1 was trained on; a smaller batch would cost a
tuning job for little new data.

## New data

`retrain_data.py build` makes a new dataset folder `datasets/finetune-r<UTC stamp>/`:

- the PDFs of the production model's dataset plus each new paper;
- `split.json`: the old assignments unchanged, every new paper in `train`. The
  6 test papers and their 61 units never change, so every model is scored on
  the same test set;
- `round.json`: base dataset, new papers, `trained_until`.

A paper counts as new if the app processed it successfully
(`runtime/skills/<id>/manifest.json` exists), it was uploaded after the
production model's `trained_until`, and it is not already in the dataset. The
check compares the PDF's sha256 and the title, which catches a re-upload of a
dataset paper even as a different file. One of the app's uploads so far is
TD3+BC, a test paper; the check keeps it out of training.

The MS3 data steps then run on the new folder: step 1 builds units with the
current code, the teacher labels every unit without a label, and the tuning
files are written for the folder. If the previous dataset already has units and
labels for the current outline and unit versions, they are copied, and only the
new papers cost model calls. The first round after the `outline_v2` change
rebuilds every paper.

## Evaluation and quality gate

The evaluation step runs the existing evaluation scripts unchanged, comparing
base and the new model on the fixed 61 test units: deterministic checks (schema,
quotes, tags against the teacher) and an LLM judge (`gemini-3.8-flash`) for
faithfulness, coverage and fact support. Results go to
`gs://paper2baseline-data-2026/evaluations/unit_summarizer/<stamp>-<endpoint id>/`.

The gate passes only if **every** check holds:

| Check | Source | Threshold | v1 | base |
|---|---|---|---|---|
| Output success rate (all units) | `summary.json` | ≥ 0.95 | 1.00 | 0.98 |
| Fact quotes found in the source | `summary.json` | ≥ 0.75 | 0.80 | 0.81 |
| Facts supported by the source (judge) | `judge_summary.json` | ≥ 0.93 | 0.97 | 0.99 |
| Summary faithfulness (judge, 1–5) | `judge_summary.json` | ≥ 4.5 | 4.88 | 4.87 |
| Key detail coverage (judge, 1–5) | `judge_summary.json` | ≥ base, same run | 3.97 | 3.82 |
| Tag F1 against the teacher | `summary.json` | ≥ base, same run | 0.51 | 0.46 |
| Judge errors | `judge_summary.json` | = 0 | 0 | 0 |

The success rate counts every unit. The other checks use the units where both
models answered (`paired_successes`), so the comparison is fair. The first four
are a floor on quality. The two "≥ base" checks require the fine-tuned model to
be better than not fine-tuning; base runs in the same evaluation anyway, so this
costs nothing extra. The fixed thresholds sit a little below v1 because 61
units and a single LLM judge are noisy. Without that margin, a model as good as v1 could be
blocked by chance. A missing value fails its check. The decision is saved as
`gate.json` next to the results.

v1 passes on its saved results (`docs/hezi_test_evaluation_results.json`); the
test `finetune/tests/test_retraining.py::test_gate_passes_v1_on_saved_results`
checks this.

## Candidate and promotion

The shared registry is
`gs://paper2baseline-data-2026/models/unit_summarizer/current.json`.
The retraining pipeline (Ylesia) registers a passing model only when `candidate`
is empty. The shadow and promotion workflow (Hezi) records the decision,
clears the candidate, and moves an outgoing production model or a rejected
candidate to `history`. Registry writes use a GCS object-generation precondition.
The example below shows the initial registry before any candidate decisions.

```json
{
  "production": {
    "endpoint": "projects/959795059814/locations/us/endpoints/8538156390424772608",
    "trained_until": "2026-11-09T04:42:00+00:00",
    "dataset_uri": "gs://paper2baseline-data-2026/datasets/finetune-v1",
    "evaluation": "docs/hezi_test_evaluation_results.json",
    "promoted_at": "2026-11-09T04:54:21+00:00"
  },
  "candidate": null,
  "history": []
}
```

A candidate entry includes `endpoint`, `trained_until`, `created_at`,
`dataset_uri`, `new_papers`, `evaluation` and `gate`. The first 10 distinct,
successfully processed PDFs uploaded after `candidate.created_at` form the
shadow cohort. The workflow excludes the candidate's listed training papers
and uses the same extracted units and production summarization code for both
endpoints. Users continue to receive the production model's output during
evaluation. The workflow stores each completed paper's scores in the candidate
record so retries can resume the same cohort.

| Metric | Minimum improvement |
|---|---:|
| Summary faithfulness (1–5) | +0.2 |
| Key detail coverage (1–5) | +0.2 |
| Fact support rate | +5 percentage points |
| Output success rate | +5 percentage points |

The candidate passes when any metric reaches its improvement threshold and all
four metrics are at least as high as production. The source-only rubric in
`eval_shadow_judge_v1.txt` scores units where both models returned an output.
It evaluates extracted facts and summaries against the paper text. Output
success uses all attempted units and averages the ten paper rates equally. An undefined metric
blocks promotion. The workflow writes the completed comparison to
`models/unit_summarizer/shadow/<run_id>/report.json` in the same bucket for
both pass and fail results. The record for a promoted or rejected model
includes the report URI.

On a pass, the workflow updates `approved-model`, rolls out `paper-processor`,
waits for readiness, and moves the candidate to `production`. A failed rollout
triggers an attempt to restore the previous endpoint and roll it out again.
A failed quality comparison records the rejection in history and clears the
candidate. The next scheduled retraining attempt waits for 25 uploads newer
than the rejected candidate's training cutoff. Because `pipeline_version()`
includes the model, cached Paper Skills are rebuilt on their next request.

The workflow runs every six hours on the default branch and can also be
dispatched there. Set `GCP_SHADOW_SERVICE_ACCOUNT` in GitHub Actions to enable it.
That identity needs Workload Identity Federation, read access to uploads and
skill manifests, read/write access to the registry and report path, Vertex prediction access
for both models and the judge/outline models, and GKE access. In the application
namespace it needs get/patch on `configmap/approved-model` and get/patch and
list/watch access to deployments for the `paper-processor` rollout.

With a pending candidate, run **Actions → Retrain → Run workflow** on
`main` or `milestone5` with `mode=shadow-check` for an evaluation only. It uses
`GCP_RETRAIN_SERVICE_ACCOUNT`, checks both endpoints with synthetic input, and
evaluates the cohort when 10 papers are available. This mode writes the shadow
report and leaves the deployment endpoint and candidate decision untouched.

To apply the decision, run **Actions → Shadow deployment → Run workflow** on
`main` or wait for the scheduled run. The workflow reuses saved scores for
the same cohort and rubric. It runs `shadow_deployment.py --apply` only after
the comparison returns `passed` or `rejected`.

### Live verification on December 15, 2026

The [manually triggered run](https://github.com/YilinJiang7/ac215_Paper2Baseline/actions/runs/49668392231)
used the saved scores for 10 papers under the source-only rubric.
The candidate scored lower on summary faithfulness and fact support
([full comparison](../README.md#7-ml-workflow)). The workflow recorded
`rejected` in `history`, set `candidate` to `null` and kept the production
endpoint unchanged. The next scheduled training check can now proceed.

## Run it

From `pipeline/` (your own credentials, or the workflow's service account):

```bash
uv run python run.py --compile-only                                   # check the pipeline compiles
uv run python run.py                                                  # retrain now
uv run python run.py --evaluate-only projects/959795059814/locations/us/endpoints/8538156390424772608
uv run python run.py --evaluate-only projects/959795059814/locations/us/endpoints/8538156390424772608 \
  --gate-override summary_faithfulness_mean=4.95                      # the same model, blocked
```

From `finetune/`:

```bash
uv run python src/retrain_data.py check --min-new 25    # what the data trigger sees (read only)
uv run python src/model_registry.py show                 # current.json
uv run python src/model_registry.py init                 # once: production = v1
uv run python src/gate.py --evaluation <local dir or gs:// evaluation>
```

The pipeline image must contain the current code. The workflow builds it for each
commit. By hand: see `pipeline/README.md`.

## Cost

A retraining round makes teacher calls for each unit without a label (about 11
per paper; the first round after the outline change labels every paper), one
tuning job (v1's ran in about 12 minutes), and an evaluation of about 120
inference and 120 judge calls. An evaluate-only run costs only the evaluation.

## Limitations

- Papers users upload become training data. They are mostly public arXiv
  papers, but this is stated here and in the README.
- The teacher labels are not reviewed by people, so a new model learns the
  teacher's mistakes as well. The gate compares with the teacher and a judge
  from the same model family.
- The test set is small (61 units, 6 papers in three fields). It cannot show
  how a model does on fields it does not cover. The shadow test on real uploads
  partly covers that gap.
- The December 15 run verified the rejection path. It did not exercise the
  scheduled trigger, a production rollout or a rollback.
