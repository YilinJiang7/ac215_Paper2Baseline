"""/process with Agent 1 replaced by a fake: caching, file layout and error handling.
No model is called."""

import importlib
import json
import sys
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient

from agent1 import merge

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

BODY = ("We propose a simple method and release code at https://github.com/example/repo. "
        "See also https://github.com/ for hosting. ") * 6


def make_pdf(text: str) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_textbox(pymupdf.Rect(50, 50, 550, 800), text, fontsize=9)
    return doc.tobytes()


def fake_result(paper_id: str) -> dict:
    units = [
        {"unit_id": f"{paper_id}:u1", "path": ["Abstract"], "tag": "abstract", "skip": "verbatim",
         "char_span": [0, 10], "text": "Abstract We propose a method."},
        {"unit_id": f"{paper_id}:u2", "path": ["3 Method"], "tag": "method", "skip": None,
         "char_span": [10, 20], "text": "body"},
    ]
    results = {f"{paper_id}:u2": {
        "summary": "The method.", "facts": [{"type": "hyperparameter", "label": None, "text": "lr 3e-4", "quote": "q"}],
        "secondary_tags": [{"tag": "training", "quote": "we train with lr 3e-4"}]}}
    return {
        "title": "A Paper",
        "metadata": {"title": "A Paper", "authors": ["A. Author"], "description": "About a method.",
                     "overall_summary": "Summary.", "capabilities": ["cap"], "method_names": ["M"], "keywords": ["k"]},
        "merged": merge.merge_paper(units, results),
        "outline": {"source": "embedded_toc", "headings": []},
        "pipeline_version": "v-test",
        "schema_version": "paper-skill-v2", "outline_version": "outline_v2", "unit_version": "unit_v1",
        "meta_version": "meta_v1", "models": {"unit": "tuned"},
        "stats": {"pages": 1, "units": 2, "summarized": 1, "missing": 0, "seconds": 0.1},
    }


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_ROOT", str(tmp_path))
    import src.main as main
    main = importlib.reload(main)
    calls = []

    def fake_run(pdf, paper_id="paper", **kw):
        calls.append(paper_id)
        return fake_result(paper_id)

    version = {"value": "v-test"}
    monkeypatch.setattr(main, "run_agent1", fake_run)
    monkeypatch.setattr(main, "pipeline_version", lambda: version["value"])
    return main, TestClient(main.app), calls, version, tmp_path


def post(client, data: bytes, name: str = "paper.pdf"):
    return client.post("/process", files={"file": (name, data, "application/pdf")})


def test_rejects_non_pdf_and_empty(app):
    _, client, calls, _, _ = app
    assert post(client, b"x", "notes.txt").status_code == 400
    assert post(client, b"").status_code == 400
    assert calls == []


def test_writes_complete_skill(app):
    main, client, calls, _, root = app
    r = post(client, make_pdf(BODY))
    assert r.status_code == 200, r.text
    m = r.json()
    skill = root / "skills" / m["paper_id"]
    assert m["available_resources"] == ["abstract", "method", "training"]  # a list, as the backend expects
    assert m["resource_units"]["training"] == {"primary": [], "secondary": ["u2"]}
    assert m["pipeline_version"] == "v-test" and m["source_sha256"].startswith(m["paper_id"])
    assert m["github_urls"] == ["https://github.com/example/repo"]  # bare github.com dropped
    for name in ("SKILL.md", "manifest.json", "outline.json", "sections.jsonl",
                 "references/method.md", "references/training.md", "references/abstract.md"):
        assert (skill / name).exists(), name
    assert (root / "uploads" / f"{m['paper_id']}.pdf").exists()


def test_reuses_skill_only_for_same_pipeline_version(app):
    _, client, calls, version, _ = app
    pdf = make_pdf(BODY)
    post(client, pdf)
    post(client, pdf)
    assert len(calls) == 1  # second upload served from cache
    version["value"] = "v-new"  # e.g. a new tuned endpoint or prompt version
    m = post(client, pdf).json()
    assert len(calls) == 2


def test_scanned_pdf_rejected_and_not_stored(app):
    _, client, calls, _, root = app
    r = post(client, make_pdf("Fig 1"))
    assert r.status_code == 400 and "OCR" in r.json()["detail"]
    assert calls == [] and not any((root / "uploads").iterdir())


def test_agent1_failure_leaves_no_manifest(app, monkeypatch):
    main, client, _, _, root = app

    def boom(*a, **k):
        raise RuntimeError("quota")

    monkeypatch.setattr(main, "run_agent1", boom)
    r = post(client, make_pdf(BODY))
    assert r.status_code == 502 and "quota" in r.json()["detail"]
    assert not list((root / "skills").glob("*/manifest.json"))
