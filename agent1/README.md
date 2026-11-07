# agent1: Paper Skill builder (Milestone 3)

Shared code for the redesigned Agent 1, used by `paper_processor` (inference), the labelling script and `finetune/` (training). Design and file formats: [docs/agent1_ms3_design.md](../docs/agent1_ms3_design.md).

This folder is new in Milestone 3.

## Status

| Part | Module | State |
|---|---|---|
| Text extraction | `text.py` | done |
| Normalization and quote check | `normalize.py` | done |
| Step 1, papers with an embedded outline | `outline.py`, `units.py` | done |
| Step 1, papers without one (candidates + model) | `outline.py` | next |
| Step 2 prompt builder (`unit_v1`) | — | after the pilot |
| Step 3 merge and metadata | — | later |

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

On the 13 dataset papers with an embedded outline, every outline heading was located in the text. The run gave 194 units, 148 of them to summarize (about 1.2K tokens each), and the units tile each paper's text exactly.
