# finetune: supervised fine-tuning of the chunk summarizer

Fine-tunes Gemini 3.5 Flash-Lite on Vertex AI to summarize one paper chunk the way our teacher model does. The training pairs come from `finetune_data/` (chunk → teacher summary). The tuned model is served from its own Vertex AI endpoint, and the backend can switch to it through an environment variable.

This folder is new in Milestone 3.

## Why these settings

| Setting | Value | Reason |
|---|---|---|
| Base model | `gemini-3.5-flash-lite` | Cheapest tunable Gemini still available: $0.003 per 1K training tokens, compared with $0.01 for 3.5 Flash. Gemini 2.5 models retired on 2026-10-20. 3.5 Flash-Lite is available until at least 2027-07-21. |
| Location | `us` | Gemini 3.x tuning runs only on the `us` / `eu` multi-region endpoints, not `us-central1`. The console cannot submit 3.x tuning jobs, so we use the SDK. |
| Method | PEFT adapter (LoRA), adapter size 4 | Small dataset; a larger adapter would overfit. |
| Epochs | 2 | Small dataset; checked against validation loss. |
| Thinking | `MINIMAL` at inference | Tuned models learn the task without a thinking trace, as the tuning docs recommend for Gemini 3 and later. |

## Data contract

The task, unit format, label record and versions are defined in [docs/agent1_ms3_design.md](../docs/agent1_ms3_design.md). `build_jsonl.py` and `prompts/summarize_chunk_v1.txt` still use an earlier placeholder format (one prose summary per chunk) for the smoke test only, and will move to `unit_v1`.

Papers are assigned by `finetune_data/dataset/finetune-v1/split.json`. Test papers are dropped, so they stay unseen for evaluation.

## How to run

One-time setup (each person, in a browser):

```bash
gcloud auth login
gcloud auth application-default login
gcloud config set project paper2baseline
wandb login
```

Smoke test with 20 fake examples. This checks permissions, data format and region before real data exists:

```bash
uv run python src/build_jsonl.py --fake --upload
uv run python src/tune.py submit --smoke --dry-run
uv run python src/tune.py submit --smoke
uv run python src/tune.py wait <job_name>
```

Real run:

```bash
uv run python src/build_jsonl.py --labels labels.jsonl --upload
uv run python src/tune.py submit
uv run python src/tune.py wait <job_name>     # polls, then logs the job to W&B
uv run python src/tune.py ask <endpoint> "chunk text"
```

Each submit writes `runs/<display_name>.json` with the job name, data URIs and hyperparameters, so any run can be repeated.

## Storage (GCS)

```
gs://paper2baseline-data-2026/
  datasets/finetune-v1/vertex/   train.jsonl, val.jsonl, stats.json for the real run
  scratch/smoke/vertex/          fake smoke-test data, never mixed into finetune-v1
```
