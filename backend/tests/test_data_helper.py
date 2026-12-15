"""The shipped dataset loader resolves required inputs without sample fallback."""
import pytest

from src._p2b_data import dataset_path, require_columns


def test_dataset_path_prefers_prepared_data_and_demo_is_explicit(tmp_path, monkeypatch):
    prepared = tmp_path / "prepared"
    prepared.mkdir()
    demo = tmp_path / "demo"
    demo.mkdir()
    (demo / "test.csv").write_text("sample")
    monkeypatch.setenv("P2B_DATA_DIR", str(prepared))

    with pytest.raises(FileNotFoundError, match="prepared.*test.csv"):
        dataset_path("test.csv")
    assert dataset_path("test.csv", demo_root=demo) == demo / "test.csv"

    (prepared / "test.csv").write_text("real data")
    assert dataset_path("test.csv") == prepared / "test.csv"

    monkeypatch.delenv("P2B_DATA_DIR")
    with pytest.raises(ValueError, match="P2B_DATA_DIR"):
        dataset_path("test.csv")


def test_dataset_path_rejects_paths_outside_prepared_data(tmp_path, monkeypatch):
    prepared = tmp_path / "prepared"
    prepared.mkdir()
    elsewhere = tmp_path / "outside.csv"
    elsewhere.touch()
    (prepared / "linked.csv").symlink_to(elsewhere)
    monkeypatch.setenv("P2B_DATA_DIR", str(prepared))

    for path in ("../outside.csv", elsewhere, "linked.csv"):
        with pytest.raises(ValueError, match="must be relative"):
            dataset_path(path)


def test_require_columns_reports_missing_names():
    require_columns("test.csv", ["text", "target"], ["target"])
    with pytest.raises(ValueError, match="test.csv.*missing required dataset columns: label"):
        require_columns("test.csv", ["text", "target"], ["label"])
