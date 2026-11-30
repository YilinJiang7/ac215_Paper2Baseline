"""Run one generated codebase from the command line, without the HTTP service.

    uv run python -m src.cli <run_dir> [--data-dir DIR] [--command "python main.py"] [--out DIR]

The result is written to <out>/executions/<run_id>/<execution_id>/ (default
<out> is DATA_ROOT) and printed as JSON. Exit code 0 means the program succeeded.
"""
from __future__ import annotations

import argparse
import dataclasses
import logging
import sys
from pathlib import Path

from . import store
from .config import get_settings
from .executor import execute
from .result import Status


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m src.cli", description=__doc__.splitlines()[0])
    parser.add_argument("run_dir", type=Path, help="folder with the generated code")
    parser.add_argument("--data-dir", type=Path, help="dataset folder to copy into the run as data/")
    parser.add_argument("--command", help="entry command, overrides the metadata and the fallback")
    parser.add_argument("--dependency-file", help="e.g. pyproject.toml or requirements.txt")
    parser.add_argument("--metrics-path", help="where the program writes its metrics (default metrics.json)")
    parser.add_argument("--out", type=Path, help="data root to write executions/ under (default DATA_ROOT)")
    parser.add_argument("--install-timeout", type=int)
    parser.add_argument("--run-timeout", type=int)
    parser.add_argument("--keep-workdir", action="store_true", help="leave the scratch copy for inspection")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format="%(asctime)s %(levelname)s [code-runner] %(message)s")
    run_dir = args.run_dir.resolve()
    if not run_dir.is_dir():
        parser.error(f"not a folder: {args.run_dir}")
    if not store.valid_id(run_dir.name):
        parser.error("the run folder name may only contain letters, digits, '_' and '-'")

    settings = get_settings()
    if args.out:
        settings = dataclasses.replace(settings, data_root=args.out.resolve())
    if args.keep_workdir:
        settings = dataclasses.replace(settings, keep_workdir=True)

    spec = {"command": args.command, "dependency_file": args.dependency_file,
            "metrics_path": args.metrics_path}
    result = execute(run_dir, run_dir.name, store.new_execution_id(), settings=settings,
                     spec_override=spec, data_dir=args.data_dir.resolve() if args.data_dir else None,
                     install_timeout=args.install_timeout, run_timeout=args.run_timeout)
    print(result.model_dump_json(indent=2))
    exec_dir = store.execution_dir(settings.executions_dir, result.run_id, result.execution_id)
    print(f"result written to {exec_dir}", file=sys.stderr)
    return 0 if result.status is Status.succeeded else 1


if __name__ == "__main__":
    sys.exit(main())
