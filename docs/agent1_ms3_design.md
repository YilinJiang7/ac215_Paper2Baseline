# Agent 1 (Paper Skills) redesign for Milestone 3

Status: agreed design, implementation in progress. Owner: Ylesia (steps 1–3, fine-tuning). Training data and versioning: Tong.

## 1. Why

In Milestone 2, `build_paper_skill()` in `paper_processor/src/main.py` sends the first 120,000 characters of a paper to one LLM call and gets back one JSON object: metadata plus summaries for 11 fixed sections. Text after the cap is never read, and there is no way to check whether a summary is supported by the paper.

Milestone 3 splits that call into three steps. Only step 2 is fine-tuned.

| Step | What it does | Model | Calls per paper |
|---|---|---|---|
| 1. Outline | Find section headings, cut the paper into summary units | Embedded PDF outline, otherwise `gemini-3.5-flash-lite` (not tuned) | 1 or 2 |
| 2. Unit summary | Summarize one unit into structured JSON with quoted facts | Fine-tuned `gemini-3.5-flash-lite` | one per unit, about 8–15, in parallel |
| 3. Merge + metadata | Build the Paper Skill files; write title, authors, overall summary, tags | Merge is code; metadata uses `gemini-3.8-flash` (not tuned) | 1 |

The final Paper Skill layout stays compatible with Milestone 2, so `discovery_view()` and `load_resources()` in the backend keep working.

## 2. Shared vocabulary

**Fields.** 13 fixed fields: the 11 from Milestone 2 (`abstract, introduction, problem, method, architecture, data, training, experiments, results, implementation, limitations`) plus `related_work` and `conclusion`. Step 1 testing on the 30 dataset papers showed that related work and conclusion sections appear in almost every paper but had no field, so they made up most units tagged `other`. Related work also names the competing methods, which are candidate baselines. Existing names are unchanged because the backend's fallback resource lists use them.

**Summary unit.** The piece of text that step 2 summarizes in one call. By default a unit is a top-level section, such as `3 Method`, including its subsections. A section longer than `split_tokens` (about 6K tokens) is split into its subsections, recursively. A lowest-level section that is still too long is split at paragraph boundaries. Units are never fixed-length windows.

**Tags.**

| | Allowed values |
|---|---|
| Primary tag (one per unit, set in step 1) | one of the 13 fields, or `other` |
| Secondary tags (0–3 per unit, set in step 2) | the 13 fields except `abstract`, `conclusion` and the unit's own primary tag; never `other`. Abstract and conclusion describe a position in the paper, not a topic |

Every secondary tag carries an exact quote as evidence. A unit tagged `other` keeps its original heading and gets its own file, such as `other-broader-impact`.

**Skipped units.** `references` and `acknowledgements` get no step 2 call and no resource file. Their text stays searchable through `text/pages.jsonl`. The abstract is stored verbatim, not summarized. Front matter (title, authors) goes to step 3.

## 3. Step 1: outline and units

1. **Extract text.** PyMuPDF, page by page, in native content-stream order (`sort=False`), which follows the columns in LaTeX papers. Position-sorted order (`sort=True`) merges lines from both columns and broke heading matching in testing. Raw text is saved to `text/pages.jsonl`; a normalized copy (section 5) is what models see.
2. **Embedded outline.** If `get_toc()` returns a real outline, use it for the headings and levels. About half of our papers have one (6 of 18 train, 4 of 6 val, 3 of 6 test). The headings still need primary tags, so one small call sends only the heading list (titles and levels, no paper text) and gets a tag per heading. Steps 3–6 are skipped.
3. **Candidates.** Otherwise, collect heading candidates with loose rules: bold, larger than body text, numbered (`3`, `3.2`, `A.1`, `III`), all caps, or a short standalone line. A lone number line such as `3` is joined with the line after it. The rules aim to catch every heading; the model removes false ones.
4. **Call 1.** The model sees each candidate with its page, font size relative to body text, bold flag, parsed number, and one line of context before and after. It returns headings by candidate ID, with level and primary tag, plus optional `suspected_missing` gaps. Output is enforced with `response_schema`.
5. **Validate in code.** Check that IDs exist and are in document order and that levels never skip (1 → 3). Look for numbering gaps (1, 2, 4) and long spans (a leaf span over `split_tokens` or any span over 25% of the paper).
6. **Call 2, only if validation finds problems.** For a numbering gap, code greps the span for the missing number and sends the new candidates. For a long span, code sends the span as numbered lines (`L142: ...`). The model answers with candidate IDs or line numbers. At most one repair round; anything still broken is recorded under `flags`.
7. **Cut units.** Code cuts text between accepted headings. Spans must tile the whole text with no gaps or overlaps; a unit test enforces this. The abstract runs from the "Abstract" line to the first heading, but stops earlier at a page-1 figure (a run of short fragment lines), a figure or table caption, a printed table of contents or the arXiv stamp (`outline_v2`). What follows it until the first heading is a skipped front-matter unit.

Rules given to the model: levels are integers 1–6. A bold phrase that continues as a sentence on the same line (`Classification Objective Function. We con-`) is body text, not a heading.

### `outline.json`

```json
{
  "paper_id": "88ea9452a3e0",
  "source": "embedded_toc | model | model+repair",
  "model_calls": 1,
  "headings": [
    {"id": 17, "level": 1, "number": "3", "title": "Model", "tag": "method",
     "page": 3, "char_start": 18234, "char_end": 25110}
  ],
  "flags": [],
  "outline_version": "outline_v1",
  "model": "gemini-3.5-flash-lite"
}
```

### `units.jsonl` (step 1 output, step 2 input)

```json
{"unit_id": "2006.11239:u4", "paper_id": "2006.11239", "path": ["4 Experiments"], "level": 1,
 "tag": "experiments", "char_span": [31877, 40210], "words": 1350, "skip": false,
 "text": "<normalized unit text>"}
```

## 4. Step 2: unit summary (`unit_v1`)

### Input

Built by one shared function, `build_unit_prompt()`, used both for teacher labelling and for inference, so the two prompts can never drift apart.

```text
Paper: <title>
Abstract: <abstract, about 300 words>
Outline:
  1 Introduction
  2 Background
  3 Method
    3.1 ...
  4 Experiments   <- this unit
Unit: 4 Experiments
Primary tag: experiments
Target length: about 160 words

<unit text>
```

Target length is computed in code: `target_words = clamp(round(ratio × unit_words), min_words, max_words)` with `ratio = 0.15`, `min_words = 50` and `max_words = 400`, chosen by the pilot (section 8). The model gets a number, not a percentage.

### Output (enforced with `response_schema`)

```json
{
  "summary": "faithful summary of this unit, about target_words long",
  "facts": [
    {"type": "hyperparameter", "label": null, "text": "learning rate 3e-4",
     "quote": "We use a learning rate of 3 · 10−4"}
  ],
  "secondary_tags": [
    {"tag": "training", "quote": "We train for 1M steps with Adam"}
  ]
}
```

- `facts[].type` is `dataset`, `metric`, `result`, `hyperparameter` or `other`. `label` is required for `other` and null otherwise. At most 20 facts.
- Every `quote` is 5–40 words copied exactly from the unit text. Facts and tags whose quote fails the check (section 5) are dropped.
- A secondary tag is allowed only when the unit holds concrete content that someone reading only that field's file would need. Passing mentions do not count.
- A unit with no such details returns `facts: []`, `secondary_tags: []`, and says so in one sentence.

## 5. Text normalization and quote check

Applied to unit text **before** it goes to any model, and to quotes before checking, so models quote from the same text the checker uses:

1. Unicode NFKC (`ﬁ` → `fi`)
2. join words hyphenated across a line break (`con-\ncatenate` → `concatenate`)
3. curly quotes and dashes → plain ASCII
4. collapse all whitespace to single spaces

A quote is valid if the normalized quote is a **case-sensitive** substring of the normalized unit text. Raw text is never modified on disk.

## 6. Step 3: merge and metadata

**Merge (code).** Group units by tag into `references/<tag>.json`:

```json
{"tag": "training", "units": [
  {"unit_id": "u3b", "path": ["3 Method", "3.2 Training Details"], "match": "primary",
   "summary": "...", "facts": []},
  {"unit_id": "u4", "path": ["4 Experiments"], "match": "secondary", "see": "experiments",
   "evidence": "batch size 256, target update rate 0.005",
   "facts": []}
]}
```

- One file per tag that has at least one entry.
- Primary entries carry the full summary.
- Secondary entries carry only the evidence quote, the facts relevant to that tag (`hyperparameter` → training and implementation; `dataset` → data; `metric` and `result` → results and experiments), and `see`, which points to the primary file.
- `references/<tag>.md` is rendered from the JSON so the backend can load it unchanged.

**Metadata (one call, `meta_v1`, `agent1/metadata.py`).** Input: the extracted title, the first page (up to 300 words), the abstract and every unit summary in paper order, not the full paper. Model `gemini-3.8-flash` with thinking MEDIUM. Output: the same fields Milestone 2 produced apart from section summaries: `title, authors, description, overall_summary` (150–250 words), `capabilities, method_names, keywords`. Lists are de-duplicated and capped at 20 / 20 / 30, as in Milestone 2. `render_skill_md()` writes `SKILL.md` in the Milestone 2 layout. On SAC, DETR and MoCo, titles and authors matched the papers exactly.

### Paper Skill layout (`paper-skill-v2`)

The folder stays flat, as in Milestone 2, so the backend finds it unchanged (`skills/*/manifest.json`, `skills/<paper_id>/references/<name>.md`). The version is recorded in the manifest, not in the path.

```
skills/<paper_id>/
├── SKILL.md
├── manifest.json        Milestone 2 fields plus schema_version, pipeline_version, models and
│                        prompt versions, outline source, missing units, resource_units (see below)
├── text/pages.jsonl     raw extracted text, one line per page, with char offsets
├── outline.json
├── sections.jsonl       one step-2 result per unit, with unit_id, path, tag, char_span
└── references/<tag>.json + .md
```

The backend reads `available_resources` as a **list of resource names** (`backend/src/skills.py`, `purpose_agent.py`, `code_agent.py`), so the manifest keeps that list for compatibility and records which units feed each resource under a separate key, `resource_units`:

```json
"available_resources": ["method", "training"],
"resource_units": {
  "method":   {"primary": ["u3"], "secondary": []},
  "training": {"primary": ["u3b"], "secondary": ["u4"]}
}
```

## 7. Versions, caching and DVC

### Versions

| Name | Covers | Current |
|---|---|---|
| `outline_version` | step 1 rules, prompt and repair logic | `outline_v2` in code; the uploaded training data is `outline_v1` |
| `unit_version` | step 2 prompt, input template, output schema, normalization, length rule | `unit_v1` |
| `meta_version` | step 3 metadata prompt | `meta_v1` |
| `schema_version` | Paper Skill folder layout | `paper-skill-v2` |
| `pipeline_version` | short hash of all of the above plus the model (or tuned endpoint) used in each step | computed |

Any change to a prompt, schema or rule bumps the matching version. Changing `unit_version` means relabelling and retraining.

### Runtime cache

Milestone 2 reuses a Paper Skill whenever the same PDF is uploaded again, keyed only by the PDF hash. A changed prompt or model would keep serving old skills. Milestone 3 keys the cache by `pdf_sha256` **and** `pipeline_version`: a skill is reused only if its manifest has the current `pipeline_version`; otherwise the paper is processed again and the folder is overwritten (`write_paper()` removes stale reference files). The app keeps only the current version. Outputs of other versions, such as base vs tuned runs for evaluation, are written by the evaluation to its own folder, not to the runtime cache. Old versions can be regenerated from the git commit and tuned endpoint that produced them. Every W&B run records the `pipeline_version` it used.

Later (Milestone 4): cache per step, so that changing only the step 3 prompt does not rerun step 2.

The runtime cache is app state in `gs://paper2baseline-data-2026/runtime/skills/`. It is not tracked by DVC.

### DVC (training and evaluation data only)

Prompts and code stay in git. DVC tracks the data files and links them to the prompts and code that produced them:

```yaml
stages:
  outline:       # step 1 over the 30 papers
    cmd: python -m agent1.outline --dataset finetune-v1
    deps: [agent1/outline.py, agent1/prompts/outline_v1.txt, data/finetune-v1/pdfs]
    outs: [data/finetune-v1/outlines, data/finetune-v1/units]
  label:         # teacher labels
    cmd: python src/label_units.py
    deps: [agent1/prompts/unit_v1.txt, agent1/prompt.py, data/finetune-v1/units]
    params: [teacher.model, length.ratio, length.min_words, length.max_words]
    outs: [data/finetune-v1/labels/unit_v1]
  build_jsonl:   # Vertex tuning files
    cmd: python finetune/src/build_jsonl.py
    deps: [data/finetune-v1/labels/unit_v1, finetune_data/dataset/finetune-v1/split.json]
    outs: [data/finetune-v1/vertex/unit_v1]
```

Editing a prompt marks everything downstream as stale (`dvc status`), and `dvc repro` regenerates it. The DVC remote is the bucket. Derived folders carry the version that produced them (`labels/unit_v1/`), so a prompt change does not require a new `finetune-v2` dataset; a new set of papers does.

## 8. Training data

- **Teacher:** `gemini-3.8-flash` with thinking on. **Student:** `gemini-3.5-flash-lite`, thinking `MINIMAL` at inference.
- **Pilot (done).** The teacher labelled all 30 units of SAC, DDPM and BERT under two length settings: A (ratio 0.10, max 250) and B (ratio 0.15, max 400). Both matched the target length (actual/target 1.02 and 0.98). Quotes were valid for 99% of facts and all secondary tags. B kept more reimplementation detail and its largest merged file stayed under 470 words, so `unit_v1` uses B.
- **Volume (estimate):** about 180 train units (18 papers), 60 val, 60 test.
- **Splits** come from `finetune_data/dataset/finetune-v1/split.json`, by paper. Test papers never enter tuning data.
- **Label filter:** labels whose facts or tags fail the quote check are cleaned, or dropped if invalid, before `build_jsonl.py`.
- **Gold set:** 12 human-checked test units (6 test papers × method and experiments or training): are facts supported, is anything key missing, are tags right.
- **Label record:**

```json
{"unit_id": "2006.11239:u4", "paper_id": "2006.11239", "split": "train",
 "prompt": "<exact build_unit_prompt() output>", "output": {"summary": "...", "facts": [], "secondary_tags": []},
 "teacher_model": "gemini-3.8-flash", "unit_version": "unit_v1", "target_words": 160,
 "quote_check": {"facts_valid": 7, "facts_total": 8, "tags_valid": 1, "tags_total": 1}}
```

### GCS layout under `datasets/finetune-v1/`

```
pdfs/                   (exists)
text/<paper_id>.jsonl   extracted pages
outlines/outline_v1/    outline.json per paper
units/outline_v1/       units.jsonl per paper
labels/unit_v1/         teacher labels
vertex/unit_v1/         train.jsonl, val.jsonl for tuning
eval/unit_v1/           gold test labels
```

## 9. Shared code

Step 1, the prompt builder, normalization and the quote check live in one module, `agent1/`, imported by `paper_processor` (inference), the labelling script and `finetune/` (training). Teacher and student prompts can then never diverge.

## 10. Open items

- Page-window size for the long-span repair. The code currently sends at most 400 lines per long span (`REPAIR_MAX_LINES` in `agent1/outline.py`) as a placeholder.
- Evaluation metrics and the interface for Hezi's harness.
- Abstract boundary (fixed in `outline_v2`): in `outline_v1`, Decision Transformer's abstract unit also held a figure, its caption and a printed table of contents (953 words), and DrQ-v2's held Figure 1's chart text (455 words). `outline_v2` ends the abstract at those markers; the other 28 abstracts are unchanged. The `outline_v1` training data and labels were kept: abstracts are not summarized, and only the prompt context of these two papers (val and test, no train) contained the extra text.
- Math-font control characters: PyMuPDF extracts LaTeX math glyphs such as large brackets as control characters (0x00–0x1F), which appear in 40+ of the 329 `outline_v1` units. A raw one copied into the model's JSON made one teacher label fail (CQL "C Theorem Proofs"); `agent1/llm.py` now parses model JSON with `strict=False`, so this no longer fails. Removing or mapping these characters in `normalize()` would change unit text, so it belongs in `outline_v2` / `unit_v2` together with relabelling.
- Two-column reading order: native order reads correctly on the papers checked so far. Check column continuity on papers without an embedded outline as well. Some fonts lose ligatures in extraction ("Tis" for "This"); quotes still match because they are checked against the same text.
