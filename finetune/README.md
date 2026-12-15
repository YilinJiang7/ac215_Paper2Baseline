# finetune: supervised fine-tuning of the unit summarizer

Fine-tunes Gemini 3.5 Flash-Lite on Vertex AI to summarize one paper unit (a section or subsection) the way the teacher model, Gemini 3.8 Flash, does. This is step 2 of the redesigned Agent 1. Training pairs are teacher labels in the `unit_v1` format. The tuned model is served from its own Vertex AI endpoint. Agent 1 uses it by default; `AGENT1_UNIT_MODEL` on the paper processor switches to another model.

This folder is new in Milestone 3. Design, formats and versions: [docs/agent1_ms3_design.md](../docs/agent1_ms3_design.md).

## Why these settings

| Setting | Value | Reason |
|---|---|---|
| Base model | `gemini-3.5-flash-lite` | Cheapest tunable Gemini still available: $0.003 per 1K training tokens, compared with $0.01 for 3.5 Flash. Gemini 2.5 models retired on 2026-10-20. 3.5 Flash-Lite is available until at least 2027-07-21. |
| Location | `us` | Gemini 3.x tuning runs only on the `us` / `eu` multi-region endpoints, not `us-central1`. The console cannot submit 3.x tuning jobs, so we use the SDK. |
| Method | PEFT adapter (LoRA), adapter size 4 | Small dataset; a larger adapter would overfit. |
| Epochs | 2 | Small dataset; checked against validation loss. |
| Thinking | `MINIMAL` at inference | Tuned models learn the task without a thinking trace, as the tuning docs recommend for Gemini 3 and later. |

## Data

Each training example is one unit: the system instruction is `agent1/src/agent1/prompts/unit_v1.txt`, the user turn is `build_unit_prompt()` output, and the model turn is the teacher's cleaned JSON output (`summary`, `facts`, `secondary_tags`). Prompt and schema come from the shared `agent1` package, so labelling, tuning and inference use identical text.

Papers are assigned by `finetune_data/dataset/finetune-v1/split.json`. Test papers are dropped, so they stay unseen for evaluation. On the 30 dataset papers, step 1 gives 212 train, 56 val and 61 test units. One train unit's teacher label failed, so the tuning files hold 211 train and 56 val examples.

## Labels, gold set and versioning

- `src/label_units.py` labels every step 1 unit with the teacher (Gemini 3.8 Flash, thinking HIGH, prompt `unit_v1`) using 8 workers with retries. It resumes from existing outputs and writes `_run.json` with the model, prompt version and git commit. Result: 328 of 329 units (one CQL unit failed on control characters in its math text and is left out).
- `src/gold_set.py` (`select`, `sheet`, `finalize`) picks 12 test-paper units, exports a review sheet and stores the hand-checked labels under `datasets/finetune-v1/eval/unit_v1/`: 118 of 120 facts supported, 10 of 12 summaries accepted.
- The dataset, units, labels and tuning files are tracked with DVC ([dvc.yaml](../dvc.yaml)); `dvc pull` at the repository root fetches them. Avoid `dvc repro`: it reruns teacher labelling ([versioning reference](../docs/OPERATIONS.md#data-and-prompt-versioning)).

## How to run

One-time setup (each person, in a browser):

```bash
gcloud auth login
gcloud auth application-default login
gcloud config set project paper2baseline
uv run wandb login
```

Smoke test: real unit inputs with dummy outputs. This checks permissions, data format, example lengths and region before labels exist:

```bash
uv run python src/build_jsonl.py --smoke-step1 <step 1 output dir> --upload
uv run python src/tune.py submit --smoke --dry-run
uv run python src/tune.py submit --smoke
uv run python src/tune.py wait <job_name>     # polls, then logs the job to W&B
```

Length pilot (teacher on 3 train papers, two length settings; chose `unit_v1`'s length rule):

```bash
uv run python src/pilot.py --step1 <step 1 output dir> --out <dir>
```

Real run:

```bash
uv run python src/build_jsonl.py --labels gs://paper2baseline-data-2026/datasets/finetune-v1/labels/unit_v1/ --upload   # or a local file or folder
uv run python src/tune.py submit
uv run python src/tune.py wait <job_name>
uv run python src/tune.py ask <endpoint> "<build_unit_prompt() output>"
```

Each submit writes `runs/<display_name>.json` with the job name, data URIs and hyperparameters, so any run can be repeated.

`wait` and `log` create one W&B run per tuning job (id `tune-<job id>`; logging again updates it) with the train and eval loss and next-token accuracy per epoch, read from the job's `metrics.json`, plus token counts, duration and the endpoint. The job runs on Google's side, so it continues if your machine sleeps; run `log <job_name>` afterwards to record it.

Smoke test result (2026-11-07): 16 train and 4 val examples, 36,934 billable tokens. Data validation passed, the job took 2h03m (almost all of it fixed overhead), it created a tuned endpoint, and the endpoint returned valid `unit_v1` JSON for an unseen test-paper unit in about 4 seconds.

## Results

| Run | Tuning job | Data | Validation loss | Validation next-token accuracy | Job time |
|---|---|---|---|---|---|
| `summarizer-v1-20261109-0442` (submitted with `tune.py`) | `6959540267426775040` | 211 train, 56 val | 0.457 → 0.379 | 0.892 → 0.898 | 14 min |
| `summarizer-v1-20261110-0341` (Vertex AI pipeline, [pipeline/](../pipeline/)) | `6690027977226321920` | same files | same at every step | same | 15 min |

The first run was evaluated at `projects/959795059814/locations/us/endpoints/9195822673509220352`. That legacy serving endpoint later returned 404. On December 12, serving for the same model version 1 / checkpoint 2 was restored at `projects/959795059814/locations/us/endpoints/8538156390424772608`, which is now Agent 1's default. See [the deployment evidence](../docs/milestone5/README.md). The pipeline run used the same files and settings and logged identical training and validation loss at every step, so it reproduces the first run. W&B runs: `tune-6959540267426775040` and `tune-6690027977226321920` in `ylesia2002-harvard-university/paper2baseline`. Base vs tuned results: [docs/hezi_evaluation.md](../docs/hezi_evaluation.md) and the [operations reference](../docs/OPERATIONS.md) (training, evaluation and pipeline).

## Storage (GCS)

```
gs://paper2baseline-data-2026/
  datasets/finetune-v1/vertex/unit_v1/   train.jsonl, val.jsonl, stats.json for the real run
  scratch/smoke/vertex/unit_v1/          smoke-test data, never mixed into finetune-v1
```

## Development note

On a Mac with iCloud Desktop sync, keep `.venv` outside the synced folder (see `agent1/README.md`).
