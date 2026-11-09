"""Deterministic step-2 checks; quote validity does not establish factual support."""

from agent1.normalize import normalize, quote_ok
from agent1.summarize import clean
from agent1.unit_prompt import UnitOutput


def score(output: UnitOutput, unit: dict, gold: dict) -> dict:
    text = normalize(unit["text"])
    cleaned, _ = clean(output, {**unit, "text": text})
    predicted = {t.tag for t in cleaned.secondary_tags}
    expected = {t["tag"] for t in gold["gold_output"]["secondary_tags"]}
    return {
        "facts_total": len(output.facts),
        "fact_quotes_valid": sum(quote_ok(f.quote, text) for f in output.facts),
        "tags_total": len(output.secondary_tags),
        "tag_quotes_valid": sum(quote_ok(t.quote, text) for t in output.secondary_tags),
        "facts_after_cleaning": len(cleaned.facts),
        "tags_after_cleaning": len(cleaned.secondary_tags),
        "tag_tp": len(predicted & expected),
        "tag_fp": len(predicted - expected),
        "tag_fn": len(expected - predicted),
        "summary_words": len(output.summary.split()),
    }


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def aggregate(rows: list[dict]) -> dict:
    successful = [r for r in rows if r["status"] == "ok"]
    total = lambda key: sum(r["metrics"][key] for r in successful)
    tp, fp, fn = (total(k) for k in ("tag_tp", "tag_fp", "tag_fn"))
    return {
        "attempts": len(rows),
        "successes": len(successful),
        "success_rate": ratio(len(successful), len(rows)),
        "request_errors": sum(r["status"] == "request_error" for r in rows),
        "invalid_outputs": sum(r["status"] == "invalid_output" for r in rows),
        "schema_valid_rate_on_responses": ratio(len(successful), sum(r["status"] != "request_error" for r in rows)),
        "fact_quotes_valid": total("fact_quotes_valid"),
        "facts_total": total("facts_total"),
        "fact_quote_valid_rate": ratio(total("fact_quotes_valid"), total("facts_total")),
        "tag_quote_valid_rate": ratio(total("tag_quotes_valid"), total("tags_total")),
        "tag_tp": tp, "tag_fp": fp, "tag_fn": fn,
        "tag_precision_micro": ratio(tp, tp + fp),
        "tag_recall_micro": ratio(tp, tp + fn),
        "tag_f1_micro": ratio(2 * tp, 2 * tp + fp + fn),
        "mean_success_latency_seconds": ratio(sum(r["latency_seconds"] for r in successful), len(successful)),
        "mean_summary_words": ratio(total("summary_words"), len(successful)),
    }
