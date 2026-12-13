# Untested code

This page lists the Python functions and modules that the automated tests do not
run, and why. It covers the six pytest suites. The list below was generated from
the coverage reports of the commit it was added with; every CI run publishes the
current list for its own commit in the summary of each "Test" job (step "List
untested code"), so check the run of the submitted commit for exact line numbers.

Regenerate it from the repository root after running each suite with coverage
(the command in [TESTING.md](TESTING.md#with-coverage)):

```bash
python3 scripts/untested_report.py backend/coverage.xml paper_processor/coverage.xml \
  runner/coverage.xml dataset_agent/coverage.xml agent1/coverage.xml finetune/coverage.xml
```

## Summary

| Component | Line coverage | Gate | Untested code, in short |
|---|---:|---:|---|
| `backend/` | 97% | 70% | No whole function is untested. Single fallback branches: malformed model answers in Agent 3, a skill folder that disappears while listed, the stream's stop-on-disconnect path |
| `paper_processor/` | 100% | 70% | None |
| `runner/` | 94% | 70% | Installing dependencies listed in a requirements file; resource limits and the separate sandbox user (only active in the container, which runs as root); kill fallbacks for processes that already exited |
| `dataset_agent/` | 94% | 70% | The Vertex AI client and the Hugging Face download/lookup functions themselves (the tests replace them) |
| `agent1/` | 64% | report only | Two offline data-preparation scripts; model-based outline repair and heading tagging; command-line entry points |
| `finetune/` | 34% | report only | Scripts that run tuning, labelling and Weights & Biases logging against cloud services; Google Cloud Storage helpers |

Not measured by line coverage: the React frontend (Vitest unit tests and Playwright
browser tests, see [TESTING.md](TESTING.md)), the deployment tooling in `infra/`
(unit tests in CI, job "Deployment tooling tests"), and `pipeline/` (the Vertex AI
pipeline definition; its data steps are tested in `finetune/tests/test_pipeline_steps.py`).
`finetune_data/` holds data, not code.

## Why these parts are not tested

| Kind of code | Examples | Reason | How it is checked instead |
|---|---|---|---|
| Clients of paid or external services | `dataset_agent/src/llm.py`, `agent1/src/agent1/llm.py` `client()`, `structured()`; `dataset_agent/src/fetch.py` `load_rows()`, `resolve.py` `canonical_repo()`; `finetune/src/pipeline_steps.py` `list_names()`, `read_text()`, `download_prefix()`, `upload_dir()` | Calling them needs credentials, network access and money, and the answers change. Tests replace them at this boundary and test everything that uses their results | The deployed services call them; model access is recorded in [docs/milestone5](milestone5/README.md) |
| Batch scripts run by hand or by the Vertex pipeline | `finetune/src/tune.py`, `label_units.py`, `gold_set.py`, `build_jsonl.py`, `pilot.py`, `log_evaluation.py`; `agent1/src/agent1/build_units.py`, `candidates.py` | They start tuning jobs, label data with a model or log to Weights & Biases; their output is versioned with DVC | Their results are checked by the evaluation and the pipeline data-step tests |
| Command-line entry points | `main()` in `agent1/src/agent1/run.py`, `merge.py`, `finetune/src/evaluate.py`, `judge_evaluation.py`, `pipeline_steps.py`, `runner/src/cli.py`, `dataset_agent/src/cli.py` | Argument parsing around functions that are tested directly. The runner and dataset-agent CLIs have their own tests; only some argument branches are missed | The functions they call |
| Container-only sandbox behavior | `runner/src/sandbox.py` `limiter.apply()`, `give_to()`, `_kill_group()` fallbacks | Resource limits and handing files to the sandbox user need root and a second user, which exist in the runner image but not on a test machine | The runner image runs programs as a non-root user; recorded in the GKE verification |
| Model-based outline repair | `agent1/src/agent1/outline.py` `repair()`, `from_model()`, `tag_headings()`, `locate_fuzzy()` | Used only for papers whose PDF has no usable table of contents; testing it meaningfully needs recorded model answers for such papers | The repair-task detection that decides when it runs is tested |
| Rare fallback branches | `backend/src/code_agent.py` `_files()`, `_build_queries()`; `skills.py` `list_manifests()`; `result_evaluator.py` `load_execution()` | Single lines for malformed model output, files removed while being read, or a paper without a title | The normal path of each function is tested |
| Stop after the browser disconnects | `backend/src/main.py` `pipeline_stream.events.progress()` | Needs a real client disconnect in the middle of a stream; such tests tend to be flaky | Manual: interrupted streams are not retried by the frontend (frontend tests) |

## Generated list

### backend (97% line coverage)

**Partly tested functions (uncovered lines)**

- `src/_p2b_data.py` `dataset_root()`: lines 17
- `src/code_agent.py` `_files()`: lines 46, 52
- `src/code_agent.py` `_writer_changes()`: lines 59
- `src/code_agent.py` `_check_bundle()`: lines 76, 78
- `src/code_agent.py` `CodeAgent._build_queries()`: lines 120-121, 123-125
- `src/code_agent.py` `CodeAgent.rank_repositories()`: lines 199-200
- `src/code_artifact.py` `validate_artifact()`: lines 59-60, 65
- `src/main.py` `pipeline_stream.events.progress()`: lines 173
- `src/result_evaluator.py` `load_execution()`: lines 119
- `src/result_evaluator.py` `paper_evidence()`: lines 167
- `src/result_evaluator.py` `trivial_baseline()`: lines 226
- `src/skills.py` `list_manifests()`: lines 19-20
- `src/skills.py` `load_resource_units()`: lines 72-73
- `src/validation.py` `_post()`: lines 36
- `src/validation.py` `_execute()`: lines 57
- `src/validation.py` `validate_generated()`: lines 103, 109

### paper_processor (100% line coverage)

Every line is run by at least one test.

### runner (94% line coverage)

**Functions no test enters**

- `src/sandbox.py` `limiter.apply()` (lines 64-71)

**Partly tested functions (uncovered lines)**

- `src/cli.py` `main()`: lines 41, 47
- `src/cli.py` module level: lines 61
- `src/executor.py` `copy_data()`: lines 70-71
- `src/executor.py` `collect_outputs()`: lines 90
- `src/executor.py` `read_metrics()`: lines 113-114
- `src/executor.py` `requirements_file()`: lines 143
- `src/executor.py` `install()`: lines 205-210, 212-214
- `src/main.py` `start_execution()`: lines 83
- `src/sandbox.py` `limiter()`: lines 57, 61
- `src/sandbox.py` `give_to()`: lines 92-95
- `src/sandbox.py` `_pump()`: lines 105-106
- `src/sandbox.py` `_kill_group()`: lines 127-128, 131-132, 137-138
- `src/store.py` `list_executions()`: lines 90

### dataset_agent (94% line coverage)

**Functions no test enters**

- `src/cli.py` `_llm()` (lines 23, 25)
- `src/fetch.py` `load_rows()` (lines 24, 26-27)
- `src/llm.py` `LLMClient.__init__()` (lines 22, 24-26)
- `src/llm.py` `LLMClient.json()` (lines 33, 35-37, 46-48, 50-52, 55)
- `src/resolve.py` `canonical_repo()` (lines 48, 50-56)

**Partly tested functions (uncovered lines)**

- `src/cli.py` `main()`: lines 43
- `src/cli.py` module level: lines 61
- `src/prepare.py` `latest_card()`: lines 43-45
- `src/prepare.py` `_write_files()`: lines 60

### agent1 (64% line coverage)

**Modules no test runs**

- `src/agent1/build_units.py` (42 lines)
- `src/agent1/candidates.py` (73 lines)

**Functions no test enters**

- `src/agent1/llm.py` `client()` (lines 36-39)
- `src/agent1/llm.py` `structured()` (lines 44, 55)
- `src/agent1/merge.py` `write_paper()` (lines 135-148)
- `src/agent1/merge.py` `_read_jsonl()` (lines 153)
- `src/agent1/merge.py` `main()` (lines 157-162, 164-174, 176, 178)
- `src/agent1/outline.py` `Outline.to_dict()` (lines 70)
- `src/agent1/outline.py` `locate_fuzzy()` (lines 138-150)
- `src/agent1/outline.py` `has_embedded_outline()` (lines 166)
- `src/agent1/outline.py` `tag_headings()` (lines 223-237)
- `src/agent1/outline.py` `_prompt()` (lines 292)
- `src/agent1/outline.py` `_heading()` (lines 296-298)
- `src/agent1/outline.py` `_lines_between()` (lines 355-360)
- `src/agent1/outline.py` `repair()` (lines 365, 367-381, 383-387, 389-390, 393-402, 404-417, 420-422, 424-425)
- `src/agent1/outline.py` `from_model()` (lines 430, 432-436, 438-446, 448-453, 455-459, 461-462)
- `src/agent1/run.py` `step1()` (lines 68-72, 74-76)
- `src/agent1/run.py` `main()` (lines 140-144, 146-154)
- `src/agent1/text.py` `PaperText.write()` (lines 36-39)
- `src/agent1/text.py` `paper_title()` (lines 50-58, 63-68)
- `src/agent1/unit_prompt.py` `load_paper()` (lines 68-70)

**Partly tested functions (uncovered lines)**

- `src/agent1/merge.py` `render_markdown()`: lines 121, 125
- `src/agent1/merge.py` module level: lines 182
- `src/agent1/outline.py` `locate()`: lines 113, 131
- `src/agent1/outline.py` `from_embedded()`: lines 176-177, 182-183
- `src/agent1/outline.py` `add_skipped_from_text()`: lines 198
- `src/agent1/outline.py` `_int_number()`: lines 304
- `src/agent1/outline.py` `find_repair_tasks()`: lines 327, 344
- `src/agent1/run.py` module level: lines 158
- `src/agent1/text.py` `PaperText.page_of()`: lines 33
- `src/agent1/text.py` `extract()`: lines 77
- `src/agent1/units.py` `paragraph_cuts()`: lines 80, 85
- `src/agent1/units.py` `make_units()`: lines 146
- `src/agent1/units.py` `check_tiling()`: lines 165, 168

### finetune (34% line coverage)

**Modules no test runs**

- `src/build_jsonl.py` (114 lines)
- `src/gold_set.py` (112 lines)
- `src/label_units.py` (142 lines)
- `src/pilot.py` (54 lines)
- `src/tune.py` (141 lines)

**Functions no test enters**

- `src/judge_evaluation.py` `request()` (lines 63, 71-72)
- `src/judge_evaluation.py` `main()` (lines 194-203)
- `src/log_evaluation.py` `log()` (lines 29, 31-49, 54-59, 66-72, 74, 76-77, 79-83, 85-86, 88, 90-93, 95)
- `src/log_evaluation.py` `main()` (lines 99-107)
- `src/pipeline_steps.py` `_split()` (lines 41-42)
- `src/pipeline_steps.py` `_bucket()` (lines 46-47)
- `src/pipeline_steps.py` `list_names()` (lines 52-54)
- `src/pipeline_steps.py` `read_text()` (lines 58-59)
- `src/pipeline_steps.py` `download_prefix()` (lines 63-69)
- `src/pipeline_steps.py` `upload_dir()` (lines 73-77)
- `src/pipeline_steps.py` `_run()` (lines 81-82)
- `src/pipeline_steps.py` `_bool()` (lines 193)
- `src/pipeline_steps.py` `_write()` (lines 197-198)
- `src/pipeline_steps.py` `main()` (lines 202-215, 217-220, 222-224)

**Partly tested functions (uncovered lines)**

- `src/evaluate.py` `read_text()`: lines 34-36
- `src/evaluate.py` `load_inputs()`: lines 52, 62, 65, 69, 73
- `src/evaluate.py` `load_test_inputs()`: lines 98
- `src/evaluate.py` `main()`: lines 229, 231, 235-245, 247-249, 278, 280-281
- `src/evaluate.py` module level: lines 285
- `src/judge_evaluation.py` `judge_one()`: lines 86-87
- `src/judge_evaluation.py` `run()`: lines 152, 157, 160
- `src/judge_evaluation.py` module level: lines 207
- `src/log_evaluation.py` module level: lines 111
- `src/pipeline_steps.py` `ensure_split()`: lines 92
- `src/pipeline_steps.py` `step1()`: lines 111-122
- `src/pipeline_steps.py` `labels()`: lines 145
- `src/pipeline_steps.py` `tuning_files()`: lines 171-173, 186-187
- `src/pipeline_steps.py` module level: lines 228

