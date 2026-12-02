"""Consume real backend stage events without estimating model completion time."""
import json
import time

import requests
import streamlit as st

MAIN_STAGES = {"papers": "Read papers", "matching": "Match goal",
               "code": "Find or build code", "validation": "Run & evaluate"}


def pipeline_events(backend_url, purpose, multipart, timeout):
    """Never retry a started experiment when its response stream is interrupted."""
    with requests.post(f"{backend_url}/pipeline/stream", data={"purpose": purpose},
                       files=multipart, timeout=(15, timeout), stream=True) as response:
        if response.status_code in {404, 405}:
            # An older backend has not started a pipeline at this route.
            yield {"type": "legacy"}
        else:
            response.raise_for_status()
            terminal = False
            for line in response.iter_lines(chunk_size=1):
                if not line:
                    continue
                event = json.loads(line)
                kind = event.get("type")
                if kind == "error":
                    raise ValueError(event.get("message", "Pipeline failed."))
                if kind == "result":
                    terminal = True
                if kind not in {"progress", "result", "heartbeat"}:
                    raise ValueError("Unexpected pipeline progress message.")
                yield event
                if terminal:
                    return
            raise ValueError("The progress connection ended before a result arrived. Check backend logs before retrying; processing may still be running.")
    with requests.post(f"{backend_url}/pipeline", data={"purpose": purpose},
                       files=multipart, timeout=(15, timeout)) as response:
        response.raise_for_status()
        yield {"type": "result", "result": response.json()}


def run_with_progress(backend_url, purpose, multipart, timeout):
    started = time.monotonic()
    states = {}
    slots = {}
    with st.container(border=True):
        status = st.empty()
        status.info("Starting your experiment…")
        bar = st.progress(0, text="0 / 4 main stages complete")
        st.caption("Stage completion is not a time estimate. Code generation and automatic repair can each take several minutes.")
        stages = st.empty()
        detail = st.empty()
        elapsed = st.empty()
        legacy = False
        try:
            for event in pipeline_events(backend_url, purpose, multipart, timeout):
                elapsed.caption(f"Elapsed: {int(time.monotonic() - started) // 60}m {int(time.monotonic() - started) % 60:02d}s · Connection active")
                kind = event["type"]
                if kind == "legacy":
                    legacy = True
                    bar.empty()
                    stages.empty()
                    status.info("Processing — live progress is unavailable on this backend")
                    detail.info("This backend version returns results only when the run finishes. No percentage is available.")
                elif kind == "progress":
                    stage, state = event["stage"], event["state"]
                    if stage in MAIN_STAGES:
                        states[stage] = state
                        completed = sum(states.get(s) in {"done", "skipped"} for s in MAIN_STAGES)
                        bar.progress(completed / len(MAIN_STAGES), text=f"{completed} / 4 main stages complete")
                        markers = {"done": "✓", "running": "◉", "skipped": "—", "error": "!"}
                        stages.text("  →  ".join(f"{markers.get(states.get(s), '○')} {label}" for s, label in MAIN_STAGES.items()))
                    if stage not in slots:
                        slots[stage] = st.empty()
                    marker = {"done": "✓", "running": "◉", "skipped": "—", "error": "!"}.get(state, "·")
                    slots[stage].text(f"{marker} {event['message']}")
                    status.info(event["message"])
                    detail.caption("Updates reflect backend stage changes; the timer also refreshes on connection heartbeats.")
                elif kind == "result":
                    if not legacy:
                        bar.progress(1.0, text="4 / 4 main stages finished (including skipped stages)")
                    status.success("Processing finished — review execution and evaluation results")
                    return event["result"]
        except Exception:
            status.error("Processing interrupted — see the error below")
            raise
    raise ValueError("No pipeline result was received.")
