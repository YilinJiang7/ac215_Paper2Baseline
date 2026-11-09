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
| Entry point: all three steps on one PDF | `run.py` | done |
| Wiring into `paper_processor` | — | next |

## Run all three steps on one PDF

`paper_processor` calls one function and stores the result:

```python
from agent1.run import run_agent1, manifest_fields, pipeline_version

result = run_agent1(pdf_bytes, paper_id=paper_id)
merge.write_paper(skill_dir, result["merged"])                       # references/ and sections.jsonl
metadata.render_skill_md(paper_id, result["metadata"], names)        # SKILL.md
manifest = {"paper_id": paper_id, **manifest_fields(result), ...}    # plus source file fields, URLs, created_at
```

`run_agent1()` writes no files. `pipeline_version()` returns the version hash without running anything, for the cache key. `manifest_fields()` keeps `available_resources` as a list of names, as the backend expects, and adds `resource_units`, the versions and models, `outline_source` and `missing_units` (step 2 calls that failed twice).

Step 2 uses the fine-tuned endpoint by default; set `AGENT1_UNIT_MODEL` to use another model or a new endpoint, and `AGENT1_WORKERS` (default 8) for the number of parallel calls. A tuned endpoint is called in its own region (`locations/us/...`) automatically.

To check one paper from the command line (writes `SKILL.md`, `manifest.json`, `outline.json`, `sections.jsonl` and `references/`):

```bash
uv run python -m agent1.run <paper.pdf> --out <dir>
```

Tested on two test-split papers with the tuned endpoint: LoRA (26 pages, embedded outline, 16 units summarized, 22 s) and SimSiam (10 pages, outline from the model, 11 units, 16 s). No unit failed, and titles and authors were correct.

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
