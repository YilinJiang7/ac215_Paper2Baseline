"""Files of one execution: status, result and logs.

Layout: <executions_dir>/<run_id>/<execution_id>/
    status.json   current state, rewritten as the execution moves on
    result.json   full ExecutionResult, written once at the end
    install.log   stdout.log   stderr.log
    outputs/      metrics file and small files the program created
"""
from __future__ import annotations

import json
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .result import ExecutionResult, Status

ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
LOG_STREAMS = {"install": "install.log", "stdout": "stdout.log", "stderr": "stderr.log"}
MAX_LOG_CHUNK = 256_000


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def valid_id(value: str) -> bool:
    return bool(ID_RE.match(value or ""))


def new_execution_id() -> str:
    """Sortable by creation time, unique enough for one run."""
    return f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:6]}"


def execution_dir(executions_dir: Path, run_id: str, execution_id: str) -> Path:
    if not valid_id(run_id) or not valid_id(execution_id):
        raise ValueError("run_id and execution_id may only contain letters, digits, '_' and '-'")
    return executions_dir / run_id / execution_id


def _write_json(path: Path, data: dict[str, Any]) -> None:
    """Write through a temp file so a reader never sees half a document."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:6]}.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def write_status(exec_dir: Path, run_id: str, execution_id: str, status: Status,
                 message: str = "", created_at: str | None = None) -> dict[str, Any]:
    previous = _read_json(exec_dir / "status.json") or {}
    data = {
        "run_id": run_id,
        "execution_id": execution_id,
        "status": status.value,
        "message": message,
        "created_at": created_at or previous.get("created_at") or now(),
        "updated_at": now(),
    }
    _write_json(exec_dir / "status.json", data)
    return data


def read_status(exec_dir: Path) -> dict[str, Any] | None:
    return _read_json(exec_dir / "status.json")


def write_result(exec_dir: Path, result: ExecutionResult) -> None:
    _write_json(exec_dir / "result.json", result.model_dump(mode="json"))


def read_result(exec_dir: Path) -> dict[str, Any] | None:
    return _read_json(exec_dir / "result.json")


def list_executions(executions_dir: Path, run_id: str) -> list[dict[str, Any]]:
    """Statuses of all executions of a run, oldest first."""
    if not valid_id(run_id):
        raise ValueError("invalid run_id")
    run_dir = executions_dir / run_id
    if not run_dir.is_dir():
        return []
    statuses = (read_status(p) for p in sorted(run_dir.iterdir()) if p.is_dir())
    return [s for s in statuses if s]


def read_log(exec_dir: Path, stream: str, offset: int = 0, limit: int = MAX_LOG_CHUNK) -> dict[str, Any]:
    """Return log bytes from `offset`, decoded, with the offset to ask for next."""
    if stream not in LOG_STREAMS:
        raise ValueError(f"stream must be one of {sorted(LOG_STREAMS)}")
    path = exec_dir / LOG_STREAMS[stream]
    offset = max(0, offset)
    limit = max(1, min(limit, MAX_LOG_CHUNK))
    if not path.is_file():
        return {"stream": stream, "offset": offset, "next_offset": offset, "text": "", "size": 0}
    size = path.stat().st_size
    with path.open("rb") as handle:
        handle.seek(min(offset, size))
        chunk = handle.read(limit)
    return {
        "stream": stream,
        "offset": min(offset, size),
        "next_offset": min(offset, size) + len(chunk),
        "text": chunk.decode("utf-8", errors="replace"),
        "size": size,
    }
