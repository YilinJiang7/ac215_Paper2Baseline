"""Reuse and no-overwrite rules of the pipeline data steps, with GCS replaced by a dict.

    uv run --with pytest pytest tests
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import pipeline_steps as ps  # noqa: E402

DS = "gs://bucket/datasets/finetune-v1"


@pytest.fixture
def gcs(monkeypatch, tmp_path):
    store: dict[str, str] = {}

    def list_names(uri):
        p = uri.rstrip("/") + "/"
        return sorted(k[len(p):] for k in store if k.startswith(p))

    calls = []
    monkeypatch.setattr(ps, "list_names", list_names)
    monkeypatch.setattr(ps, "read_text", lambda uri: store.get(uri))
    monkeypatch.setattr(ps, "_run", lambda cmd: calls.append(cmd))
    monkeypatch.setattr(ps, "download_prefix", lambda uri, dest: 0)
    monkeypatch.setattr(ps, "upload_dir", lambda src, uri: 0)
    monkeypatch.setattr(ps, "SPLIT_FILE", tmp_path / "split.json")
    store[f"{DS}/split.json"] = '{"split": {}}'
    return store, calls


def test_step1_reuses_existing_units(gcs):
    store, calls = gcs
    store[f"{DS}/units/outline_v1/2006.11239.jsonl"] = "{}"
    assert ps.step1(DS) == DS and calls == []  # no model call, no rebuild


def test_step1_never_overwrites(gcs):
    store, _ = gcs
    store[f"{DS}/units/outline_v1/2006.11239.jsonl"] = "{}"
    with pytest.raises(RuntimeError, match="bump outline_version"):
        ps.step1(DS, reuse=False)


def test_labels_complete_counts_recorded_failures():
    rec = {"expected_units": 329, "stats": {"labels": 328}, "failures": [{"unit_id": "x"}]}
    assert ps.labels_complete(rec)
    assert not ps.labels_complete({**rec, "failures": []})
    assert not ps.labels_complete(None)


def test_labels_reuses_complete_labels(gcs):
    store, calls = gcs
    store[f"{DS}/labels/unit_v1/_run.json"] = json.dumps({
        "expected_units": 2, "stats": {"labels": 2}, "failures": [],
        "teacher_model": "gemini-3.8-flash", "git_commit": "abc"})
    assert ps.labels(DS) == DS and calls == []


def test_labels_resumes_when_incomplete(gcs):
    store, calls = gcs
    store[f"{DS}/labels/unit_v1/_run.json"] = json.dumps({"expected_units": 5, "stats": {"labels": 2}, "failures": []})
    ps.labels(DS, limit=3)
    assert calls and "src/label_units.py" in calls[0] and calls[0][-2:] == ["--limit", "3"]
    assert ps.SPLIT_FILE.exists()  # fetched from the bucket for label_units.py


def test_tuning_files_refuses_to_replace_different_published_files(gcs, tmp_path, monkeypatch):
    store, _ = gcs
    monkeypatch.setattr(ps, "ROOT", tmp_path)
    local = tmp_path / "data" / "unit_v1"
    local.mkdir(parents=True)
    for name in ps.TUNING_FILES:
        (local / name).write_text("same")
        store[f"{DS}/vertex/unit_v1/{name}"] = "same"
    assert ps.tuning_files(DS) == f"{DS}/vertex/unit_v1"  # identical: passes, nothing uploaded
    store[f"{DS}/vertex/unit_v1/train.jsonl"] = "different"
    with pytest.raises(RuntimeError, match="publish"):
        ps.tuning_files(DS)
