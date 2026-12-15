"""Length and format pilot for unit_v1 (design doc, section 8).

Labels every unit of a few train papers with the teacher under two length
settings and reports length adherence, quote validity and merged file sizes,
so the length rule can be frozen before full labelling.

    uv run python src/pilot.py --step1 <step 1 output dir> --out <dir>
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from agent1.summarize import summarize_unit
from agent1.unit_prompt import load_paper, target_words

PAPERS = ["1801.01290", "2006.11239", "1810.04805"]  # SAC (RL), DDPM (CV), BERT (NLP); all train
SETTINGS = {
    "A": {"ratio": 0.10, "min_words": 50, "max_words": 250},
    "B": {"ratio": 0.15, "min_words": 50, "max_words": 400},
}
WORKERS = 8


def run(step1: Path, out: Path) -> None:
    jobs = []
    for pid in PAPERS:
        units, context = load_paper(step1, pid)
        for u in units:
            if not u["skip"]:
                for name, length in SETTINGS.items():
                    jobs.append((name, length, u, context))

    def one(job):
        name, length, u, context = job
        r = summarize_unit(u, context, **length)
        return {"setting": name, "unit_id": u["unit_id"], "tag": u["tag"], "unit_words": u["words"],
                "target_words": target_words(u["words"], **length), **r}

    out.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(WORKERS) as pool, (out / "pilot.jsonl").open("w") as f:
        rows = []
        for row in pool.map(one, jobs):
            rows.append(row)
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    report(rows)


def report(rows: list[dict]) -> None:
    for name in SETTINGS:
        rs = [r for r in rows if r["setting"] == name]
        q = [r["quote_check"] for r in rs]
        ratio = [qq["summary_words"] / r["target_words"] for r, qq in zip(rs, q)]
        merged = defaultdict(int)
        for r in rs:
            merged[(r["unit_id"].split(":")[0], r["tag"])] += r["quote_check"]["summary_words"]
        print(f"setting {name} {SETTINGS[name]}  units={len(rs)}")
        print(f"  summary words: avg {sum(x['summary_words'] for x in q) / len(q):.0f}, "
              f"actual/target avg {sum(ratio) / len(ratio):.2f} (min {min(ratio):.2f}, max {max(ratio):.2f})")
        print(f"  facts/unit {sum(x['facts_total'] for x in q) / len(q):.1f}, "
              f"quote valid {sum(x['facts_valid'] for x in q)}/{sum(x['facts_total'] for x in q)}")
        print(f"  secondary tags/unit {sum(x['tags_total'] for x in q) / len(q):.2f}, "
              f"quote valid {sum(x['tags_valid'] for x in q)}/{sum(x['tags_total'] for x in q)}")
        print(f"  largest merged file (summary words, paper+tag): {max(merged.values())}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--step1", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--report-only", action="store_true")
    args = ap.parse_args()
    if args.report_only:
        report([json.loads(l) for l in (args.out / "pilot.jsonl").open()])
    else:
        run(args.step1, args.out)


if __name__ == "__main__":
    main()
