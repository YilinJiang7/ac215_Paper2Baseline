"""Build fine-tuning dataset v1: verify the candidate papers, download PDFs,
split by paper, and write a manifest.

Run from finetune_data/ on a machine that can reach huggingface.co and arxiv.org:

    uv run python src/select_papers.py                # verify + download + split
    uv run python src/select_papers.py --split-only   # only (re)write split.json
    uv run python src/select_papers.py --upload       # also copy everything to GCS

Outputs:
    data/finetune-v1/pdfs/<arxiv_id>v<N>.pdf   (git-ignored, uploaded to GCS)
    dataset/finetune-v1/papers.csv             one row per selected paper
    dataset/finetune-v1/split.json             paper -> train / val / test
    dataset/finetune-v1/manifest.json          sources, filters, seed, sha256 per PDF
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
import re
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CANDIDATES = ROOT / "papers_candidates.csv"
VERSION = "finetune-v1"
PDF_DIR = ROOT / "data" / VERSION / "pdfs"
META_DIR = ROOT / "dataset" / VERSION

SEED = 215
SPLIT_PER_DOMAIN = {"train": 6, "val": 2, "test": 2}  # 10 per domain -> 18 / 6 / 6
MAX_PAGES = 40
PWC_DATASET = "pwc-archive/links-between-paper-and-code"
GCS_BUCKET = "paper2baseline-data-2026"
GCS_PREFIX = f"datasets/{VERSION}"
ARXIV_DELAY_S = 3.0  # arXiv asks for at most one request every 3 seconds
USER_AGENT = "paper2baseline-dataset-builder/0.1"


# ---------------------------------------------------------------- helpers
def load_candidates() -> list[dict]:
    with CANDIDATES.open() as f:
        return list(csv.DictReader(f))


def norm_repo(url: str) -> str:
    url = url.strip().lower().rstrip("/")
    url = re.sub(r"\.git$", "", url)
    return url.replace("http://", "https://").replace("www.github.com", "github.com")


def norm_title(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", t.lower()).strip()


def http_get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


# ---------------------------------------------------------------- PwC archive
def load_pwc_links() -> tuple[dict[str, list[dict]], str]:
    """Return {arxiv_id: [link rows]} and the dataset commit we actually read."""
    from datasets import load_dataset
    from huggingface_hub import HfApi

    revision = HfApi().dataset_info(PWC_DATASET).sha
    ds = load_dataset(PWC_DATASET, split="train", revision=revision)
    by_id: dict[str, list[dict]] = {}
    for row in ds:
        aid = (row.get("paper_arxiv_id") or "").strip()
        if aid:
            by_id.setdefault(aid, []).append(row)
    if not by_id:
        raise SystemExit(f"no rows with paper_arxiv_id; columns are {ds.column_names}")
    return by_id, revision


def pwc_check(rows: list[dict], expected_repo: str) -> dict:
    want = norm_repo(expected_repo)
    for r in rows:
        if norm_repo(r.get("repo_url") or "") == want:
            return {
                "pwc_found": True,
                "pwc_is_official": bool(r.get("is_official")),
                "pwc_mentioned_in_paper": bool(r.get("mentioned_in_paper")),
            }
    return {"pwc_found": False, "pwc_is_official": False, "pwc_mentioned_in_paper": False}


# ---------------------------------------------------------------- arXiv
def arxiv_meta(arxiv_id: str) -> dict:
    xml = http_get(f"https://export.arxiv.org/api/query?id_list={arxiv_id}")
    ns = {"a": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
    entry = ET.fromstring(xml).find("a:entry", ns)
    if entry is None or entry.find("a:title", ns) is None:
        raise ValueError(f"arXiv has no entry for {arxiv_id}")
    versioned = entry.find("a:id", ns).text.rsplit("/", 1)[-1]  # e.g. 1801.01290v2
    cat = entry.find("arxiv:primary_category", ns)
    return {
        "arxiv_versioned_id": versioned,
        "arxiv_title": " ".join(entry.find("a:title", ns).text.split()),
        "primary_category": cat.get("term") if cat is not None else "",
        "published": entry.find("a:published", ns).text[:10],
    }


def download_pdf(versioned_id: str) -> bytes:
    dest = PDF_DIR / f"{versioned_id}.pdf"
    if dest.exists():
        return dest.read_bytes()
    time.sleep(ARXIV_DELAY_S)
    data = http_get(f"https://arxiv.org/pdf/{versioned_id}")
    if not data.startswith(b"%PDF"):
        raise ValueError(f"{versioned_id}: response is not a PDF")
    dest.write_bytes(data)
    return data


def pdf_checks(data: bytes, repo: str) -> dict:
    import pymupdf

    doc = pymupdf.open(stream=data, filetype="pdf")
    text = re.sub(r"\s+", "", "".join(page.get_text() for page in doc).lower())
    repo_path = norm_repo(repo).removeprefix("https://github.com/")
    return {"pages": doc.page_count, "repo_in_pdf": repo_path in text}


# ---------------------------------------------------------------- split
def make_split(papers: list[dict]) -> dict[str, str]:
    """Split BY PAPER, stratified by domain, with a fixed seed."""
    rng = random.Random(SEED)
    split: dict[str, str] = {}
    for domain in sorted({p["domain"] for p in papers}):
        ids = sorted(p["arxiv_id"] for p in papers if p["domain"] == domain)
        rng.shuffle(ids)
        i = 0
        for name, n in SPLIT_PER_DOMAIN.items():
            for aid in ids[i : i + n]:
                split[aid] = name
            i += n
    return split


def write_split(papers: list[dict]) -> dict[str, str]:
    split = make_split(papers)
    META_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "seed": SEED,
        "unit": "paper",
        "per_domain": SPLIT_PER_DOMAIN,
        "split": {k: split[k] for k in sorted(split)},
    }
    (META_DIR / "split.json").write_text(json.dumps(payload, indent=2) + "\n")
    return split


# ---------------------------------------------------------------- verify
def verify(c: dict, pwc: dict[str, list[dict]]) -> tuple[dict, list[str]]:
    rec, problems = dict(c), []
    rec.update(pwc_check(pwc.get(c["arxiv_id"], []), c["official_repo"]))
    if not (rec["pwc_found"] and rec["pwc_is_official"]):
        problems.append("repo not marked official in PwC archive")
    time.sleep(ARXIV_DELAY_S)
    try:
        rec.update(arxiv_meta(c["arxiv_id"]))
    except Exception as e:  # network error or unknown id
        return rec, problems + [f"arXiv lookup failed: {e}"]
    if norm_title(rec["arxiv_title"]) != norm_title(c["title"]):
        problems.append(f"title mismatch: {rec['arxiv_title']!r}")
    if not rec["primary_category"].startswith("cs."):
        problems.append(f"not cs.*: {rec['primary_category']}")
    if problems:
        return rec, problems
    data = download_pdf(rec["arxiv_versioned_id"])
    rec["sha256"] = hashlib.sha256(data).hexdigest()
    rec.update(pdf_checks(data, c["official_repo"]))
    if rec["pages"] > MAX_PAGES:
        problems.append(f"{rec['pages']} pages > {MAX_PAGES}")
    return rec, problems


def upload() -> None:
    from google.cloud import storage

    bucket = storage.Client().bucket(GCS_BUCKET)
    for base in (PDF_DIR.parent, META_DIR):
        for path in sorted(base.rglob("*")):
            if path.is_file():
                blob = bucket.blob(f"{GCS_PREFIX}/{path.relative_to(base).as_posix()}")
                blob.upload_from_filename(str(path))
                print(f"uploaded gs://{GCS_BUCKET}/{blob.name}")


# ---------------------------------------------------------------- main
def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--split-only", action="store_true")
    ap.add_argument("--upload", action="store_true")
    args = ap.parse_args()

    candidates = load_candidates()
    main_set = [c for c in candidates if c["role"] == "main"]

    if args.split_only:
        print(json.dumps(write_split(main_set), indent=2))
        return

    PDF_DIR.mkdir(parents=True, exist_ok=True)
    pwc, pwc_revision = load_pwc_links()
    backups = {d: [c for c in candidates if c["role"] == "backup" and c["domain"] == d]
               for d in {c["domain"] for c in candidates}}

    selected, rejected = [], []
    for c in main_set:
        rec, problems = verify(c, pwc)
        while problems:  # swap in a backup from the same domain
            rejected.append({"arxiv_id": rec["arxiv_id"], "short_name": rec["short_name"], "reasons": problems})
            print(f"REJECT {rec['short_name']}: {problems}")
            if not backups[c["domain"]]:
                raise SystemExit(f"no backups left for {c['domain']}")
            rec, problems = verify(backups[c["domain"]].pop(0), pwc)
        print(f"OK     {rec['short_name']:<20} {rec['arxiv_versioned_id']:<14} {rec['pages']:>3}p")
        selected.append(rec)

    split = write_split(selected)
    for rec in selected:
        rec["split"] = split[rec["arxiv_id"]]

    with (META_DIR / "papers.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(selected[0].keys()))
        w.writeheader()
        w.writerows(selected)

    manifest = {
        "dataset": VERSION,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "sources": {"pwc_archive": PWC_DATASET, "pwc_revision": pwc_revision, "arxiv": "export.arxiv.org API"},
        "filters": {
            "domains": "10 each: RL, CV, NLP; arXiv primary category cs.*",
            "official_repo": "marked is_official in the PwC archive and equal to the expected repo",
            "max_pages": MAX_PAGES,
            "paper_type": "method papers 2018-2024 with a standalone official GitHub repo",
        },
        "split": {"seed": SEED, "unit": "paper", "per_domain": SPLIT_PER_DOMAIN},
        "papers": [
            {k: r[k] for k in ("arxiv_versioned_id", "short_name", "domain", "split",
                               "official_repo", "sha256", "pages", "repo_in_pdf")}
            for r in selected
        ],
        "rejected": rejected,
    }
    (META_DIR / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"\n{len(selected)} papers -> {META_DIR}")

    if args.upload:
        upload()


if __name__ == "__main__":
    main()
