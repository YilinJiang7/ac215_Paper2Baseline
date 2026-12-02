from __future__ import annotations

import asyncio
import json
import logging
import threading
import os
import re
from typing import Any

import requests
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from .code_agent import CodeAgent, zip_generated_run
from .llm import LLMClient
from .purpose_agent import PurposeMatchingAgent
from .result_evaluator import ExecutionNotFinished, evaluate_execution
from .skills import list_manifests
from .validation import validate_generated

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [agent-backend] %(message)s",
)
logger = logging.getLogger(__name__)
# The Google SDK logs one "AFC is enabled" and one "HTTP Request" line per call;
# our own llm_call line already records model, latency and tokens.
for _noisy in ("google_genai", "httpx"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)

app = FastAPI(title="Paper2Baseline Agent Backend", version="0.1.0")
PROCESSOR_URL = os.getenv("PAPER_PROCESSOR_URL", "http://paper-processor:8001")
# MS3 Agent 1 makes one LLM call per paper unit, so a paper can take minutes.
PROCESSOR_TIMEOUT = float(os.getenv("PAPER_PROCESSOR_TIMEOUT", "600"))
RUN_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")


class EvaluationRequest(BaseModel):
    run_id: str = Field(pattern=RUN_ID_PATTERN.pattern)
    execution_id: str | None = Field(
        default=None, pattern=RUN_ID_PATTERN.pattern,
        description="An execution of the Code Runner; the newest one of the run when omitted.",
    )


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/skills")
def skills() -> list[dict[str, Any]]:
    return list_manifests()


async def read_pipeline_uploads(purpose: str, files: list[UploadFile]):
    if not purpose.strip():
        raise HTTPException(status_code=400, detail="Experiment purpose is required.")
    if not files:
        raise HTTPException(status_code=400, detail="At least one paper is required.")
    return [(upload.filename or "paper.pdf", await upload.read()) for upload in files]


def run_pipeline(purpose: str, uploads: list[tuple[str, bytes]], progress=None) -> dict[str, Any]:
    emit = progress or (lambda *args: None)
    manifests = []

    # Agent 1 service: PDF -> Paper Skill
    for index, (filename, content) in enumerate(uploads, 1):
        emit("papers", "running", f"Reading paper {index}/{len(uploads)}: {filename}")
        logger.info("Sending %s to Paper Processor", filename)
        try:
            response = requests.post(
                f"{PROCESSOR_URL}/process",
                files={
                    "file": (
                        filename,
                        content,
                        "application/pdf",
                    )
                },
                timeout=PROCESSOR_TIMEOUT,
            )
            response.raise_for_status()
        except Exception as exc:
            detail = getattr(getattr(exc, "response", None), "text", str(exc))
            raise HTTPException(
                status_code=502,
                detail=f"Paper processing failed for {filename}: {detail}",
            ) from exc
        manifests.append(response.json())

    emit("papers", "done", f"Processed {len(manifests)} paper(s)")
    paper_ids = [m["paper_id"] for m in manifests]
    emit("matching", "running", "Matching methods to your experiment")

    # Agent 2: purpose matching with selective skill-resource loading.
    try:
        llm = LLMClient()
        llm.progress = emit
        matcher = PurposeMatchingAgent(llm)
        matches = matcher.run(purpose, paper_ids)
    except Exception as exc:
        logger.exception("Purpose matching failed")
        raise HTTPException(status_code=500, detail=f"Purpose matching failed: {exc}") from exc

    selected_ids = [
        item["paper_id"]
        for item in matches
        if item["decision"] in {"relevant", "partially_relevant"}
    ]

    emit("matching", "done", f"Selected {len(selected_ids)} relevant paper(s)")

    # Agent 3: GitHub search first; generate only when no suitable repo is found.
    code_result = None
    if selected_ids:
        try:
            emit("code", "running", "Finding or generating a reviewed implementation")
            agent = CodeAgent(llm)
            agent.progress = emit
            code_result = agent.run(purpose, selected_ids)
        except Exception as exc:
            logger.exception("Code agent failed")
            raise HTTPException(status_code=500, detail=f"Code agent failed: {exc}") from exc

        emit("code", "done", "Code selection or generation completed")
        dataset_url = os.getenv("DATASET_AGENT_URL", "").rstrip("/")
        runner_url = os.getenv("RUNNER_URL", "").rstrip("/")
        if code_result.get("mode") == "generated_codebase" and dataset_url and runner_url:
            emit("validation", "running", "Validating generated code")
            validate_generated(agent, code_result, dataset_url, runner_url, progress=emit)
            emit("validation", "done", f"Validation finished: {code_result['validation'].get('status', 'unknown')}")
        else:
            emit("validation", "skipped", "Repository recommendation only" if code_result.get("mode") == "existing_repository" else "Agent 4 services are not configured")
    else:
        emit("code", "skipped", "No relevant paper selected")
        emit("validation", "skipped", "No generated code to validate")

    return {
        "experiment_purpose": purpose,
        "papers": manifests,
        "purpose_matches": matches,
        "selected_paper_ids": selected_ids,
        "code_result": code_result,
    }


@app.post("/pipeline")
async def pipeline(purpose: str = Form(...), files: list[UploadFile] = File(...)) -> dict[str, Any]:
    uploads = await read_pipeline_uploads(purpose, files)
    return await run_in_threadpool(run_pipeline, purpose, uploads)


@app.post("/pipeline/stream")
async def pipeline_stream(purpose: str = Form(...), files: list[UploadFile] = File(...)):
    """NDJSON progress with heartbeats and exactly one terminal result or error."""
    uploads = await read_pipeline_uploads(purpose, files)

    async def events():
        loop = asyncio.get_running_loop()
        queue = asyncio.Queue()
        disconnected = threading.Event()

        def publish(event):
            if not disconnected.is_set():
                loop.call_soon_threadsafe(queue.put_nowait, event)

        def progress(stage, state, message):
            if disconnected.is_set():
                raise RuntimeError("Progress client disconnected; stopping before the next stage")
            publish({"type": "progress", "stage": stage, "state": state, "message": message})

        def work():
            try:
                publish({"type": "result", "result": run_pipeline(purpose, uploads, progress)})
            except HTTPException as exc:
                publish({"type": "error", "status_code": exc.status_code, "message": str(exc.detail)})
            except Exception:
                logger.exception("Streaming pipeline failed")
                publish({"type": "error", "status_code": 500, "message": "Pipeline failed; see backend logs."})

        task = asyncio.create_task(run_in_threadpool(work))
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=10)
                except asyncio.TimeoutError:
                    event = {"type": "heartbeat"}
                yield json.dumps(event, ensure_ascii=False) + "\n"
                if event["type"] in {"result", "error"}:
                    break
        finally:
            disconnected.set()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    return StreamingResponse(events(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"})


@app.get("/generated/{run_id}/download")
def download_generated(run_id: str) -> Response:
    # Reject ".." and other odd ids so the endpoint can only zip a generated run.
    if not RUN_ID_PATTERN.match(run_id):
        raise HTTPException(status_code=404, detail="Unknown generated run.")
    try:
        payload = zip_generated_run(run_id)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Unknown generated run.")
    return Response(
        content=payload,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="generated_code_{run_id}.zip"'
        },
    )


@app.post("/evaluations")
def create_evaluation(request: EvaluationRequest) -> dict[str, Any]:
    """Agent 4, evaluation step: judge one finished execution of a generated codebase.

    Reads the Code Runner's result and the dataset card from the shared data
    folder, so this service does not call the runner.
    """
    # A plain `def`: the model call blocks, and FastAPI runs sync endpoints in a worker thread.
    try:
        return evaluate_execution(request.run_id, request.execution_id)
    except ExecutionNotFinished as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Unknown run or execution.") from exc
    except Exception as exc:
        logger.exception("Evaluation failed")
        raise HTTPException(status_code=500, detail=f"Evaluation failed: {exc}") from exc
