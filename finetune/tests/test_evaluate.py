"""Offline tests: no credentials, paid model calls or W&B required."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import evaluate as ev
from eval_metrics import aggregate, score
from agent1.unit_prompt import UnitOutput


TEXT = "We train the model using a batch size of 256 and Adam."


def example():
    return {
        "unit": {"unit_id": "paper:u1", "paper_id": "paper", "tag": "method", "skip": False, "text": TEXT},
        "gold": {"unit_id": "paper:u1", "paper_id": "paper", "split": "test", "unit_version": "unit_v1",
                 "prompt": "Paper: example\n\n" + TEXT, "review": {"overall": "usable"},
                 "gold_output": {"summary": "Training details", "facts": [],
                                 "secondary_tags": [{"tag": "training", "quote": TEXT}]}},
    }


class EvaluationTests(unittest.TestCase):
    def test_raw_quote_counts_survive_cleaning_and_tag_duplicates_do_not_inflate_recall(self):
        output = UnitOutput.model_validate({"summary": "Details", "facts": [
            {"type": "hyperparameter", "text": "batch 256", "quote": TEXT},
            {"type": "result", "text": "invented", "quote": "These invented words never occur in the paper"}],
            "secondary_tags": [{"tag": "training", "quote": TEXT}, {"tag": "training", "quote": TEXT}]})
        metrics = score(output, example()["unit"], example()["gold"])
        self.assertEqual(metrics["facts_total"], 2)
        self.assertEqual(metrics["fact_quotes_valid"], 1)
        self.assertEqual(metrics["facts_after_cleaning"], 1)
        self.assertEqual(metrics["tag_tp"], 1)
        self.assertEqual(metrics["tags_after_cleaning"], 1)

    def test_empty_predictions_have_undefined_precision_and_miss_gold_tags(self):
        row = ev.evaluate_one(example(), "base", "base", call=lambda *args: ('{"summary":"No details"}', {}))
        report = aggregate([row])
        self.assertIsNone(report["fact_quote_valid_rate"])
        self.assertIsNone(report["tag_precision_micro"])
        self.assertEqual(report["tag_recall_micro"], 0)
        self.assertEqual(report["tag_f1_micro"], 0)

    def test_failures_are_retained_and_excluded_from_paired_comparison(self):
        def fail(*args):
            raise RuntimeError("unavailable")
        error = ev.evaluate_one(example(), "base", "base", call=fail)
        invalid = ev.evaluate_one(example(), "tuned", "tuned", call=lambda *args: ("not json", {}))
        valid = ev.evaluate_one(example(), "base", "base", call=lambda *args: ('{"summary":"ok"}', {}))
        self.assertEqual(error["status"], "request_error")
        self.assertEqual(invalid["status"], "invalid_output")
        self.assertEqual(invalid["raw_response"], "not json")
        report = ev.summarize([valid, invalid])
        self.assertEqual(report["paired_success_count"], 0)
        self.assertEqual(report["all_attempts"]["tuned"]["invalid_outputs"], 1)

    def test_endpoint_uses_us(self):
        self.assertEqual(ev.llm.location_for(ev.TUNED_ENDPOINT), "us")

    def test_model_calls_share_prompt_and_settings_and_route_tuned_to_us(self):
        client = Mock()
        client.models.generate_content.return_value = Mock(
            text='{"summary":"ok"}', usage_metadata=None, model_version="resolved-version")
        with patch.object(ev.llm, "client", return_value=client) as factory:
            ev.request("gemini-3.5-flash-lite", example()["gold"]["prompt"])
            ev.request(ev.TUNED_ENDPOINT, example()["gold"]["prompt"])
        self.assertEqual(factory.call_args_list[-1].args, ("us",))
        first, second = client.models.generate_content.call_args_list
        self.assertEqual(first.kwargs["contents"], second.kwargs["contents"])
        self.assertEqual(first.kwargs["config"], second.kwargs["config"])
        self.assertEqual(first.kwargs["config"].temperature, 0)

    def test_loader_rejects_leakage_duplicates_and_changed_prompt(self):
        item = example()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            gold = root / "gold.jsonl"
            (root / "paper.jsonl").write_text(json.dumps(item["unit"]) + "\n")
            gold.write_text(json.dumps(item["gold"]) + "\n")
            self.assertEqual(len(ev.load_inputs(str(gold), str(root), {"paper": "test"})), 1)
            with self.assertRaisesRegex(ValueError, "held-out"):
                ev.load_inputs(str(gold), str(root), {"paper": "train"})
            gold.write_text((json.dumps(item["gold"]) + "\n") * 2)
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                ev.load_inputs(str(gold), str(root), {"paper": "test"})
            item["gold"]["prompt"] = "changed input"
            gold.write_text(json.dumps(item["gold"]) + "\n")
            with self.assertRaisesRegex(ValueError, "mismatch"):
                ev.load_inputs(str(gold), str(root), {"paper": "test"})

    def test_validate_only_writes_snapshot_without_model_calls(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            split = root / "split.json"
            split.write_text('{"split":{"paper":"test"}}')
            out = root / "result"
            with patch.object(sys, "argv", ["evaluate.py", "--split", str(split), "--out", str(out), "--validate-only"]), \
                 patch.object(ev, "load_inputs", return_value=[example()]), \
                 patch.object(ev, "request", side_effect=AssertionError("must not call model")):
                ev.main()
                self.assertTrue((out / "inputs.json").exists())
                self.assertTrue(json.loads((out / "config.json").read_text())["validate_only"])
                self.assertFalse((out / "predictions.jsonl").exists())
                with self.assertRaises(SystemExit):
                    ev.main()  # cannot overwrite an earlier evaluation


if __name__ == "__main__":
    unittest.main()
