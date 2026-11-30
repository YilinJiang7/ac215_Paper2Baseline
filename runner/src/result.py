"""Data shapes shared by the runner: the run spec and the execution result."""
from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

SCHEMA_VERSION = "execution_v1"


class Status(str, Enum):
    queued = "queued"
    installing = "installing"
    running = "running"
    succeeded = "succeeded"  # program exited with code 0
    failed = "failed"  # program exited with a non-zero code
    timeout = "timeout"  # program was killed at the run timeout
    install_failed = "install_failed"  # venv or dependency install failed or timed out
    invalid_spec = "invalid_spec"  # no usable entry command or bad paths
    error = "error"  # the runner itself failed


FINISHED = {Status.succeeded, Status.failed, Status.timeout, Status.install_failed,
            Status.invalid_spec, Status.error}


class RunSpec(BaseModel):
    """How to install and start one generated codebase."""

    command: list[str]
    dependency_file: str | None = None
    metrics_path: str = "metrics.json"
    source: str = "request"  # request | metadata | fallback


class PhaseResult(BaseModel):
    name: str  # install | run
    command: list[str]
    exit_code: int | None = None
    duration_s: float = 0.0
    timed_out: bool = False
    timeout_s: int = 0
    logs: dict[str, str] = Field(default_factory=dict)  # stream name -> file name
    tails: dict[str, str] = Field(default_factory=dict)  # stream name -> last lines
    truncated: dict[str, bool] = Field(default_factory=dict)


class OutputFile(BaseModel):
    path: str
    bytes: int
    copied: bool


class ExecutionResult(BaseModel):
    schema_version: str = SCHEMA_VERSION
    run_id: str
    execution_id: str
    status: Status
    message: str = ""
    code_sha256: str | None = None
    code_revision: int | None = None
    spec: RunSpec | None = None
    dataset_id: str | None = None
    data_dir: str | None = None
    phases: list[PhaseResult] = Field(default_factory=list)
    error_summary: str = ""
    metrics_raw: Any = None
    metrics_error: str = ""
    output_files: list[OutputFile] = Field(default_factory=list)
    limits: dict[str, int] = Field(default_factory=dict)
    created_at: str = ""
    started_at: str = ""
    finished_at: str = ""
