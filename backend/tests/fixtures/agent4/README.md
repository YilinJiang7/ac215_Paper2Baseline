# Agent 4 fixtures

Real output of the Code Runner and the Dataset Agent (`milestone4`, commit `8eb4ab0`),
so the evaluator is tested against the formats those services actually write
(`execution_v1`, `dataset_card_v1`). Only the local home path was replaced by `/app`.

| File | Produced by |
|---|---|
| `dataset_card_synthetic.json` | `dataset_agent`: `python -m src.cli tests/fixtures/runs/text_clf --requirement <text + label, train/test> --synthetic` |
| `result_succeeded.json` | `runner`: `python -m src.cli ../dataset_agent/tests/fixtures/runs/text_clf --data-dir <that dataset>` |
| `result_no_metrics.json` | `runner` on `tests/fixtures/runs/noisy` (exits 0, writes no `metrics.json`) |
| `result_failed.json` | `runner` on `tests/fixtures/runs/crash` (raises `ValueError`) |
| `result_timeout.json` | `runner` on `tests/fixtures/runs/hang --run-timeout 3` |
| `result_invalid_spec.json` | `runner` on `tests/fixtures/runs/no_entry` |
| `result_install_failed.json` | `runner` on a copy of `ok_metrics` whose `pyproject.toml` requires a package that does not exist |

Since commit `cca62b2` the runner also copies the dataset card into the execution
folder (`executions/<run_id>/<execution_id>/dataset_card.json`). The tests place the
card there the same way.

If the runner's `result.json` or the dataset card changes shape, regenerate these
files with the same commands and rerun `uv run pytest -q tests/test_result_evaluator.py`.
