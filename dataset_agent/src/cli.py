"""Prepare a dataset for one generated codebase from the command line.

    uv run python -m src.cli <run_dir> [--out DIR] [--requirement FILE] [--synthetic] [--force]

The dataset is written to <out>/datasets/<run_id>/<dataset_id>/ (default <out>
is DATA_ROOT) and its card is printed as JSON.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import logging
import sys
from pathlib import Path

from .config import get_settings
from .prepare import prepare, valid_id
from .requirement import RequirementError


def _llm():
    from .llm import LLMClient

    return LLMClient()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m src.cli", description=__doc__.splitlines()[0])
    parser.add_argument("run_dir", type=Path, help="folder with the generated code")
    parser.add_argument("--out", type=Path, help="data root to write datasets/ under (default DATA_ROOT)")
    parser.add_argument("--requirement", type=Path, help="JSON file with the data requirement (skips inference)")
    parser.add_argument("--synthetic", action="store_true", help="generate data, do not use the Hub")
    parser.add_argument("--force", action="store_true", help="prepare a new dataset even if one exists")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format="%(asctime)s %(levelname)s [dataset-agent] %(message)s")
    run_dir = args.run_dir.resolve()
    if not run_dir.is_dir():
        parser.error(f"not a folder: {args.run_dir}")
    if not valid_id(run_dir.name):
        parser.error("the run folder name may only contain letters, digits, '_' and '-'")

    settings = get_settings()
    if args.out:
        settings = dataclasses.replace(settings, data_root=args.out.resolve())
    requirement = json.loads(args.requirement.read_text(encoding="utf-8")) if args.requirement else None
    try:
        card = prepare(run_dir.name, settings=settings, llm_factory=_llm, requirement=requirement,
                       run_dir=run_dir, force=args.force, synthetic_only=args.synthetic)
    except RequirementError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(card.model_dump_json(indent=2))
    print(f"dataset written to {settings.datasets_dir / card.run_id / card.dataset_id}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
