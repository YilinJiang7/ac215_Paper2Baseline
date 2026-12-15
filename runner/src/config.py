"""Runner settings, read from environment variables each time they are needed."""
from __future__ import annotations

import os
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path


def _int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    return int(raw) if raw else default


@dataclass(frozen=True)
class Settings:
    data_root: Path
    work_dir: Path
    install_timeout: int  # seconds for creating the venv and installing dependencies
    run_timeout: int  # seconds for the generated program itself
    max_timeout: int  # upper bound for timeouts sent in a request
    kill_grace: int  # seconds between SIGTERM and SIGKILL
    max_log_bytes: int  # per log file; output after this is dropped
    memory_mb: int  # address-space limit for the program (Linux only), 0 = off
    max_file_mb: int  # largest file the program may write, 0 = off
    max_procs: int  # process limit for the program, 0 = off
    max_output_mb: int  # total size of files copied back from the workdir
    keep_workdir: bool
    uv_bin: str
    base_python: str  # interpreter the per-run venv is created from
    sandbox_user: str  # OS user the program runs as; empty = same user as the runner

    @property
    def generated_dir(self) -> Path:
        return self.data_root / "generated"

    @property
    def executions_dir(self) -> Path:
        return self.data_root / "executions"

    @property
    def datasets_dir(self) -> Path:
        return self.data_root / "datasets"


def get_settings() -> Settings:
    return Settings(
        data_root=Path(os.getenv("DATA_ROOT", "/data")),
        work_dir=Path(os.getenv("RUNNER_WORK_DIR") or Path(tempfile.gettempdir()) / "p2b-runner"),
        install_timeout=_int("RUNNER_INSTALL_TIMEOUT", 300),
        run_timeout=_int("RUNNER_RUN_TIMEOUT", 600),
        max_timeout=_int("RUNNER_MAX_TIMEOUT", 1800),
        kill_grace=_int("RUNNER_KILL_GRACE", 5),
        max_log_bytes=_int("RUNNER_MAX_LOG_BYTES", 2_000_000),
        memory_mb=_int("RUNNER_MEMORY_MB", 0),
        max_file_mb=_int("RUNNER_MAX_FILE_MB", 1024),
        max_procs=_int("RUNNER_MAX_PROCS", 0),
        max_output_mb=_int("RUNNER_MAX_OUTPUT_MB", 20),
        keep_workdir=os.getenv("RUNNER_KEEP_WORKDIR", "").lower() in {"1", "true", "yes"},
        uv_bin=os.getenv("RUNNER_UV_BIN", "uv"),
        base_python=os.getenv("RUNNER_BASE_PYTHON") or sys.executable,
        sandbox_user=os.getenv("RUNNER_SANDBOX_USER", "").strip(),
    )
