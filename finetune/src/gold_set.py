"""Gold set for unit_v1 (design doc section 8): 12 human-checked test-unit labels.

Each of the 6 test papers contributes 2 units: one `method` unit from the main
body, and one `experiments` or `training` unit (appendix allowed, since
hyperparameter appendices matter for reproduction). Picks are random with a
fixed seed, so they can be reproduced.

    uv run python src/gold_set.py select                    # pick the 12 units
    uv run python src/gold_set.py sheet --step1 data/step1  # build data/gold/review.html
    (open review.html in a browser, check every unit, click "Export")
    uv run python src/gold_set.py finalize --review ~/Downloads/gold_review.json --upload
"""

from __future__ import annotations

import argparse
import html
import json
import random
import re
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = ROOT.parent
SPLIT_FILE = REPO / "finetune_data" / "dataset" / "finetune-v1" / "split.json"
PAPERS_FILE = REPO / "finetune_data" / "dataset" / "finetune-v1" / "papers.csv"
LABELS = ROOT / "data" / "labels" / "unit_v1"
GOLD = ROOT / "data" / "gold"

SEED = 215
GCS_BUCKET = "paper2baseline-data-2026"
GCS_PREFIX = "datasets/finetune-v1/eval/unit_v1"
FACT_TYPES = ["dataset", "metric", "result", "hyperparameter", "other"]


def unit_no(r: dict) -> int:
    return int(r["unit_id"].rsplit(":u", 1)[1])


def main_body(r: dict) -> bool:
    return bool(re.match(r"\d", r["path"][0]))  # "3 Method" yes, "E Combining ..." no


def short_names() -> dict[str, str]:
    import csv
    with PAPERS_FILE.open() as f:
        return {row["arxiv_id"]: row["short_name"] for row in csv.DictReader(f)}


# ---------------------------------------------------------------- select
def select() -> list[dict]:
    split = json.loads(SPLIT_FILE.read_text())["split"]
    rng = random.Random(SEED)
    picks = []
    for pid in sorted(p for p, s in split.items() if s == "test"):
        rows = sorted((json.loads(l) for l in (LABELS / f"{pid}.jsonl").open()), key=unit_no)
        pools = {
            "method": [r for r in rows if r["tag"] == "method" and main_body(r)],
            "experiments_or_training": [r for r in rows if r["tag"] in ("experiments", "training")],
        }
        for kind, pool in pools.items():
            if not pool:
                raise SystemExit(f"{pid}: no candidate for {kind}")
            r = rng.choice(pool)
            picks.append({"unit_id": r["unit_id"], "paper_id": pid, "kind": kind, "tag": r["tag"],
                          "path": r["path"], "candidates": [c["unit_id"] for c in pool]})
    GOLD.mkdir(parents=True, exist_ok=True)
    payload = {"seed": SEED, "rule": "per test paper: 1 main-body method unit + 1 experiments/training unit",
               "units": picks}
    (GOLD / "selection.json").write_text(json.dumps(payload, indent=2) + "\n")
    names = short_names()
    for p in picks:
        print(f"{names.get(p['paper_id'], p['paper_id']):<14} {p['kind']:<24} {p['unit_id']:<16} "
              f"{' > '.join(p['path'])[:60]}  (from {len(p['candidates'])})")
    return picks


# ---------------------------------------------------------------- review sheet
def sheet(step1: Path) -> Path:
    sel = json.loads((GOLD / "selection.json").read_text())["units"]
    names = short_names()
    items = []
    for p in sel:
        label = next(json.loads(l) for l in (LABELS / f"{p['paper_id']}.jsonl").open()
                     if json.loads(l)["unit_id"] == p["unit_id"])
        unit = next(json.loads(l) for l in (step1 / "units" / "outline_v1" / f"{p['paper_id']}.jsonl").open()
                    if json.loads(l)["unit_id"] == p["unit_id"])
        items.append({"unit_id": p["unit_id"], "paper": names.get(p["paper_id"], p["paper_id"]),
                      "kind": p["kind"], "tag": label["tag"], "path": " > ".join(label["path"]),
                      "target_words": label["target_words"], "text": unit["text"], "output": label["output"]})
    page = TEMPLATE.replace("__DATA__", json.dumps(items, ensure_ascii=False).replace("</", "<\\/")) \
                   .replace("__FACT_TYPES__", json.dumps(FACT_TYPES))
    out = GOLD / "review.html"
    out.write_text(page)
    print(f"open {out}")
    return out


# ---------------------------------------------------------------- finalize
def finalize(review_file: Path, upload: bool) -> None:
    review = json.loads(review_file.read_text())
    sel = json.loads((GOLD / "selection.json").read_text())
    records, problems = [], []
    for p in sel["units"]:
        uid = p["unit_id"]
        label = next(json.loads(l) for l in (LABELS / f"{p['paper_id']}.jsonl").open()
                     if json.loads(l)["unit_id"] == uid)
        rv = review.get(uid)
        out = label["output"]
        if not rv or not rv.get("overall") or not rv.get("summary") \
                or any(not f.get("verdict") for f in rv.get("facts", [])) \
                or any(not t.get("verdict") for t in rv.get("tags", [])) \
                or len(rv.get("facts", [])) != len(out["facts"]) or len(rv.get("tags", [])) != len(out["secondary_tags"]):
            problems.append(uid)
            continue
        gold_facts = []
        for fact, v in zip(out["facts"], rv["facts"]):
            if v["verdict"] == "supported":
                gold_facts.append(fact)
            elif v["verdict"] == "wrong_type" and v.get("type"):
                gold_facts.append({**fact, "type": v["type"],
                                   "label": fact["label"] if v["type"] == "other" else None})
        gold_tags = [t for t, v in zip(out["secondary_tags"], rv["tags"]) if v["verdict"] == "ok"]
        missing = [m.strip() for m in rv.get("missing", "").splitlines() if m.strip()]
        records.append({
            "unit_id": uid, "paper_id": p["paper_id"], "split": "test", "kind": p["kind"],
            "tag": label["tag"], "path": label["path"], "prompt": label["prompt"],
            "teacher_model": label["teacher_model"], "unit_version": label["unit_version"],
            "teacher_output": out,
            "gold_output": {"summary": out["summary"], "facts": gold_facts, "secondary_tags": gold_tags},
            "missing_details": missing,
            "review": {
                "summary": rv["summary"], "summary_note": rv.get("summary_note", ""),
                "facts": [f["verdict"] for f in rv["facts"]], "tags": [t["verdict"] for t in rv["tags"]],
                "overall": rv["overall"], "note": rv.get("note", ""),
            },
            "reviewer": "Tong Zhou",
            "reviewed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        })
    if problems:
        raise SystemExit(f"review incomplete for: {problems}")

    with (GOLD / "gold.jsonl").open("w") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    facts = [v for r in records for v in r["review"]["facts"]]
    tags = [v for r in records for v in r["review"]["tags"]]
    summary = {
        "units": len(records),
        "facts_supported": facts.count("supported"), "facts_wrong_type": facts.count("wrong_type"),
        "facts_unsupported": facts.count("unsupported"), "facts_total": len(facts),
        "tags_ok": tags.count("ok"), "tags_total": len(tags),
        "summaries_ok": sum(r["review"]["summary"] == "ok" for r in records),
        "units_with_missing_details": sum(bool(r["missing_details"]) for r in records),
        "usable_as_is": sum(r["review"]["overall"] == "usable" for r in records),
    }
    (GOLD / "gold_stats.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))
    if upload:
        from google.cloud import storage
        bucket = storage.Client().bucket(GCS_BUCKET)
        for name in ("gold.jsonl", "gold_stats.json", "selection.json"):
            bucket.blob(f"{GCS_PREFIX}/{name}").upload_from_filename(str(GOLD / name))
            print(f"uploaded gs://{GCS_BUCKET}/{GCS_PREFIX}/{name}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("select")
    s = sub.add_parser("sheet")
    s.add_argument("--step1", type=Path, required=True)
    f = sub.add_parser("finalize")
    f.add_argument("--review", type=Path, required=True)
    f.add_argument("--upload", action="store_true")
    args = ap.parse_args()
    if args.cmd == "select":
        select()
    elif args.cmd == "sheet":
        sheet(args.step1)
    else:
        finalize(args.review, args.upload)


TEMPLATE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Gold Set Review</title>
<style>
:root{--bg:#f7f7f5;--panel:#fff;--ink:#1d1d1b;--mute:#6b6b66;--line:#e2e1dc;--acc:#2f5bd3;--ok:#1f7a4d;--bad:#b3261e;--warn:#a15c00;--hl:#fff1a8}
@media (prefers-color-scheme:dark){:root{--bg:#161615;--panel:#1f1f1d;--ink:#ecebe6;--mute:#a09f99;--line:#353531;--acc:#86a5ff;--ok:#5cc98f;--bad:#ff8a80;--warn:#f0b35a;--hl:#5a4d12}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.5 -apple-system,system-ui,sans-serif}
header{display:flex;gap:12px;align-items:center;padding:10px 16px;border-bottom:1px solid var(--line);background:var(--panel);position:sticky;top:0;z-index:2}
header h1{font-size:16px;margin:0}header .sp{flex:1}button{font:inherit;padding:6px 12px;border:1px solid var(--line);border-radius:6px;background:var(--panel);color:var(--ink);cursor:pointer}
button.pri{background:var(--acc);color:#fff;border-color:var(--acc)}
.wrap{display:grid;grid-template-columns:230px 1fr;min-height:calc(100vh - 50px)}
nav{border-right:1px solid var(--line);padding:8px;overflow:auto}nav a{display:block;padding:6px 8px;border-radius:6px;color:var(--ink);text-decoration:none;cursor:pointer}
nav a.on{background:var(--line)}nav a small{color:var(--mute);display:block}nav a .st{float:right}
main{display:grid;grid-template-columns:1fr 1fr;gap:0}section{padding:16px;overflow:auto;max-height:calc(100vh - 50px)}
section+section{border-left:1px solid var(--line)}h2{font-size:15px;margin:0 0 4px}h3{font-size:13px;text-transform:uppercase;letter-spacing:.04em;color:var(--mute);margin:18px 0 6px}
.meta{color:var(--mute);margin-bottom:10px}.src{white-space:pre-wrap;font-family:ui-serif,Georgia,serif;font-size:14px}
mark{background:var(--hl);color:inherit;border-radius:2px}mark sup{font-size:10px;color:var(--acc);font-weight:600}
.card{border:1px solid var(--line);border-radius:8px;padding:10px;margin:8px 0;background:var(--panel)}
.q{color:var(--mute);font-style:italic;margin:4px 0}.q.miss{color:var(--bad)}.opts{display:flex;flex-wrap:wrap;gap:10px;margin-top:6px}
.opts label{cursor:pointer}textarea{width:100%;font:inherit;padding:6px;border:1px solid var(--line);border-radius:6px;background:var(--panel);color:var(--ink);min-height:54px}
select{font:inherit}.pill{display:inline-block;padding:0 6px;border-radius:10px;border:1px solid var(--line);font-size:12px;color:var(--mute)}
@media (max-width:900px){.wrap{grid-template-columns:1fr}nav{display:flex;overflow-x:auto;border-right:0;border-bottom:1px solid var(--line)}main{grid-template-columns:1fr}section{max-height:none}section+section{border-left:0;border-top:1px solid var(--line)}}
</style></head><body>
<header><h1>Gold set review · unit_v1</h1><span id="prog" class="pill"></span><span class="sp"></span>
<button onclick="document.getElementById('imp').click()">Import</button><input id="imp" type="file" accept=".json" hidden>
<button class="pri" onclick="exportJson()">Export</button></header>
<div class="wrap"><nav id="nav"></nav><main><section id="left"></section><section id="right"></section></main></div>
<script>
const DATA=__DATA__, TYPES=__FACT_TYPES__, KEY="gold_review_unit_v1";
let R={}; try{R=JSON.parse(localStorage.getItem(KEY)||"{}")}catch(e){}
DATA.forEach(d=>{R[d.unit_id]=R[d.unit_id]||{facts:d.output.facts.map(()=>({})),tags:d.output.secondary_tags.map(()=>({})),missing:"",note:"",summary_note:""}});
let cur=0;
const esc=s=>String(s).replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
function save(){try{localStorage.setItem(KEY,JSON.stringify(R))}catch(e){}nav();}
function done(d){const r=R[d.unit_id];return r.summary&&r.overall&&r.facts.every(f=>f.verdict)&&r.tags.every(t=>t.verdict)}
function nav(){const n=DATA.filter(done).length;document.getElementById("prog").textContent=n+" / "+DATA.length+" done";
document.getElementById("nav").innerHTML=DATA.map((d,i)=>`<a class="${i==cur?"on":""}" onclick="show(${i})"><span class="st">${done(d)?"✅":"·"}</span>${esc(d.paper)}<small>${esc(d.kind.replace(/_/g," "))} · ${esc(d.unit_id.split(":")[1])}</small></a>`).join("")}
function highlight(text,quotes){let spans=[];quotes.forEach((q,i)=>{const at=text.indexOf(q.q);if(at>=0)spans.push([at,at+q.q.length,q.label])});
spans.sort((a,b)=>a[0]-b[0]);let out="",pos=0;spans.forEach(([s,e,l])=>{if(s<pos)return;out+=esc(text.slice(pos,s))+`<mark>${esc(text.slice(s,e))}<sup>${l}</sup></mark>`;pos=e});return out+esc(text.slice(pos))}
function radio(name,val,cur,label){return `<label><input type="radio" name="${name}" value="${val}" ${cur==val?"checked":""}> ${label}</label>`}
function show(i){cur=i;const d=DATA[i],r=R[d.unit_id],o=d.output;
const quotes=[...o.facts.map((f,k)=>({q:f.quote,label:"F"+(k+1)})),...o.secondary_tags.map((t,k)=>({q:t.quote,label:"T"+(k+1)}))];
document.getElementById("left").innerHTML=`<h2>${esc(d.paper)} · ${esc(d.path)}</h2><div class="meta">${esc(d.unit_id)} · primary tag <b>${esc(d.tag)}</b> · original text (quotes highlighted)</div><div class="src">${highlight(d.text,quotes)}</div>`;
let h=`<h2>Teacher label</h2><div class="meta">target ${d.target_words} words · summary ${o.summary.split(/\s+/).length} words</div>
<h3>Summary</h3><div class="card">${esc(o.summary)}<div class="opts">${radio("sum","ok",r.summary,"✅ faithful")}${radio("sum","errors",r.summary,"❌ has errors")}</div>
<textarea id="sumnote" placeholder="If errors: what is wrong?">${esc(r.summary_note)}</textarea></div>
<h3>Facts (${o.facts.length})</h3>`;
o.facts.forEach((f,k)=>{const v=r.facts[k];const found=d.text.includes(f.quote);
h+=`<div class="card"><b>F${k+1}</b> <span class="pill">${esc(f.type)}${f.label?": "+esc(f.label):""}</span> ${esc(f.text)}<div class="q ${found?"":"miss"}">“${esc(f.quote)}”${found?"":" (not located)"}</div>
<div class="opts">${radio("f"+k,"supported",v.verdict,"✅ supported")}${radio("f"+k,"unsupported",v.verdict,"❌ unsupported / misread")}${radio("f"+k,"wrong_type",v.verdict,"⚠️ wrong type →")}
<select id="ft${k}" ${v.verdict=="wrong_type"?"":"disabled"}><option value="">type…</option>${TYPES.map(t=>`<option ${v.type==t?"selected":""}>${t}</option>`).join("")}</select></div></div>`});
h+=`<h3>Secondary tags (${o.secondary_tags.length})</h3>`;
if(!o.secondary_tags.length)h+=`<div class="meta">none</div>`;
o.secondary_tags.forEach((t,k)=>{const v=r.tags[k];h+=`<div class="card"><b>T${k+1}</b> <span class="pill">${esc(t.tag)}</span><div class="q">“${esc(t.quote)}”</div>
<div class="opts">${radio("t"+k,"ok",v.verdict,"✅ justified")}${radio("t"+k,"wrong",v.verdict,"❌ not justified")}</div></div>`});
h+=`<h3>Missing key details</h3><textarea id="missing" placeholder="One per line, e.g. batch size 256 (Sec 4.1) not mentioned">${esc(r.missing)}</textarea>
<h3>Overall</h3><div class="card"><div class="opts">${radio("ov","usable",r.overall,"✅ usable as gold")}${radio("ov","needs_fix",r.overall,"⚠️ needs fixes (noted above)")}</div>
<textarea id="note" placeholder="Other notes">${esc(r.note)}</textarea></div>
<div class="opts"><button onclick="show(${Math.max(0,i-1)})">← Prev</button><button class="pri" onclick="show(${Math.min(DATA.length-1,i+1)})">Next →</button></div>`;
const right=document.getElementById("right");right.innerHTML=h;right.scrollTop=0;document.getElementById("left").scrollTop=0;
right.querySelectorAll("input[type=radio]").forEach(el=>el.onchange=()=>{const n=el.name;
if(n=="sum")r.summary=el.value;else if(n=="ov")r.overall=el.value;
else if(n[0]=="f"){const k=+n.slice(1);r.facts[k].verdict=el.value;const s=document.getElementById("ft"+k);s.disabled=el.value!="wrong_type";if(s.disabled){s.value="";delete r.facts[k].type}}
else if(n[0]=="t")r.tags[+n.slice(1)].verdict=el.value;save()});
o.facts.forEach((f,k)=>document.getElementById("ft"+k).onchange=e=>{r.facts[k].type=e.target.value;save()});
[["sumnote","summary_note"],["missing","missing"],["note","note"]].forEach(([id,key])=>document.getElementById(id).oninput=e=>{r[key]=e.target.value;save()});
nav()}
function exportJson(){const missing=DATA.filter(d=>!done(d)).map(d=>d.paper+" "+d.unit_id.split(":")[1]);
if(missing.length&&!confirm("Not finished: "+missing.join(", ")+". Export anyway?"))return;
const a=document.createElement("a");a.href=URL.createObjectURL(new Blob([JSON.stringify(R,null,2)],{type:"application/json"}));a.download="gold_review.json";a.click()}
document.getElementById("imp").onchange=e=>{const f=e.target.files[0];if(!f)return;f.text().then(t=>{try{const x=JSON.parse(t);Object.keys(x).forEach(k=>{if(R[k])R[k]=x[k]});save();show(cur)}catch(err){alert("Not a valid review file")}})};
show(0);
</script></body></html>
"""

if __name__ == "__main__":
    main()
