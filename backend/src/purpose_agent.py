from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

from .llm import LLMClient
from .skills import discovery_view, get_manifest, load_resources

logger = logging.getLogger(__name__)

# Prompts are versioned files in git (src/prompts/<name>_vN.txt), like Agent 1's.
# Editing a prompt means adding a new version, so runs stay comparable.
PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"
SELECT_PROMPT = os.getenv("AGENT2_SELECT_PROMPT", "purpose_select_v1")
JUDGE_PROMPT = os.getenv("AGENT2_JUDGE_PROMPT", "purpose_judge_v2")
# How many resources the selection prompt asks for (MS2 value: 2-4).
MIN_RESOURCES = int(os.getenv("AGENT2_MIN_RESOURCES", "2"))
MAX_RESOURCES = int(os.getenv("AGENT2_MAX_RESOURCES", "4"))


def load_prompt(name: str) -> str:
    return (PROMPTS_DIR / f"{name}.txt").read_text(encoding="utf-8")


class PurposeMatchingAgent:
    def __init__(self, llm: LLMClient) -> None:
        self.llm = llm

    def select_resources(self, purpose: str, manifest: dict[str, Any]) -> list[str]:
        available = manifest.get("available_resources", [])
        system = (
            load_prompt(SELECT_PROMPT)
            .replace("{min_resources}", str(MIN_RESOURCES))
            .replace("{max_resources}", str(MAX_RESOURCES))
        )
        user = json.dumps(
            {
                "experiment_purpose": purpose,
                "paper_skill": discovery_view(manifest),
            },
            ensure_ascii=False,
        )
        out = self.llm.json(system, user)
        selected = [
            x for x in out.get("selected_resources", [])
            if x in available
        ]
        if not selected:
            # Deterministic safe fallback.
            selected = [
                x for x in ["problem", "method", "experiments"]
                if x in available
            ][:3]
        logger.info(
            "Retrieval trace paper=%s prompt=%s selected_resources=%s",
            manifest["paper_id"],
            SELECT_PROMPT,
            selected,
        )
        return selected

    def judge_one(self, purpose: str, paper_id: str) -> dict[str, Any]:
        manifest = get_manifest(paper_id)
        selected = self.select_resources(purpose, manifest)
        context = load_resources(paper_id, selected)

        system = load_prompt(JUDGE_PROMPT)
        user = json.dumps(
            {
                "experiment_purpose": purpose,
                "paper_skill": discovery_view(manifest),
                "loaded_resources": context,
            },
            ensure_ascii=False,
        )
        result = self.llm.json(system, user)
        decision = result.get("decision")
        if decision not in {"relevant", "partially_relevant", "not_relevant"}:
            decision = "partially_relevant"
        logger.info(
            "Purpose decision paper=%s prompt=%s decision=%s",
            paper_id,
            JUDGE_PROMPT,
            decision,
        )

        return {
            "paper_id": paper_id,
            "title": manifest.get("title", ""),
            "selected_resources": selected,
            "decision": decision,
            "reason": result.get("reason", ""),
            "useful_aspects": result.get("useful_aspects", []),
            "mismatches_or_gaps": result.get("mismatches_or_gaps", []),
        }

    def run(self, purpose: str, paper_ids: list[str]) -> list[dict[str, Any]]:
        return [self.judge_one(purpose, paper_id) for paper_id in paper_ids]
