"""Stub of the Agent Backend API for browser end-to-end tests.

The real backend calls Vertex AI, GitHub, the paper processor, the dataset
agent and the runner. The browser tests check the user flow through the
frontend, so this stub answers the same routes with fixed data instead.

The response shapes follow backend/src/main.py:
  POST /pipeline/stream   NDJSON: progress events, then one result or error
  POST /pipeline          the same result as one JSON object
  GET  /generated/{run_id}/download   a ZIP of the generated code
  GET  /health

The scenario is chosen by a marker in the experiment purpose:
  "[fail]"    the stream ends with an error event
  "[legacy]"  /pipeline/stream answers 404, as an older backend would, so the
              frontend must fall back to POST /pipeline
  otherwise   a successful run with generated code and an Agent 4 evaluation

GET /_stub/requests returns what the frontend sent, so tests can check the
request contract (purpose and uploaded files) as well as the page.
"""
from __future__ import annotations

import asyncio
import io
import json
import zipfile
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import Response, StreamingResponse

RUN_ID = "e2e_run"
FAIL_MESSAGE = "Paper processing failed for paper.pdf: stub processor error"
# A short pause between events so the browser sees the progress view update.
EVENT_DELAY_S = 0.15

app = FastAPI(title="Paper2Baseline backend stub")
received: list[dict[str, Any]] = []


def paper(index: int, filename: str) -> dict[str, Any]:
    return {
        "paper_id": f"paper{index}",
        "title": f"Stub paper {index}",
        "source_filename": filename,
        "overall_summary": f"Summary of stub paper {index}.",
        "capabilities": ["text classification"],
        "available_resources": ["problem", "method", "experiments"],
    }


def match(index: int) -> dict[str, Any]:
    return {
        "paper_id": f"paper{index}",
        "title": f"Stub paper {index}",
        "decision": "relevant",
        "reason": f"Stub paper {index} matches the experiment purpose.",
        "selected_resources": ["method", "experiments"],
        "useful_aspects": ["Clear training recipe"],
        "mismatches_or_gaps": [],
    }


def validation() -> dict[str, Any]:
    execution = {
        "run_id": RUN_ID,
        "execution_id": "e2e_exec",
        "status": "succeeded",
        "metrics_raw": {"accuracy": 0.81},
        "spec": {"command": ["python", "main.py", "--split", "test"]},
        "phases": [{"name": "run", "exit_code": 0, "duration_s": 1.5,
                    "tails": {"stdout": "stub training finished"}}],
    }
    report = {
        "verdict": "ok",
        "reason": "Metrics are plausible for a small synthetic run.",
        "comparability": "not_comparable",
        "needs_repair": False,
    }
    dataset = {
        "run_id": RUN_ID, "dataset_id": "e2e_data", "mode": "synthetic",
        "source": "stub", "files": [{"path": "test.csv", "format": "csv", "split": "test",
                                     "rows": 20, "columns": ["text", "label"]}],
    }
    return {
        "status": "succeeded",
        "dataset": dataset,
        "attempts": [{"outcome": "succeeded", "execution": execution, "evaluation_report": report}],
    }


def pipeline_result(purpose: str, filenames: list[str]) -> dict[str, Any]:
    papers = [paper(i, name) for i, name in enumerate(filenames, 1)]
    return {
        "experiment_purpose": purpose,
        "papers": papers,
        "purpose_matches": [match(i) for i in range(1, len(papers) + 1)],
        "selected_paper_ids": [p["paper_id"] for p in papers],
        "code_result": {
            "mode": "generated_codebase",
            "generated": {
                "run_id": RUN_ID,
                "summary": "Generated a stub baseline implementation.",
                "assumptions": ["A small synthetic dataset is enough for a smoke run."],
                "files": ["main.py", "pyproject.toml", "README.md"],
                "review": {"status": "ok", "writer_revisions": 1, "changes": ["Added a test split."]},
            },
            "validation": validation(),
        },
    }


async def record(route: str, purpose: str, files: list[UploadFile]) -> list[str]:
    names = []
    for upload in files:
        content = await upload.read()
        names.append(upload.filename or "paper.pdf")
        received.append({"route": route, "purpose": purpose, "filename": names[-1],
                         "content_type": upload.content_type, "bytes": len(content)})
    return names


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/_stub/requests")
def stub_requests() -> list[dict[str, Any]]:
    return received


@app.delete("/_stub/requests")
def clear_stub_requests() -> dict[str, str]:
    received.clear()
    return {"status": "cleared"}


@app.post("/pipeline/stream")
async def pipeline_stream(purpose: str = Form(...), files: list[UploadFile] = File(...)):
    if "[legacy]" in purpose:
        raise HTTPException(status_code=404, detail="Not Found")
    names = await record("/pipeline/stream", purpose, files)

    async def events():
        steps = [("papers", "running", f"Reading paper 1/{len(names)}: {names[0]}")]
        if "[fail]" in purpose:
            final = {"type": "error", "status_code": 502, "message": FAIL_MESSAGE}
        else:
            steps += [
                ("papers", "done", f"Processed {len(names)} paper(s)"),
                ("matching", "running", "Matching methods to your experiment"),
                ("matching", "done", f"Selected {len(names)} relevant paper(s)"),
                ("code", "running", "Finding or generating a reviewed implementation"),
                ("code", "done", "Code selection or generation completed"),
                ("validation", "running", "Validating generated code"),
                ("validation", "done", "Validation finished: succeeded"),
            ]
            final = {"type": "result", "result": pipeline_result(purpose, names)}
        yield json.dumps({"type": "heartbeat"}) + "\n"
        for stage, state, message in steps:
            await asyncio.sleep(EVENT_DELAY_S)
            yield json.dumps({"type": "progress", "stage": stage, "state": state,
                              "message": message}) + "\n"
        yield json.dumps(final) + "\n"

    return StreamingResponse(events(), media_type="application/x-ndjson")


@app.post("/pipeline")
async def pipeline(purpose: str = Form(...), files: list[UploadFile] = File(...)) -> dict[str, Any]:
    names = await record("/pipeline", purpose, files)
    if "[fail]" in purpose:
        raise HTTPException(status_code=502, detail=FAIL_MESSAGE)
    return pipeline_result(purpose, names)


@app.get("/generated/{run_id}/download")
def download(run_id: str) -> Response:
    if run_id != RUN_ID:
        raise HTTPException(status_code=404, detail="Unknown generated run.")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("main.py", "print('stub baseline')\n")
        archive.writestr("README.md", "# Stub baseline\n")
    return Response(content=buffer.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="generated_code_{run_id}.zip"'})
