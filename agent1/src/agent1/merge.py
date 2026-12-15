"""Step 3 merge (design doc section 6): regroup step 2 unit results by topic.

Step 2 produces one result per unit, in paper order. Agent 2 reads Paper
Skills by topic (`method`, `training`, ...), so this module regroups the
results into one resource per tag:

- a unit's primary tag gets its full summary and all its facts (listed first);
- each secondary tag gets only the evidence quote, the facts relevant to that
  tag, and `see`, which points to the unit's primary resource;
- a unit tagged `other` gets its own resource named after its heading;
- the abstract is stored verbatim; references, acknowledgements and front
  matter get no resource.

Pure code, no model call, so the same inputs always give the same files.

    uv run python -m agent1.merge --step1 <step 1 dir> --labels <labels dir> --out <dir>
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

# design doc section 6: which fact types a secondary entry carries
SECONDARY_FACT_TYPES: dict[str, set[str]] = {
    "training": {"hyperparameter"},
    "implementation": {"hyperparameter"},
    "data": {"dataset"},
    "results": {"metric", "result"},
    "experiments": {"metric", "result"},
}
NO_RESOURCE = {"references", "acknowledgements", "front_matter"}
_NUMBER = re.compile(r"^(?:\d+(?:\.\d+)*|[A-Z]|[IVXL]+)\.?\s+(?=\S)")


def local_id(unit_id: str) -> str:
    """'2006.11239:u4' -> 'u4' (ids inside one paper's folder)."""
    return unit_id.rsplit(":", 1)[-1]


def other_name(heading: str, taken: set[str]) -> str:
    """'7 Broader Impact' -> 'other-broader-impact', unique within the paper."""
    title = _NUMBER.sub("", heading) if len(heading.split()) > 1 else heading
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "section"
    name, n = f"other-{slug}", 2
    while name in taken:
        name, n = f"other-{slug}-{n}", n + 1
    taken.add(name)
    return name


# ---------------------------------------------------------------- merge
def merge_paper(units: list[dict], results: dict[str, dict]) -> dict:
    """Merge one paper.

    units:   step 1 units in document order (units.jsonl)
    results: unit_id -> step 2 output {"summary", "facts", "secondary_tags"}

    Returns {"resources": {name: {"tag", "heading", "units": [...]}},
             "available_resources": {name: {"primary": [...], "secondary": [...]}},
             "sections": [one step 2 result per unit], "missing": [unit ids]}
    """
    resources: dict[str, dict] = {}
    sections, missing, taken = [], [], set()

    def add(name: str, heading: str, entry: dict) -> None:
        title = heading if name.startswith("other-") else name.replace("_", " ").title()
        resources.setdefault(name, {"tag": name, "heading": title, "units": []})["units"].append(entry)

    for u in units:
        if u["skip"] in NO_RESOURCE:
            continue
        uid, path = local_id(u["unit_id"]), u["path"]

        if u["skip"] == "verbatim":  # abstract: stored as written, not summarized
            text = re.sub(r"^abstract[\s.:-]*", "", u["text"], flags=re.I)
            add(u["tag"], path[-1], {"unit_id": uid, "path": path, "match": "primary", "verbatim": text})
            continue

        out = results.get(u["unit_id"])
        if out is None:  # e.g. a unit whose step 2 call failed
            missing.append(u["unit_id"])
            continue

        primary = other_name(path[-1], taken) if u["tag"] == "other" else u["tag"]
        add(primary, path[-1], {"unit_id": uid, "path": path, "match": "primary",
                                "summary": out["summary"], "facts": out["facts"]})
        for t in out["secondary_tags"]:
            wanted = SECONDARY_FACT_TYPES.get(t["tag"], set())
            add(t["tag"], path[-1], {
                "unit_id": uid, "path": path, "match": "secondary", "see": primary,
                "evidence": t["quote"], "facts": [f for f in out["facts"] if f["type"] in wanted],
            })
        sections.append({"unit_id": uid, "path": path, "tag": u["tag"], "resource": primary,
                         "char_span": u["char_span"], **out})

    for r in resources.values():  # primary entries first, then secondary; document order within each
        r["units"].sort(key=lambda e: e["match"] != "primary")
    available = {
        name: {"primary": [e["unit_id"] for e in r["units"] if e["match"] == "primary"],
               "secondary": [e["unit_id"] for e in r["units"] if e["match"] == "secondary"]}
        for name, r in resources.items()
    }
    return {"resources": resources, "available_resources": available, "sections": sections, "missing": missing}


# ---------------------------------------------------------------- markdown
def _fact_line(f: dict) -> str:
    kind = f["label"] if f["type"] == "other" and f.get("label") else f["type"]
    return f"- {f['text']} ({kind})"


def render_markdown(name: str, resource: dict) -> str:
    """references/<name>.md, the file the backend's load_resources() reads."""
    lines = [f"# {resource['heading']}", ""]
    for e in resource["units"]:
        where = " > ".join(e["path"])
        if "verbatim" in e:
            lines += [e["verbatim"], ""]
        elif e["match"] == "primary":
            lines += [f"## {where}", "", e["summary"], ""]
            if e["facts"]:
                lines += ["Key details:", *[_fact_line(f) for f in e["facts"]], ""]
        else:
            lines += [f"## Also in {where} (main entry: {e['see']})", "", f'Evidence: "{e["evidence"]}"', ""]
            if e["facts"]:
                lines += [*[_fact_line(f) for f in e["facts"]], ""]
    return "\n".join(lines).rstrip() + "\n"


def write_paper(skill_dir: Path, merged: dict) -> dict:
    """Write references/<name>.json + .md and sections.jsonl; return available_resources."""
    refs = skill_dir / "references"
    refs.mkdir(parents=True, exist_ok=True)
    keep = set()
    for name, r in merged["resources"].items():
        (refs / f"{name}.json").write_text(json.dumps(r, indent=2, ensure_ascii=False) + "\n")
        (refs / f"{name}.md").write_text(render_markdown(name, r))
        keep |= {f"{name}.json", f"{name}.md"}
    for stale in refs.glob("*"):  # a rerun into the same folder must not leave old resources behind
        if stale.suffix in (".json", ".md") and stale.name not in keep:
            stale.unlink()
    with (skill_dir / "sections.jsonl").open("w") as f:
        for s in merged["sections"]:
            f.write(json.dumps(s, ensure_ascii=False) + "\n")
    return merged["available_resources"]


# ---------------------------------------------------------------- CLI: merge teacher labels
def _read_jsonl(path: Path) -> list[dict]:
    return [json.loads(l) for l in path.read_text().splitlines() if l.strip()]


def main() -> None:
    ap = argparse.ArgumentParser(description="Merge step 2 results (teacher labels) into Paper Skill references")
    ap.add_argument("--step1", type=Path, required=True, help="step 1 output dir (units/outline_v1/)")
    ap.add_argument("--labels", type=Path, required=True, help="folder of <paper_id>.jsonl label records")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--papers", nargs="*")
    args = ap.parse_args()

    report = {}
    for f in sorted((args.step1 / "units" / "outline_v1").glob("*.jsonl")):
        pid = f.stem
        if args.papers and pid not in args.papers:
            continue
        label_file = args.labels / f"{pid}.jsonl"
        results = {r["unit_id"]: r["output"] for r in _read_jsonl(label_file)} if label_file.exists() else {}
        merged = merge_paper(_read_jsonl(f), results)
        write_paper(args.out / pid, merged)
        words = {n: len(render_markdown(n, r).split()) for n, r in merged["resources"].items()}
        report[pid] = {"resources": len(words), "largest": max(words.items(), key=lambda kv: kv[1]),
                       "missing": merged["missing"]}
        print(f"{pid:<12} {len(words):>2} resources  largest {report[pid]['largest'][0]} "
              f"({report[pid]['largest'][1]} words)" + (f"  missing {merged['missing']}" if merged["missing"] else ""))
    (args.out / "_merge_report.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
