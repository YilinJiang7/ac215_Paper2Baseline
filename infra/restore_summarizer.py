"""Restore serving for the exact, previously evaluated Gemini summarizer.

Operator-only recovery: no training, model copy, dedicated machine or GPU.
The original model version/checkpoint is retained. State makes operations resumable.
Run: uv run --project infra --with google-auth --with requests python infra/restore_summarizer.py
"""
import datetime as dt
import json
from pathlib import Path
import time

import google.auth
from google.auth.transport.requests import AuthorizedSession

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "infra/evidence/gke/summarizer-recovery.json"
BASE = "https://aiplatform.us.rep.googleapis.com/v1/"
PARENT = "projects/959795059814/locations/us"
MODEL = PARENT + "/models/1610107235529129984@1"
DISPLAY = "paper2baseline-ms5-summarizer"


def main():
    credentials, _ = google.auth.default()
    session = AuthorizedSession(credentials)
    state = json.loads(STATE.read_text()) if STATE.exists() else {
        "started_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "model": MODEL, "checkpoint_id": "2", "training_job_id": "6959540267426775040",
        "purpose": "Restore the original evaluated model; no model promotion or retraining",
    }
    if state["model"] != MODEL or state["checkpoint_id"] != "2":
        raise RuntimeError("Recovery state refers to a different model; inspect before proceeding")

    def save():
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps(state, indent=2) + "\n")

    def request(method, path, **kwargs):
        response = session.request(method, BASE + path, timeout=45, **kwargs)
        if not response.ok:
            raise RuntimeError(f"{method} {path}: HTTP {response.status_code}: {response.text[:900]}")
        return response.json()

    def wait(operation):
        deadline = time.monotonic() + 900
        while True:
            data = request("GET", operation)
            if data.get("done"):
                if "error" in data:
                    raise RuntimeError(json.dumps(data["error"]))
                return data.get("response", {})
            if time.monotonic() > deadline:
                raise RuntimeError("Operation still pending; rerun to resume: " + operation)
            time.sleep(10)

    model = request("GET", MODEL)
    labels = model.get("labels", {})
    if (model.get("modelSourceInfo", {}).get("sourceType") != "GENIE" or
            labels.get("google-vertex-llm-tuning-job-id") != "6959540267426775040" or
            model.get("versionId") != "1" or model.get("defaultCheckpointId") != "2"):
        raise RuntimeError("Model identity does not match the original evaluated managed Gemini model")

    if "endpoint" not in state:
        if "create_operation" not in state:
            existing = request("GET", PARENT + "/endpoints").get("endpoints", [])
            matches = [e for e in existing if e.get("displayName") == DISPLAY]
            if matches:
                raise RuntimeError("An endpoint with this recovery name already exists; inspect it before reuse")
            operation = request("POST", PARENT + "/endpoints", json={
                "displayName": DISPLAY, "dedicatedEndpointEnabled": False,
                "labels": {"application": "paper2baseline", "milestone": "5", "purpose": "summarizer-recovery"},
            })
            state["create_operation"] = operation["name"]
            save()
        print("Waiting for the shared endpoint", flush=True)
        state["endpoint"] = wait(state["create_operation"])["name"]
        save()

    endpoint = request("GET", state["endpoint"])
    if endpoint.get("dedicatedEndpointEnabled") or endpoint.get("network"):
        raise RuntimeError("Recovery requires a shared public managed-Gemini endpoint")
    deployed = endpoint.get("deployedModels", [])
    if deployed:
        if len(deployed) != 1 or deployed[0].get("model", "").split("@")[0] != MODEL.split("@")[0]:
            raise RuntimeError("The recovery endpoint contains another model; left unchanged")
    else:
        if "deploy_operation" not in state:
            # Large managed Gemini deployments require no prediction_resources.
            # Omitting them prevents provisioning a dedicated machine/GPU.
            body = {"deployedModel": {"model": MODEL, "displayName": DISPLAY, "checkpointId": "2"},
                    "trafficSplit": {"0": 100}}
            state["deploy_request"] = body
            operation = request("POST", state["endpoint"] + ":deployModel", json=body)
            state["deploy_operation"] = operation["name"]
            save()
        print("Waiting for the original Gemini adapter to serve", flush=True)
        state["deploy_result"] = wait(state["deploy_operation"])
    state["completed_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
    state["status"] = "deployed; prediction verification still required"
    save()
    print("Restored endpoint: " + state["endpoint"], flush=True)


if __name__ == "__main__":
    main()
