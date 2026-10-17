from __future__ import annotations

import json
import logging
from typing import Any

from .llm import LLMClient
from .skills import discovery_view, get_manifest, load_resources

logger = logging.getLogger(__name__)


class PurposeMatchingAgent:
    def __init__(self, llm: LLMClient) -> None:
        self.llm = llm

    def select_resources(self, purpose: str, manifest: dict[str, Any]) -> list[str]:
        available = manifest.get("available_resources", [])
        system = """
You are the resource-selection stage of a research-paper matching agent.

You first see only a Paper Skill's lightweight discovery information.
Choose the MINIMUM set of detailed resources needed to judge whether the paper
supports the user's experiment purpose.

Return JSON:
{
  "selected_resources": ["method", "experiments", ...],
  "reason": "short explanation"
}

Rules:
- Only select from the provided available_resources.
- Prefer 2-4 resources.
- Do not select everything unless genuinely necessary.
"""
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
            "Retrieval trace paper=%s selected_resources=%s",
            manifest["paper_id"],
            selected,
        )
        return selected

    def judge_one(self, purpose: str, paper_id: str) -> dict[str, Any]:
        manifest = get_manifest(paper_id)
        selected = self.select_resources(purpose, manifest)
        context = load_resources(paper_id, selected)

        system = """
You judge whether a research paper is useful for a user's proposed experiment.

Return JSON:
{
  "decision": "relevant" | "partially_relevant" | "not_relevant",
  "reason": "clear user-facing explanation",
  "useful_aspects": ["..."],
  "mismatches_or_gaps": ["..."]
}

Ground the decision only in the supplied Paper Skill and loaded resources.
Do not invent paper content.
"""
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
