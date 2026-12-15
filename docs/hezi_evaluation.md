# Agent 1 step 2 evaluation

This harness evaluates only unit summarization, holding the original `outline_v1`
inputs and `unit_v1` prompts fixed. It does not rerun outline extraction or train
models. It supports 12 human-reviewed gold units and the complete 61-unit test
set from the same six held-out papers. Gold is a subset of Test, not an independent
test population.

## Run

From `finetune/`, in an environment with the project's dependencies and Google ADC:

```bash
uv run python src/evaluate.py --validate-only --out data/evaluation/input-check-new
uv run python src/evaluate.py --out data/evaluation/gold-new
uv run python src/judge_evaluation.py --evaluation data/evaluation/gold-new
uv run python src/log_evaluation.py --evaluation data/evaluation/gold-new
```

For the full test set:

```bash
uv run python src/evaluate.py --dataset test --workers 4 --out data/evaluation/test-new
uv run python src/judge_evaluation.py --evaluation data/evaluation/test-new --workers 8
uv run python src/log_evaluation.py --evaluation data/evaluation/test-new --name "Base vs Tuned on Test"
```

The Test loader verifies all non-skipped test units have exactly one teacher
label and never loads training/validation papers. Teacher references are NOT
human gold. Tag agreement metrics are named `teacher_tag_*`, and semantic
reference coverage is `teacher_fact_agreement_coverage_rate`, not gold recall.
The separate `eval_test_judge_v1` rubric requires checking references against
the source and evaluates faithfulness/detail coverage against the source text.
Shared input/schema keys such as `gold_output` and `gold_fact_checks` are legacy
internal names; `reference_kind=teacher`, the rubric, tables and exported metric
names explicitly distinguish these unreviewed references from human gold.
Inference failures can be retried with the original command plus `--resume`;
successful outputs are reused and all attempts are preserved. Judging must start
only after inference is complete; the resume guard prevents changing predictions
after judging begins. Each model sees the same concurrency conditions within a
run; latency across runs with different worker counts is not directly comparable.
`request_history` counts every inference attempt, including failed retries;
`all_attempts` retains the latest result per model/unit for compatibility. Paired
quality metrics use only units where both models returned valid outputs.

The first command reads data without model inference. The second makes two
requests per unit (base and tuned). The third makes one judge request per
successful candidate, with four workers by default. The fourth only uploads
saved outputs to W&B. Inference directories must be new to prevent overwriting
results. Re-running the judge skips successful judgments and retries failures;
it refuses changed inputs, predictions or rubric. The upload script supports
`--mode offline`, `--entity`, `--project` and an optional `--base-url` API host.

Models used for the reported evaluation: `gemini-3.5-flash-lite` and
`projects/959795059814/locations/us/endpoints/9195822673509220352`.
Both use temperature 0 and MINIMAL thinking. Tuned requests are routed to `us`.
The original model version 1 / checkpoint 2 is now served at `projects/959795059814/locations/us/endpoints/8538156390424772608` after endpoint recovery; the historical results below retain their original endpoint identifier.
The judge is `gemini-3.8-flash`, temperature 0, HIGH thinking (this model rejected
MINIMAL). No model identities or variant labels are provided in the judge input.

For the development Mac, where the full lock contains an incompatible dependency,
the tested temporary environment can also run these scripts from the repo root:

```bash
export PYTHONPATH="$PWD/agent1/src"
/tmp/paper2baseline-eval-venv/bin/python finetune/src/evaluate.py --help
```

## Metrics and interpretation

- Success and schema-valid rates include request/parse failure counts separately.
- Quote validity is measured BEFORE cleaning: 5–40 normalized words must occur
  verbatim in the source unit. This is a mechanical check, not semantic support.
- Secondary-tag micro precision/recall/F1 uses the cleaned, deduplicated tags
  consumed by the application and the human-reviewed gold tags.
- Judge scores use the cleaned output consumed by downstream agents. Summary
  faithfulness and key-detail coverage have explicit 1–5 anchors in
  `finetune/src/prompts/eval_judge_v1.txt`.
- The judge also checks every retained candidate fact for semantic support and
  every gold fact for coverage in the candidate summary or facts. All fact indices
  must be present once, in order; incomplete judgments are rejected.
- Human review and missing-detail notes are provided alongside the source. The
  original teacher summary is not treated as a corrected reference answer.
- Compare paired-success summaries. Judge failures must not silently remove a
  difficult example from just one model. Undefined rates are `null`, not 100%.
- This is one small, human-selected gold sample and one automated judge from the
  teacher model family. Scores are descriptive estimates; they do not establish
  statistical significance or general superiority. Latency is a single observation
  per model per unit and can reflect regional serving differences.

## Saved evidence

Each inference directory contains inputs, exact prompts, model configuration,
input hashes, Git commit/dirty status, raw responses, token usage, per-unit metrics,
and summaries. Judge files add the rubric, raw judgments, explanations and paired
score differences. W&B uploads the comparison tables and an evaluation artifact
including these files and the evaluation source, so uncommitted evaluation code
is captured. Data stays in the ignored `finetune/data/` directory locally.

W&B destination: `ylesia2002-harvard-university/paper2baseline`. Use your own
authenticated account with project write access. No key belongs in the repository.

## Completed run: gold-12-v1

[Base vs Tuned on Gold — W&B run and downloadable artifacts](https://forge.coreweave.com/wandb/ylesia2002-harvard-university/paper2baseline/runs/kucwsbsd)
and [saved result summary](hezi_evaluation_results.json).
All 24 inference requests and 24 judge requests succeeded, yielding 12 paired units.

| Metric | Base | Tuned |
|---|---:|---:|
| Raw fact quote validity | 94.7% (72/76) | 86.2% (75/87) |
| Cleaned tag micro F1 | 0.577 | 0.582 |
| Mean inference latency | 2.84 s | 3.74 s |
| Judge summary faithfulness (1–5) | 4.83 | 4.75 |
| Judge key-detail coverage (1–5) | 3.83 | 4.00 |
| Judge gold-fact coverage | 55.0% | 66.7% |
| Judge support rate of retained facts | 100% (72/72) | 100% (75/75) |

On this sample, the tuned model covers more of the gold facts, but has lower raw
quote validity and higher observed latency. Faithfulness is slightly lower by the
automated judge. These results show tradeoffs, not a demonstrated general win.
The 100% support rates refer ONLY to facts retained after quote cleaning; they
are judge estimates and must not be described as raw factual accuracy.

In W&B, `model_metrics` is the compact comparison table; `comparison` contains
each source unit, human reference, raw model response and judge explanations.
The `evaluation-kucwsbsd` artifact contains the data and code snapshots.

## Completed run: Base vs Tuned on Test

[W&B run](https://forge.coreweave.com/wandb/ylesia2002-harvard-university/paper2baseline/runs/um6rfhrw)
and [saved Test summary](hezi_test_evaluation_results.json).

All 61 units from the six held-out papers were attempted. Base returned 60 valid
outputs; tuned returned 61. Base's `2107.09645:u5` produced repetitive Unicode
escapes and invalid JSON on both the initial request and one identical retry.
Those raw failed attempts remain in `prediction_attempts.jsonl`. There were 123
inference requests in total (62 base, 61 tuned); no further retries were made.
All 121 valid outputs were judged successfully. Quality comparisons below use
the 60 units on which BOTH models produced valid outputs.

| Metric on 60 paired units | Base | Tuned |
|---|---:|---:|
| Raw fact quote validity | 80.6% (158/196) | 79.5% (221/278) |
| Teacher-tag agreement micro F1 | 0.457 | 0.514 |
| Mean successful inference latency | 2.24 s | 2.68 s |
| Judge summary faithfulness (1–5) | 4.87 | 4.88 |
| Judge key-detail coverage (1–5) | 3.82 | 3.97 |
| Judge support rate of retained facts | 99.4% (157/158) | 96.8% (214/221) |
| Teacher-reference agreement/coverage | 41.1% | 52.6% |

The tuned model extracts more details and has higher agreement/coverage relative
to the teacher on this sample, with similar summary faithfulness, but lower
precision of retained facts under the judge and higher successful-call latency.
Teacher agreement is not human gold accuracy. The quality table excludes the one
invalid base unit; failure rates and both failed attempts are reported separately,
not silently discarded. Gold's 12 units overlap Test, so these runs are not two
independent test sets. Gold used one inference worker; Test used four. Do not
interpret cross-run latency differences as a model speed change.

## Offline tests

From the repository root with project dependencies available:

```bash
PYTHONPATH=agent1/src python -m unittest discover -s finetune/tests -p test_evaluate.py
PYTHONPATH=agent1/src python -m unittest discover -s finetune/tests -p test_judge_evaluation.py
```
