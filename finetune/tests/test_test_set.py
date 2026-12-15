"""Complete-test evaluation never labels teacher agreement as human gold."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import evaluate as ev
import judge_evaluation as judge
from test_evaluate import example


class TestSetTests(unittest.TestCase):
    def fixtures(self):
        item = example()
        label = {**item["gold"], "output": item["gold"]["gold_output"]}
        label.pop("review")
        label.pop("gold_output")
        return item, label

    def test_loads_teacher_without_fake_human_review_and_rejects_missing_labels(self):
        item, label = self.fixtures()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "units").mkdir()
            (root / "labels").mkdir()
            (root / "units/paper.jsonl").write_text(json.dumps(item["unit"]) + "\n")
            path = root / "labels/paper.jsonl"
            path.write_text(json.dumps(label) + "\n")
            inputs = ev.load_test_inputs(str(root / "labels"), str(root / "units"), {"paper": "test"})
            self.assertEqual(inputs[0]["reference_kind"], "teacher")
            self.assertFalse(inputs[0]["gold"]["review"])
            path.write_text("")
            with self.assertRaisesRegex(ValueError, "Incomplete"):
                ev.load_test_inputs(str(root / "labels"), str(root / "units"), {"paper": "test"})

    def test_test_payload_and_metrics_do_not_claim_human_gold(self):
        item, _ = self.fixtures()
        item["reference_kind"] = "teacher"
        prediction = ev.evaluate_one(item, "base", "base", call=lambda *a: ('{"summary":"ok"}', {}))
        data = judge.payload(item, prediction)
        self.assertNotIn("human_checked_facts", data)
        self.assertNotIn("human_review", data)
        self.assertIn("teacher_reference_facts", data)
        metrics = ev.summarize([prediction], "teacher")["all_attempts"]["base"]
        self.assertIn("teacher_tag_f1_micro", metrics)
        self.assertNotIn("tag_f1_micro", metrics)
        semantic = judge.summarize([], "teacher")
        self.assertIn("teacher_fact_agreement_coverage_rate", semantic["paired_successes"]["base"])
        self.assertNotIn("gold_fact_coverage_rate", semantic["paired_successes"]["base"])

    def test_resume_only_retries_failures_and_keeps_canonical_predictions_unique(self):
        item = example()
        good = ev.evaluate_one(item, "base", "base", call=lambda *a: ('{"summary":"ok"}', {}))
        bad = {**good, "variant": "tuned", "model": "tuned", "status": "request_error"}
        repaired = {**good, "variant": "tuned", "model": "tuned"}
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "predictions.jsonl").write_text(json.dumps(good) + "\n" + json.dumps(bad) + "\n")
            with patch.object(ev, "evaluate_one", return_value=repaired) as call:
                rows = ev.run_predictions([item], [("base", "base"), ("tuned", "tuned")], root, resume=True)
            self.assertEqual(call.call_count, 1)
            self.assertEqual(call.call_args.args[1], "tuned")
            self.assertEqual(len(rows), 2)
            self.assertEqual(len(ev.json_lines((root / "predictions.jsonl").read_text())), 2)
            self.assertEqual(len(ev.json_lines((root / "prediction_attempts.jsonl").read_text())), 3)
            history = json.loads((root / "summary.json").read_text())["request_history"]
            self.assertEqual(history["total_requests"], 3)
            self.assertEqual(history["per_variant"]["tuned"]["request_errors"], 1)


if __name__ == "__main__":
    unittest.main()
