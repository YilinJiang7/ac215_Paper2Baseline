"""Prepare one dataset for a run: requirement, plan, files, card."""
from __future__ import annotations

import json
import logging
import re
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import pandas as pd

from .card import CARD_FILE, DataRequirement, DatasetCard, DatasetPlan, FileInfo
from .config import Settings, get_settings
from .fetch import FetchError, fetch_file
from .requirement import read_metadata, resolve_requirement
from .resolve import make_plan, paper_dataset_text, synthetic
from .synth import generate
from .tables import describe, write_arrays, write_table

logger = logging.getLogger("dataset-agent")
ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def valid_id(value: str) -> bool:
    return bool(ID_RE.match(value or ""))


def new_dataset_id() -> str:
    return f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:6]}"


def latest_card(settings: Settings, run_id: str) -> dict[str, Any] | None:
    """The newest finished dataset of a run, or None."""
    run_dir = settings.datasets_dir / run_id
    if not valid_id(run_id) or not run_dir.is_dir():
        return None
    for folder in sorted((p for p in run_dir.iterdir() if p.is_dir()), reverse=True):
        try:
            return json.loads((folder / CARD_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
    return None


def _write_files(requirement: DataRequirement, plan: DatasetPlan, target: Path, settings: Settings,
                 rows: int) -> list[FileInfo]:
    infos = []
    for spec in requirement.files:
        path = target / spec.path
        if plan.mode == "huggingface":
            data = fetch_file(spec, plan, rows, settings.scan_rows, settings.seed)
        else:
            data = generate(spec, rows, settings.seed)
        if isinstance(data, pd.DataFrame):
            write_table(data, path, spec.format, spec.delimiter, spec.header)
        else:
            write_arrays(data, path)
        infos.append(describe(spec, path, data))
    return infos


def _build(requirement: DataRequirement, plan: DatasetPlan, target: Path, settings: Settings,
           notes: list[str]) -> list[FileInfo]:
    """Write the files, shrinking once if they are over the size cap."""
    rows = settings.max_rows if plan.mode == "huggingface" else settings.synthetic_rows
    infos = _write_files(requirement, plan, target, settings, rows)
    total = sum(info.bytes for info in infos)
    if total > settings.max_bytes:
        smaller = max(10, int(rows * settings.max_bytes / total * 0.9))
        notes.append(f"over the {settings.max_bytes} byte cap at {rows} rows per file; reduced to {smaller}")
        shutil.rmtree(target)
        target.mkdir(parents=True)
        infos = _write_files(requirement, plan, target, settings, smaller)
    return infos


def prepare(run_id: str, *, settings: Settings | None = None, llm_factory: Callable[[], Any],
            requirement: dict[str, Any] | None = None, run_dir: Path | None = None,
            force: bool = False, synthetic_only: bool = False) -> DatasetCard:
    """Return the dataset card for `run_id`, preparing the dataset if there is none yet."""
    settings = settings or get_settings()
    if not valid_id(run_id):
        raise ValueError("run_id may only contain letters, digits, '_' and '-'")
    if not force and (existing := latest_card(settings, run_id)):
        logger.info("dataset reused run_id=%s dataset_id=%s", run_id, existing.get("dataset_id"))
        return DatasetCard.model_validate(existing)

    run_dir = run_dir or settings.generated_dir / run_id
    if not run_dir.is_dir():
        raise FileNotFoundError(run_id)

    need = resolve_requirement(run_dir, settings, llm_factory, requirement)
    if synthetic_only and need.needs_data and need.files:
        plan = synthetic("synthetic data was requested")
    else:
        paper_ids = read_metadata(run_dir).get("paper_ids") or []
        plan = make_plan(need, paper_dataset_text(settings, paper_ids), llm_factory)

    dataset_id = new_dataset_id()
    final = settings.datasets_dir / run_id / dataset_id
    building = final.with_name(f".{dataset_id}.building")  # renamed when complete
    building.mkdir(parents=True)
    notes = [plan.reason] if plan.reason else []
    try:
        if plan.mode == "none":
            infos: list[FileInfo] = []
        else:
            try:
                infos = _build(need, plan, building, settings, notes)
            except FetchError as exc:
                notes.append(f"fetch failed, generated instead: {exc}")
                logger.warning("dataset_fetch failed run_id=%s repo_id=%s error=%s", run_id, plan.repo_id, exc)
                plan = synthetic("fetch failed")
                shutil.rmtree(building)
                building.mkdir(parents=True)
                infos = _build(need, plan, building, settings, notes)

        fetched = plan.mode == "huggingface"
        for info in infos:
            for name, stats in info.label_stats.items():
                if len(stats.get("counts", {"a": 0, "b": 0})) < 2:
                    notes.append(f"{info.path}: label {name!r} has a single class in this sample")
        if plan.mode == "synthetic":
            notes.append("generated data: scores on it cannot be compared with the paper's results")
        card = DatasetCard(
            run_id=run_id, dataset_id=dataset_id,
            mode="none" if plan.mode == "none" else "synthetic" if not fetched
            else "paper_dataset_subset" if plan.is_paper_dataset else "substitute_dataset",
            source=f"huggingface:{plan.repo_id}" if fetched else "generated" if plan.mode == "synthetic" else "",
            repo_id=plan.repo_id if fetched else "", config=plan.config if fetched else None,
            column_mapping=plan.column_mapping if fetched else {},
            files=infos, requirement=need,
            caps={"max_rows": settings.max_rows, "scan_rows": settings.scan_rows,
                  "synthetic_rows": settings.synthetic_rows,
                  "max_bytes": settings.max_bytes},
            seed=None if fetched or plan.mode == "none" else settings.seed,
            notes=notes, created_at=datetime.now(timezone.utc).isoformat(),
        )
        (building / CARD_FILE).write_text(json.dumps(card.model_dump(mode="json"), indent=2, ensure_ascii=False),
                                          encoding="utf-8")
        building.rename(final)
    except Exception:
        shutil.rmtree(building, ignore_errors=True)
        raise
    logger.info("dataset ready run_id=%s dataset_id=%s mode=%s files=%d requirement_source=%s",
                run_id, dataset_id, card.mode, len(infos), need.source)
    return card
