"""Dataset Agent HTTP API (Agent 4, dataset step).

Prepares a small dataset in the format a generated codebase expects and
describes it in a dataset card.
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from .card import DataRequirement
from .config import get_settings
from .llm import LLMClient
from .prepare import latest_card, prepare, valid_id
from .requirement import RequirementError

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [dataset-agent] %(message)s",
)
# The SDKs log every HTTP request at INFO; keep only warnings from them.
for noisy in ("google_genai", "httpx", "huggingface_hub", "datasets"):
    logging.getLogger(noisy).setLevel(logging.WARNING)
logger = logging.getLogger("dataset-agent")

app = FastAPI(title="Paper2Baseline Dataset Agent", version="0.1.0")


class DatasetRequest(BaseModel):
    run_id: str
    requirement: DataRequirement | None = None
    force: bool = False  # prepare a new dataset even if the run already has one
    synthetic_only: bool = False  # skip the Hub and generate


def _check_run_id(run_id: str) -> None:
    if not valid_id(run_id):
        raise HTTPException(status_code=422, detail="run_id may only contain letters, digits, '_' and '-'")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/datasets")
def create_dataset(request: DatasetRequest) -> dict[str, Any]:
    _check_run_id(request.run_id)
    try:
        card = prepare(
            request.run_id, llm_factory=lambda: LLMClient(),
            requirement=request.requirement.model_dump() if request.requirement else None,
            force=request.force, synthetic_only=request.synthetic_only,
        )
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Generated run not found.")
    except RequirementError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except Exception as exc:
        logger.exception("dataset failed run_id=%s", request.run_id)
        raise HTTPException(status_code=502, detail=f"Dataset preparation failed: {type(exc).__name__}: {exc}")
    return card.model_dump(mode="json")


@app.get("/datasets/{run_id}")
def get_dataset(run_id: str) -> dict[str, Any]:
    """The card of the run's newest dataset."""
    _check_run_id(run_id)
    card = latest_card(get_settings(), run_id)
    if card is None:
        raise HTTPException(status_code=404, detail="No dataset for this run.")
    return card
