# agent1: Paper Skill builder (Milestone 3)

Shared code for the redesigned Agent 1, used by `paper_processor` (inference), the labelling script and `finetune/` (training). Design and file formats: [docs/agent1_ms3_design.md](../docs/agent1_ms3_design.md).

This folder is new in Milestone 3.

## Status

| Part | Module | State |
|---|---|---|
| Text extraction | `text.py` | done |
| Normalization and quote check | `normalize.py` | done |
| Step 1, papers with an embedded outline | `outline.py`, `units.py` | done |
| Step 1, papers without one (candidates + model + repair) | `candidates.py`, `outline.py` | done |
| Step 2 prompt builder and output schema (`unit_v1`) | `unit_prompt.py` | frozen after the length pilot |
| Step 2 call and quote check (teacher and student) | `summarize.py` | done |
| Step 3 merge (unit results → `references/<tag>.json/.md`) | `merge.py` | done |
| Step 3 metadata and `SKILL.md` (`meta_v1`) | `metadata.py` | done |
| Wiring into `paper_processor` | — | next |

## Run step 1

```bash
uv sync
uv run python -m agent1.build_units --pdf-dir <pdfs> --out <dir>             # tags headings with Gemini
uv run python -m agent1.build_units --pdf-dir <pdfs> --out <dir> --no-tags   # no model call
uv run pytest
```

Tagging uses Gemini on Vertex AI through Application Default Credentials (`gcloud auth application-default login`), project `paper2baseline`.

Output per paper (`paper_id` is the arXiv id without version):

```
<dir>/text/<paper_id>.jsonl                 raw page text with char offsets
<dir>/outlines/outline_v1/<paper_id>.json   headings, levels, tags, spans, flags
<dir>/units/outline_v1/<paper_id>.jsonl     summary units (input to step 2 and labelling)
```

Results on the 30 dataset papers:

- 13 have an embedded outline. Every outline heading was located in the text.
- 17 do not. Gemini picked the headings from 78–257 candidates per paper. One paper (DETR) needed the repair round, which restored the number of "5 Conclusion". No unresolved issues remain.
- 435 units in total, 329 of them to summarize (212 train, 56 val, 61 test; about 1.2K tokens each, largest about 5.6K). Units tile each paper's text exactly.
- Primary tags use 13 fields (the Milestone 2 eleven plus `related_work` and `conclusion`); only 10 units are `other`.
- This output is in the bucket under `datasets/finetune-v1/` (`text/`, `outlines/outline_v1/`, `units/outline_v1/`), with `_run.json` recording the commit, model and prompts. Label from these files; do not regenerate them, because a rerun can differ slightly.

Model output can vary slightly between runs, so unit counts may differ by a few.

The code is now at `outline_v2`, which ends the abstract before page-1 figures, captions or a printed table of contents (this fixed 2 of the 30 papers). New runs write to `outline_v2/` folders; the training data in the bucket stays `outline_v1`.

## Development note

On a Mac with iCloud Desktop sync, macOS marks files inside `.venv` as hidden, and Python then skips the package's install file (`No module named 'agent1'`). Keep the virtual environment outside the synced folder and link it:

```bash
uv venv --python 3.11 ~/.local/venvs/ac215-agent1
ln -s ~/.local/venvs/ac215-agent1 .venv
uv sync
```
