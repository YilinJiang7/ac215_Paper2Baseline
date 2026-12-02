"""UI regressions: execution success must not imply evaluation approval.

Run: uv run python -m unittest discover -s tests
"""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

from streamlit.testing.v1 import AppTest

FRONTEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FRONTEND))


def screen():
    import streamlit as st
    from agent4_ui import render_validation
    render_validation(st.session_state.get("code_result"))


def attempt(verdict="suspicious", run_id="original"):
    return {
        "outcome": verdict if verdict != "ok" else "succeeded",
        "execution": {
            "run_id": run_id, "execution_id": f"exec_{run_id}", "status": "succeeded",
            "metrics_raw": {"return": -710}, "spec": {"command": ["python", "main.py"]},
            "phases": [{"name": "run", "exit_code": 0, "duration_s": 1.2,
                        "tails": {"stdout": "training finished"}}],
        },
        "evaluation_report": {
            "verdict": verdict, "reason": "Below random baseline", "comparability": "not_comparable",
            "needs_repair": verdict != "ok", "suggestions": ["Inspect policy update"],
        },
    }


class ValidationUITest(unittest.TestCase):
    def render(self, validation=None, mode="generated_codebase"):
        app = AppTest.from_function(screen)
        app.session_state["code_result"] = {"mode": mode, "validation": validation}
        app.run(timeout=15)
        self.assertFalse(app.exception)
        return app

    def test_suspicious_run_remains_warning_after_repair(self):
        app = self.render({"status": "suspicious", "attempts": [attempt(), attempt(run_id="repaired")],
                           "dataset": {"mode": "none", "files": []}})
        self.assertEqual([m.value for m in app.metric], ["Succeeded", "Suspicious", "2"])
        self.assertTrue(any("not evaluation-approved" in w.value for w in app.warning))
        self.assertFalse(any("checks passed" in s.value for s in app.success))
        self.assertEqual([t.label for t in app.tabs], ["Attempt 1 · Original", "Attempt 2 · Repaired"])
        self.assertTrue(any("training finished" in c.value for c in app.code))
        self.assertTrue(any("No external dataset" in i.value for i in app.info))

    def test_evaluator_failure_is_not_a_pass(self):
        record = attempt()
        record.pop("evaluation_report")
        record["evaluation_error"] = "Model request timed out"
        app = self.render({"status": "succeeded", "attempts": [record]})
        self.assertEqual(app.metric[1].value, "Unavailable")
        self.assertTrue(any("approval is unavailable" in w.value for w in app.warning))
        self.assertFalse(any("checks passed" in s.value for s in app.success))

    def test_repair_error_preserves_first_execution(self):
        app = self.render({"status": "error", "stage": "writer_repair", "message": "Repair failed",
                           "attempts": [attempt()]})
        self.assertTrue(any("writer_repair" in e.value for e in app.error))
        self.assertTrue(any("training finished" in c.value for c in app.code))

    def test_dataset_failure_before_any_attempt(self):
        app = self.render({"status": "error", "stage": "dataset", "message": "Service unavailable"})
        self.assertEqual(app.metric[2].value, "0")
        self.assertTrue(any("No execution record" in i.value for i in app.info))

    def test_pass_and_dataset_file_schema(self):
        app = self.render({"status": "succeeded", "attempts": [attempt("ok")],
                           "dataset": {"mode": "synthetic", "files": [{
                               "path": "test.csv", "format": "csv", "rows": 20,
                               "split": "test", "columns": ["text", "label"]}]}})
        self.assertTrue(any("checks passed" in s.value for s in app.success))
        self.assertEqual(app.dataframe[0].value.iloc[0]["Columns"], "text, label")

    def test_recommended_repository_is_not_presented_as_executed(self):
        app = self.render(mode="existing_repository")
        self.assertTrue(any("does not execute" in i.value for i in app.info))
        self.assertEqual(len(app.metric), 0)

    def test_full_app_displays_validation_and_downloads(self):
        app = AppTest.from_file(str(FRONTEND / "app.py"))
        app.session_state["result"] = {
            "papers": [], "purpose_matches": [], "selected_paper_ids": [],
            "code_result": {"mode": "generated_codebase", "generated": {
                "run_id": "repaired", "files": ["main.py"]},
                "validation": {"status": "suspicious", "attempts": [attempt()]}},
        }
        response = Mock(content=b"test zip")
        with patch("requests.get", return_value=response):
            app.run(timeout=15)
        self.assertFalse(app.exception)
        self.assertIn("Run & evaluation", [t.label for t in app.tabs])
        self.assertTrue(any("not evaluation-approved" in w.value for w in app.warning))

    def test_empty_app_requires_input(self):
        app = AppTest.from_file(str(FRONTEND / "app.py")).run(timeout=15)
        self.assertFalse(app.exception)
        self.assertTrue(next(b for b in app.button if b.label == "Generate baseline →").disabled)
        self.assertEqual(app.text_area[0].value, "")
        self.assertFalse(any("Try an example" in button.label for button in app.button))
        self.assertNotIn("result", app.session_state)

    def test_new_experiment_clears_inputs_results_and_replaces_uploader(self):
        app = AppTest.from_file(str(FRONTEND / "app.py"))
        app.session_state["purpose"] = "Previous experiment"
        app.session_state["submitted_purpose"] = "Previous experiment"
        app.session_state["pipeline_error"] = "Old error"
        app.session_state["result"] = {"papers": [], "purpose_matches": [], "code_result": None}
        app.run(timeout=15)
        old_uploader = app.get("file_uploader")[0].proto.id
        next(b for b in app.button if b.key == "new_experiment").click().run(timeout=15)
        self.assertFalse(app.exception)
        self.assertEqual(app.text_area[0].value, "")
        self.assertNotEqual(app.get("file_uploader")[0].proto.id, old_uploader)
        for key in ("result", "pipeline_error", "submitted_purpose"):
            self.assertNotIn(key, app.session_state)
        self.assertTrue(next(b for b in app.button if b.label == "Generate baseline →").disabled)

    def test_changing_purpose_invalidates_old_results(self):
        app = AppTest.from_file(str(FRONTEND / "app.py"))
        app.session_state["result"] = {"papers": [], "purpose_matches": [], "code_result": None}
        app.session_state["submitted_purpose"] = "Previous experiment"
        app.run(timeout=15)
        app.text_area[0].input("A different experiment").run(timeout=15)
        self.assertFalse(app.exception)
        self.assertNotIn("result", app.session_state)
        self.assertNotIn("submitted_purpose", app.session_state)
        self.assertEqual(app.text_area[0].value, "A different experiment")


if __name__ == "__main__":
    unittest.main()
