"""Unit tests for producing data: the Hub slice, the generator and the file writers."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from conftest import HUB_PLAN

from src.card import DatasetPlan, FileSpec
from src.fetch import FetchError, fetch_file
from src.synth import generate
from src.tables import describe, stats_for, write_arrays, write_table

PLAN = DatasetPlan.model_validate(HUB_PLAN)
TEXT_FILE = FileSpec.model_validate({"path": "train.csv", "columns": [
    {"name": "text", "type": "text"}, {"name": "label", "type": "int", "role": "label"}]})


def test_fetch_renames_orders_and_caps(hub):
    frame = fetch_file(TEXT_FILE, PLAN, 25)
    assert list(frame.columns) == ["text", "label"] and len(frame) == 25
    assert hub["calls"] == [("stanfordnlp/imdb", None, "train", 25)]


def test_fetch_without_expected_columns_keeps_everything(hub):
    frame = fetch_file(FileSpec(path="train.csv"), PLAN, 5)
    assert set(frame.columns) == {"text", "label", "extra"}


@pytest.mark.parametrize("rows, message", [
    ([{"review": "x"}], "no column for \\['label'\\]"),
    ([], "returned no rows"),
    (ConnectionError("offline"), "could not load"),
    ([{"review": ["a", "b"], "sentiment": 1}], "not a plain value"),
])
def test_fetch_failures(hub, rows, message):
    hub["rows"] = rows
    with pytest.raises(FetchError, match=message):
        fetch_file(TEXT_FILE, PLAN, 5)


def test_generated_table_matches_schema_and_is_reproducible():
    spec = FileSpec.model_validate({"path": "train.csv", "columns": [
        {"name": "id", "type": "int", "role": "id"}, {"name": "age", "type": "float"},
        {"name": "visits", "type": "int"}, {"name": "city", "type": "category", "classes": ["nyc", "sf"]},
        {"name": "note", "type": "text"},
        {"name": "outcome", "type": "category", "role": "label", "classes": ["neg", "pos", "neutral"]}]})
    frame = generate(spec, 200, seed=1)
    assert list(frame.columns) == ["id", "age", "visits", "city", "note", "outcome"]
    assert len(frame) == 200 and list(frame["id"][:3]) == [0, 1, 2]
    assert set(frame["outcome"]) == {"neg", "pos", "neutral"} and set(frame["city"]) <= {"nyc", "sf"}
    assert frame["note"].str.split().str.len().eq(11).all()

    pd.testing.assert_frame_equal(frame, generate(spec, 200, seed=1))
    assert not frame.equals(generate(spec, 200, seed=2))
    other_file = generate(spec.model_copy(update={"path": "test.csv"}), 200, seed=1)
    assert not frame["age"].equals(other_file["age"])


def test_generated_features_carry_the_label():
    frame = generate(TEXT_FILE, 400, seed=0)
    means = generate(FileSpec.model_validate({"path": "t.csv", "columns": [
        {"name": "x", "type": "float"}, {"name": "y", "type": "int", "role": "label"}]}), 400, 0).groupby("y")["x"].mean()
    assert means[1] - means[0] > 0.5
    share = frame[frame["label"] == 1]["text"].str.contains("bravo").mean()
    assert 0.8 < share < 1.0  # mostly, not always: some rows are noise


def test_regression_label_and_default_columns():
    frame = generate(FileSpec.model_validate({"path": "r.csv", "columns": [
        {"name": "a", "type": "float"}, {"name": "b", "type": "float"},
        {"name": "target", "type": "float", "role": "label"}]}), 100, 0)
    assert np.allclose(frame["target"], frame["a"] + frame["b"], atol=0.5)

    default = generate(FileSpec(path="d.csv"), 30, 0)
    assert list(default.columns) == ["feature_0", "feature_1", "feature_2", "feature_3", "label"]


def test_generated_image_arrays_and_image_in_table_is_refused():
    spec = FileSpec.model_validate({"path": "train.npz", "format": "npz", "columns": [
        {"name": "X", "type": "image", "shape": [8, 8, 3]}, {"name": "y", "type": "int", "role": "label"}]})
    arrays = generate(spec, 20, 0)
    assert arrays["X"].shape == (20, 8, 8, 3) and arrays["X"].dtype == np.float32
    assert 0 <= arrays["X"].min() and arrays["X"].max() <= 1 and set(arrays["y"]) <= {0, 1}
    with pytest.raises(ValueError, match="npz"):
        generate(spec.model_copy(update={"format": "csv"}), 5, 0)


@pytest.mark.parametrize("fmt, reader", [
    ("csv", pd.read_csv), ("parquet", pd.read_parquet), ("jsonl", lambda p: pd.read_json(p, lines=True))])
def test_table_formats_roundtrip_and_card_entry(tmp_path, fmt, reader):
    frame = generate(TEXT_FILE, 20, 0)
    path = tmp_path / "sub" / f"train.{fmt}"
    write_table(frame, path, fmt)
    pd.testing.assert_frame_equal(reader(path), frame)

    info = describe(TEXT_FILE.model_copy(update={"format": fmt}), path, frame)
    assert info.rows == 20 and info.columns == ["text", "label"] and info.bytes > 0
    assert sum(info.label_stats["label"]["counts"].values()) == 20


def test_delimited_text_without_header_is_split_by_plain_line_code(tmp_path):
    spec = FileSpec.model_validate({"path": "train.txt", "delimiter": "\\t", "header": False, "columns": [
        {"name": "text", "type": "text"}, {"name": "label", "type": "int", "role": "label"}]})
    assert spec.delimiter == "\t"
    frame = pd.DataFrame({"text": ['a "quoted", line', "tab\there\nand a break"], "label": [1, 0]})
    path = tmp_path / "train.txt"
    write_table(frame, path, spec.format, spec.delimiter, spec.header)
    lines = [line.split("\t") for line in path.read_text().splitlines()]
    assert lines == [['a "quoted", line', "1"], ["tab here and a break", "0"]]

    info = describe(spec, path, frame)
    assert info.delimiter == "\t" and info.header is False and info.rows == 2
    assert FileSpec(path="a.csv").delimiter == "," and FileSpec(path="a.csv", delimiter="").delimiter == ","
    assert describe(FileSpec(path="a.parquet", format="parquet"), path, frame).delimiter is None
    with pytest.raises(ValueError):
        FileSpec(path="a.csv", delimiter="::")


def test_csv_without_header_keeps_standard_quoting(tmp_path):
    frame = pd.DataFrame({"text": ["a, b"], "label": [1]})
    write_table(frame, tmp_path / "t.csv", "csv", ",", False)
    assert (tmp_path / "t.csv").read_text() == '"a, b",1\n'


def test_array_file_and_unknown_format(tmp_path):
    arrays = {"X": np.zeros((4, 2)), "y": np.array([0, 1, 1, 0])}
    write_arrays(arrays, tmp_path / "a.npz")
    assert np.load(tmp_path / "a.npz")["y"].tolist() == [0, 1, 1, 0]
    spec = FileSpec.model_validate({"path": "a.npz", "format": "npz", "columns": [
        {"name": "y", "type": "int", "role": "label"}]})
    assert describe(spec, tmp_path / "a.npz", arrays).label_stats["y"]["counts"] == {"0": 2, "1": 2}
    with pytest.raises(ValueError):
        write_table(pd.DataFrame(), tmp_path / "x.xlsx", "xlsx")


def test_label_stats_kinds():
    assert stats_for([0, 1, 1])["counts"] == {"0": 1, "1": 2}
    assert stats_for(["pos", "neg", "pos"])["counts"] == {"neg": 1, "pos": 2}
    numeric = stats_for([1.0, 2.0, 3.0])
    assert numeric["kind"] == "numeric" and numeric["mean"] == 2.0 and round(numeric["variance"], 3) == 0.667
