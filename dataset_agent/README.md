# Dataset Agent (Agent 4, dataset step)

Prepares a small dataset for one generated codebase, in the file layout and with the column names that code expects, and describes it in a dataset card. The Code Runner then copies the dataset into the run.

- Service name `dataset-agent`, port 8003.
- Reads `DATA_ROOT/generated/<run_id>/` and `DATA_ROOT/skills/<paper_id>/references/`.
- Writes `DATA_ROOT/datasets/<run_id>/<dataset_id>/`.
- Calls Gemini on Vertex AI (at most two calls per dataset) and the Hugging Face Hub.

It runs after Agent 3 has written the code and before the runner. A dataset is prepared once, for the first run, and reused in later revision rounds: a revised run has a new `run_id`, and the runner takes the parent's dataset through `dataset_run_id`.

## Steps

1. **Requirement: what the code reads.** Taken from, in order:
   - a `requirement` in the request,
   - `data_requirement` in Agent 3's `_generation_metadata.json` (Agent 3 does not write it at present, so the next source is used),
   - one model call that reads the run folder's README and Python files (`prompts/dataset_requirement_v1.txt`).
2. **Plan: where the data comes from.** One model call (`prompts/dataset_plan_v1.txt`) sees the requirement and what the Paper Skills say about the paper's datasets. It answers with a Hugging Face dataset, with a column mapping, or asks for generated data.
3. **Files.**
   - From the Hub: up to `DATASET_MAX_ROWS` rows per file, sampled from a shuffled window of the first `DATASET_SCAN_ROWS` rows, columns renamed and ordered as the code expects.
   - Generated: a seeded generator driven by the column schema (numbers, categories, text, image arrays).
4. **Card.** `dataset_card.json` is written next to the files.

The plan is checked before it is used, and anything doubtful becomes generated data:

| Situation | Result |
|---|---|
| Repository not on the Hub, private or gated | generated |
| No split given for an expected file | generated |
| Expected column missing after mapping, or a nested value (list, image) | generated, with the available columns in the card notes |
| Image or array data (`npz`) | generated, the model is not asked |
| The model cannot be reached or answers with an invalid plan | generated |
| The code reads no data files | card only, mode `none` |

Generated data is a stand-in for checking that the code runs end to end. Features depend on the label, with 20% of rows drawn from a random class, so a working model scores above chance but not perfectly. Scores on it cannot be compared with the paper's results. No model-written code is executed in this service.

## Requirement format

```json
{
  "needs_data": true,
  "task": "text classification",
  "dataset_name": "IMDb",
  "files": [
    {
      "path": "train.csv",
      "format": "csv",
      "split": "train",
      "columns": [
        {"name": "text", "type": "text"},
        {"name": "label", "type": "int", "role": "label"}
      ]
    }
  ]
}
```

- `format`: `csv`, `jsonl`, `parquet` or `npz`. Any delimited text file counts as `csv`, whatever its extension.
- Optional per `csv` file: `delimiter` (one character, default `,`; `"\t"` for a tab) and `header` (default `true`). With another delimiter than a comma, values are written unquoted, and the delimiter and line breaks inside a value become spaces, so code that splits each line works.
- Column `type`: `int`, `float`, `text`, `category` or `image`; `role`: `feature`, `label` or `id`.
- Optional per column: `classes` (names for a category), `shape` (for an image, e.g. `[28, 28]`). Image columns need the `npz` format, where each column is one array.
- `path` is relative to the data folder.

## Dataset card

`dataset_card.json` (`schema_version` `dataset_card_v1`):

| Field | Content |
|---|---|
| `run_id`, `dataset_id`, `created_at` | identity |
| `mode` | `paper_dataset_subset`, `substitute_dataset`, `synthetic` or `none` |
| `source`, `repo_id`, `config` | e.g. `huggingface:cornell-movie-review-data/rotten_tomatoes`, or `generated` |
| `column_mapping` | Hub column name to the name the code expects |
| `files` | per file: `path`, `format`, `split`, `delimiter` and `header` (csv only), `rows`, `bytes`, `columns`, `label_stats` |
| `requirement` | the requirement that was used, with its `source` (`request`, `metadata`, `inferred`) |
| `caps`, `seed` | row and size limits; the seed for generated data |
| `notes` | the model's reason, fallbacks taken, warnings such as a label with a single class |

`label_stats` holds, for each label column, either class counts (`{"kind": "classes", "counts": {"0": 1027, "1": 973}}`) or mean and variance for a numeric target. A chance or majority-class baseline can be computed from it without reading the data.

`mode` tells how far the result can be compared with the paper: the paper's own data (a subset), a different real dataset for the same task, or generated data.

## API

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | liveness |
| POST | `/datasets` | prepare a dataset for a run, or return the one it already has |
| GET | `/datasets/{run_id}` | card of the run's newest dataset |

`POST /datasets` body:

```json
{"run_id": "4b65afb6efab", "requirement": null, "force": false, "synthetic_only": false}
```

Only `run_id` is required. The call blocks and returns the card. `force` prepares a new dataset even if the run has one; `synthetic_only` skips the Hub. Errors: 404 unknown run, 422 invalid `run_id` or requirement, 502 when the model call or the preparation fails.

Pass the card's `dataset_id` to the runner: `POST /executions {"run_id": ..., "dataset_id": ...}`.

Interactive docs are at `http://localhost:8003/docs`.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `DATA_ROOT` | `/data` | root of `generated/`, `skills/`, `datasets/` |
| `DATASET_MAX_ROWS` | 2000 | rows per file from a real dataset |
| `DATASET_SCAN_ROWS` | 20000 | rows of a split read to sample from |
| `DATASET_SYNTHETIC_ROWS` | 500 | rows per generated file |
| `DATASET_MAX_MB` | 50 | size cap of one dataset; rows are reduced once to fit |
| `DATASET_SEED` | 0 | seed for sampling and generation |
| `DATASET_MAX_CODE_CHARS` | 60000 | how much of the run folder the model is shown |
| `GEMINI_MODEL` | `gemini-3.8-flash` | model for both calls |
| `GOOGLE_CLOUD_PROJECT`, `GOOGLE_CLOUD_LOCATION` | `paper2baseline`, `global` | Vertex AI project and location |

Authentication is Application Default Credentials, as in the other services. `HF_TOKEN` is optional and only raises Hub rate limits.

## Run it

Command line, no service needed:

```bash
cd dataset_agent && uv sync
uv run python -m src.cli <run_dir> --out /tmp/p2b-demo
uv run python -m src.cli <run_dir> --out /tmp/p2b-demo --requirement requirement.json --synthetic
```

The first form calls the model and the Hub. The second needs neither.

Then run the code on it:

```bash
cd ../runner
uv run python -m src.cli <run_dir> --out /tmp/p2b-demo --data-dir /tmp/p2b-demo/datasets/<run_id>/<dataset_id>
```

Compose service block, to add next to the existing services:

```yaml
  dataset-agent:
    build:
      context: ./dataset_agent
    env_file:
      - .env
    environment:
      GOOGLE_CLOUD_PROJECT: paper2baseline
      GOOGLE_APPLICATION_CREDENTIALS: /secrets/adc.json
    volumes:
      - shared-data:/data
      - ${HOME}/.config/gcloud/application_default_credentials.json:/secrets/adc.json:ro
    ports:
      - "8003:8003"
```

## Limits

- Only Hub datasets stored as plain data files with flat columns can be fetched. Images and nested fields are generated instead.
- A split sorted by label over more than `DATASET_SCAN_ROWS` rows can still give a one-class sample; the card notes say so when it happens.
- The inferred requirement is only as good as the code is explicit about its files and columns.

## Tests

```bash
cd dataset_agent && uv sync && uv run pytest -q --cov=src
```

63 tests. The model and the Hub are replaced by fakes; nothing is downloaded.
