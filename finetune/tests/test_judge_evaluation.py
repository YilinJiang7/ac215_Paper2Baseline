"""Offline checks for blind judging, fact-index validation and safe resume."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import judge_evaluation as judge
from log_evaluation import flatten


def example():
    quote = "We train the model using a batch size of 256 and Adam."
    fact = {"type": "hyperparameter", "text": "batch 256", "quote": quote}
    item = {"unit": {"unit_id": "paper:u1", "paper_id": "paper", "tag": "method", "text": quote},
            "gold": {"prompt": "Summarize\n\n" + quote, "gold_output": {"facts": [fact]},
                     "review": {"summary": "ok"}, "missing_details": []}}
    prediction = {"unit_id": "paper:u1", "variant": "base", "status": "ok", "model": "secret-model-id",
                  "output": {"summary": "Batch 256", "facts": [fact], "secondary_tags": []}}
    result = {"summary_faithfulness": 5, "key_detail_coverage": 4, "faithfulness_reason": "Batch matches source",
              "coverage_reason": "Optimizer omitted", "unsupported_summary_claims": [],
              "fact_checks": [{"index": 0, "supported": True, "reason": "Batch matches"}],
              "gold_fact_checks": [{"index": 0, "covered": True, "reason": "Present"}]}
    return item, prediction, result


class JudgeTests(unittest.TestCase):
    def test_blind_payload_and_cleaned_runtime_output(self):
        item, prediction, _ = example()
        prediction["output"]["facts"].append({"type": "result", "text": "invented", "quote": "not in paper"})
        data = judge.payload(item, prediction)
        self.assertNotIn("secret-model-id", json.dumps(data))
        self.assertNotIn("variant", data)
        self.assertEqual(len(data["candidate"]["facts"]), 1)
        self.assertEqual(data["human_review"], item["gold"]["review"])

    def test_missing_fact_check_is_a_failure_not_perfect_score(self):
        item, prediction, result = example()
        result["fact_checks"] = []
        row = judge.judge_one(item, prediction, "judge", call=lambda *a: (json.dumps(result), {}))
        self.assertEqual(row["status"], "invalid_output")
        self.assertIn("fact indices", row["error"])

    def test_score_range_is_enforced(self):
        item, prediction, result = example()
        result["summary_faithfulness"] = 6
        row = judge.judge_one(item, prediction, "judge", call=lambda *a: (json.dumps(result), {}))
        self.assertEqual(row["status"], "invalid_output")

    def test_paired_scores_exclude_unpaired_judge_failure(self):
        item, prediction, result = example()
        row = judge.judge_one(item, prediction, "judge", call=lambda *a: (json.dumps(result), {}))
        failed = {"unit_id": row["unit_id"], "variant": "tuned", "status": "request_error"}
        summary = judge.summarize([row, failed])
        self.assertEqual(summary["paired_success_count"], 0)
        self.assertIsNone(summary["paired_tuned_minus_base"]["summary_faithfulness_mean"])
        self.assertEqual(summary["all_candidates"]["base"]["fact_support_rate"], 1)

    def test_resume_skips_success_and_refuses_changed_predictions(self):
        item, prediction, result = example()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "inputs.json").write_text(json.dumps([item]))
            predictions = root / "predictions.jsonl"
            predictions.write_text(json.dumps(prediction) + "\n")
            row = judge.judge_one(item, prediction, "judge", call=lambda *a: (json.dumps(result), {}))
            with patch.object(judge, "judge_one", return_value=row) as call:
                judge.run(root, "judge")
                judge.run(root, "judge")
                self.assertEqual(call.call_count, 1)
            predictions.write_text(predictions.read_text() + "\n")
            with self.assertRaisesRegex(ValueError, "changed"):
                judge.run(root, "judge")

    def test_flatten_preserves_zero_and_excludes_missing_values(self):
        self.assertEqual(flatten({"base": {"score": 0, "undefined": None, "reason": "text"}}),
                         {"base/score": 0})


if __name__ == "__main__":
    unittest.main()
