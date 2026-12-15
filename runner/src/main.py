"""Code Runner HTTP API (Agent 4, execution part).

Starts executions of Agent 3's generated code and serves their status, result
and logs. All state is in files under DATA_ROOT/executions, so the endpoints
only read what the executor wrote.
"""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import store
from .config import get_settings
from .executor import execute
from .result import Status
from .spec import read_metadata

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [code-runner] %(message)s",
)
logger = logging.getLogger("runner")

app = FastAPI(title="Paper2Baseline Code Runner", version="0.1.0")

# One execution at a time: generated programs are CPU heavy and share the box.
_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="execution")


class SpecIn(BaseModel):
    command: list[str] | str | None = None
    dependency_file: str | None = None
    metrics_path: str | None = None


class ExecutionRequest(BaseModel):
    run_id: str
    spec: SpecIn | None = None
    dataset_id: str | None = Field(default=None, description="folder under DATA_ROOT/datasets/<run_id>/")
    dataset_run_id: str | None = Field(default=None, description="parent run that owns the dataset")
    install_timeout: int | None = Field(default=None, gt=0)
    run_timeout: int | None = Field(default=None, gt=0)
    wait: bool = False


def _check_id(value: str, name: str) -> None:
    if not store.valid_id(value):
        raise HTTPException(status_code=422, detail=f"{name} may only contain letters, digits, '_' and '-'")


def _execution_dir(run_id: str, execution_id: str) -> Path:
    _check_id(run_id, "run_id")
    _check_id(execution_id, "execution_id")
    exec_dir = store.execution_dir(get_settings().executions_dir, run_id, execution_id)
    if not (exec_dir / "status.json").is_file():
        raise HTTPException(status_code=404, detail="Execution not found.")
    return exec_dir


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/executions")
def start_execution(request: ExecutionRequest) -> JSONResponse:
    settings = get_settings()
    _check_id(request.run_id, "run_id")
    run_dir = settings.generated_dir / request.run_id
    if not run_dir.is_dir():
        raise HTTPException(status_code=404, detail="Generated run not found.")

    dataset_run_id = request.run_id
    if request.dataset_run_id is not None:
        _check_id(request.dataset_run_id, "dataset_run_id")
        if request.dataset_id is None:
            raise HTTPException(status_code=422, detail="dataset_run_id requires dataset_id.")
        # A revised run has a new run_id; its dataset stays with the first run of the experiment.
        metadata = read_metadata(run_dir)
        owners = {request.run_id, metadata.get("parent_run_id"), metadata.get("experiment_id")}
        if request.dataset_run_id not in owners:
            raise HTTPException(status_code=422,
                                detail="Dataset must belong to this run, its parent or its experiment.")
        dataset_run_id = request.dataset_run_id

    data_dir = None
    if request.dataset_id is not None:
        _check_id(request.dataset_id, "dataset_id")
        data_dir = settings.datasets_dir / dataset_run_id / request.dataset_id
        if not data_dir.is_dir():
            raise HTTPException(status_code=404, detail="Dataset not found.")

    execution_id = store.new_execution_id()
    exec_dir = store.execution_dir(settings.executions_dir, request.run_id, execution_id)
    status = store.write_status(exec_dir, request.run_id, execution_id, Status.queued)
    logger.info("execution queued run_id=%s execution_id=%s wait=%s", request.run_id, execution_id, request.wait)

    future = _pool.submit(
        execute, run_dir, request.run_id, execution_id, settings=settings,
        spec_override=request.spec.model_dump() if request.spec else None, data_dir=data_dir,
        install_timeout=request.install_timeout, run_timeout=request.run_timeout,
    )
    if request.wait:
        return JSONResponse(future.result().model_dump(mode="json"))
    return JSONResponse(status, status_code=202)


@app.get("/executions/{run_id}")
def list_executions(run_id: str) -> list[dict[str, Any]]:
    _check_id(run_id, "run_id")
    return store.list_executions(get_settings().executions_dir, run_id)


@app.get("/executions/{run_id}/{execution_id}")
def get_execution(run_id: str, execution_id: str) -> dict[str, Any]:
    """The full result once the execution has finished, the current status before that."""
    exec_dir = _execution_dir(run_id, execution_id)
    return store.read_result(exec_dir) or store.read_status(exec_dir) or {}


@app.get("/executions/{run_id}/{execution_id}/logs")
def get_logs(run_id: str, execution_id: str,
             stream: str = Query("stdout", pattern="^(install|stdout|stderr)$"),
             offset: int = Query(0, ge=0),
             limit: int = Query(store.MAX_LOG_CHUNK, gt=0)) -> dict[str, Any]:
    """Log text from `offset`. Poll with the returned `next_offset` to follow a running program."""
    exec_dir = _execution_dir(run_id, execution_id)
    chunk = store.read_log(exec_dir, stream, offset, limit)
    # result.json is written just before the final status.json, so it counts as finished too.
    status = (store.read_result(exec_dir) or store.read_status(exec_dir) or {}).get("status")
    chunk["finished"] = status in {s.value for s in Status} - {"queued", "installing", "running"}
    return chunk
