"""Start the real Dataset Agent app with scripted model answers. Used by the integration tests only.

Run from dataset_agent/ in its own environment, for example
    uv run --frozen python ../backend/tests/serve_dataset_agent.py --port 8003

The Dataset Agent asks a model twice: which files the generated code reads, and
where to get the data. This script answers both without a model so that the
integration tests need no credentials: the requirement comes from the
P2B_FAKE_REQUIREMENT environment variable (JSON) and the data is always generated.
Everything else in the service is the real code.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.getcwd())  # dataset_agent/, so that `src` is the Dataset Agent package

import uvicorn  # noqa: E402

from src import main as dataset_agent  # noqa: E402


class ScriptedLLM:
    provider, model = "scripted", "scripted"

    def json(self, system_prompt: str, user_prompt: str, temperature: float = 0.1) -> dict:
        request = json.loads(user_prompt)
        if "data_requirement" in request:  # the source plan
            return {"mode": "synthetic", "reason": "integration test: generated data"}
        return json.loads(os.environ["P2B_FAKE_REQUIREMENT"])  # the files the code reads


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    dataset_agent.LLMClient = ScriptedLLM
    uvicorn.run(dataset_agent.app, host="127.0.0.1", port=args.port, log_level="warning")
