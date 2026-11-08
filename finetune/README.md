# finetune: supervised fine-tuning of the unit summarizer

Fine-tunes Gemini 3.5 Flash-Lite on Vertex AI to summarize one paper unit (a section or subsection) the way the teacher model, Gemini 3.8 Flash, does. This is step 2 of the redesigned Agent 1. Training pairs are teacher labels in the `unit_v1` format. The tuned model is served from its own Vertex AI endpoint, and the backend can switch to it through an environment variable.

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

Papers are assigned by `finetune_data/dataset/finetune-v1/split.json`. Test papers are dropped, so they stay unseen for evaluation. On the 30 dataset papers, step 1 gives 212 train, 56 val and 61 test units.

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

Smoke test result (2026-11-07): 16 train and 4 val examples, 36,934 billable tokens. Data validation passed, the job took 2h03m (almost all of it fixed overhead), it created a tuned endpoint, and the endpoint returned valid `unit_v1` JSON for an unseen test-paper unit in about 4 seconds. Plan the real run with several hours of buffer.

## Storage (GCS)

```
gs://paper2baseline-data-2026/
  datasets/finetune-v1/vertex/unit_v1/   train.jsonl, val.jsonl, stats.json for the real run
  scratch/smoke/vertex/unit_v1/          smoke-test data, never mixed into finetune-v1
```

## Development note

On a Mac with iCloud Desktop sync, keep `.venv` outside the synced folder (see `agent1/README.md`).
