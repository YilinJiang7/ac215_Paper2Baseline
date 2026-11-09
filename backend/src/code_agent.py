from __future__ import annotations

import io
import json
import logging
import os
import re
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .github_tool import search_repositories
from .llm import LLMClient
from .skills import discovery_view, get_manifest, load_resources

logger = logging.getLogger(__name__)
GENERATED_DIR = Path(os.getenv("DATA_ROOT", "/data")) / "generated"
GENERATED_DIR.mkdir(parents=True, exist_ok=True)


def _github_candidates_from_paper(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for url in manifest.get("github_urls", []):
        out.append(
            {
                "name": url.rstrip("/").split("/")[-1],
                "full_name": "/".join(url.rstrip("/").split("/")[-2:]),
                "html_url": url,
                "description": "GitHub URL extracted directly from the paper.",
                "stars": None,
                "language": None,
                "updated_at": None,
                "source": "paper",
            }
        )
    return out


class CodeAgent:
    def __init__(self, llm: LLMClient) -> None:
        self.llm = llm

    def _build_queries(self, manifest: dict[str, Any]) -> list[str]:
        title = manifest.get("title", "").strip()
        method_names = manifest.get("method_names", [])[:2]
        queries = []
        if title:
            queries.append(f'"{title}"')
        for name in method_names:
            if name:
                queries.append(f'"{name}"')
        if not queries:
            keywords = " ".join(manifest.get("keywords", [])[:5])
            if keywords:
                queries.append(keywords)
        return queries[:3]

    def discover_repositories(self, manifests: list[dict[str, Any]]) -> list[dict[str, Any]]:
        candidates: list[dict[str, Any]] = []
        seen = set()

        for manifest in manifests:
            for item in _github_candidates_from_paper(manifest):
                url = item["html_url"]
                if url not in seen:
                    seen.add(url)
                    candidates.append(item)

            for query in self._build_queries(manifest):
                try:
                    for item in search_repositories(query, per_page=5):
                        url = item["html_url"]
                        if url not in seen:
                            seen.add(url)
                            item["source"] = "github_search"
                            candidates.append(item)
                except Exception as exc:
                    logger.warning("GitHub search failed for %r: %s", query, exc)

        return candidates[:20]

    def rank_repositories(
        self,
        purpose: str,
        manifests: list[dict[str, Any]],
        candidates: list[dict[str, Any]],
    ) -> dict[str, Any]:
        if not candidates:
            return {"suitable": False, "repositories": [], "reason": "No candidates found."}

        system = """
You rank candidate GitHub repositories for reproducing a user's experiment
from one or more research papers.

Return JSON:
{
  "suitable": true | false,
  "repositories": [
    {
      "html_url": "...",
      "confidence": 0.0,
      "reason": "..."
    }
  ],
  "reason": "overall explanation"
}

Be conservative. A repo is suitable only when the metadata provides meaningful
evidence that it implements the relevant paper/method. Do not infer contents that
are not shown. confidence must be between 0 and 1.
"""
        user = json.dumps(
            {
                "experiment_purpose": purpose,
                "paper_skills": [discovery_view(m) for m in manifests],
                "candidate_repositories": candidates,
            },
            ensure_ascii=False,
        )
        result = self.llm.json(system, user)

        ranked = []
        candidate_urls = {c["html_url"] for c in candidates}
        for item in result.get("repositories", []):
            url = item.get("html_url")
            if url in candidate_urls:
                try:
                    confidence = float(item.get("confidence", 0))
                except Exception:
                    confidence = 0.0
                ranked.append(
                    {
                        "html_url": url,
                        "confidence": max(0.0, min(1.0, confidence)),
                        "reason": item.get("reason", ""),
                    }
                )

        # Require at least one reasonably strong result.
        suitable = bool(result.get("suitable")) and any(
            r["confidence"] >= 0.65 for r in ranked
        )
        return {
            "suitable": suitable,
            "repositories": sorted(
                ranked, key=lambda x: x["confidence"], reverse=True
            ),
            "reason": result.get("reason", ""),
        }

    def select_generation_resources(
        self,
        purpose: str,
        manifests: list[dict[str, Any]],
    ) -> dict[str, list[str]]:
        system = """
You are selecting paper resources needed to write an initial research codebase.

For each paper, choose the MINIMUM useful resources from its available_resources.
Usually method, architecture, data, training, experiments, and implementation
are more useful than introduction or results, but choose based on the task.

Return JSON:
{
  "papers": {
    "<paper_id>": ["method", "training"]
  }
}

Only return resource names that are actually available for that paper.
"""
        user = json.dumps(
            {
                "experiment_purpose": purpose,
                "papers": [discovery_view(m) for m in manifests],
            },
            ensure_ascii=False,
        )
        result = self.llm.json(system, user)
        requested = result.get("papers", {}) or {}

        selected: dict[str, list[str]] = {}
        for manifest in manifests:
            paper_id = manifest["paper_id"]
            allowed = set(manifest.get("available_resources", []))
            names = [
                x for x in requested.get(paper_id, [])
                if x in allowed
            ]
            if not names:
                names = [
                    x for x in [
                        "method",
                        "architecture",
                        "data",
                        "training",
                        "experiments",
                        "implementation",
                    ]
                    if x in allowed
                ][:5]
            selected[paper_id] = names
            logger.info(
                "Code-generation retrieval trace paper=%s selected_resources=%s",
                paper_id,
                names,
            )
        return selected

    def generate_codebase(
        self,
        purpose: str,
        manifests: list[dict[str, Any]],
    ) -> dict[str, Any]:
        selected = self.select_generation_resources(purpose, manifests)
        evidence = {}
        for manifest in manifests:
            pid = manifest["paper_id"]
            evidence[pid] = {
                "skill": discovery_view(manifest),
                "resources": load_resources(pid, selected[pid]),
            }

        system = """
You generate a SMALL, INITIAL research codebase skeleton from supplied paper
summaries/resources and a user experiment purpose.

This milestone does NOT execute or verify the code.

Return JSON exactly in this shape:
{
  "project_name": "short-safe-name",
  "summary": "what this initial codebase implements",
  "assumptions": ["important missing details or approximations"],
  "files": [
    {
      "path": "relative/path.ext",
      "content": "complete file content"
    }
  ]
}

Requirements:
- Generate a coherent but intentionally minimal prototype.
- Include README.md and pyproject.toml.
- Prefer Python.
- Include config or CLI parameters for important hyperparameters.
- Do not fabricate paper details. If details are missing, expose them as TODOs or
  assumptions in README/config instead of pretending they are known.
- Do not include secrets/API keys.
- Use only safe relative file paths.
"""
        user = json.dumps(
            {
                "experiment_purpose": purpose,
                "paper_evidence": evidence,
            },
            ensure_ascii=False,
        )
        result = self.llm.json(system, user, temperature=0.2)

        run_id = uuid.uuid4().hex[:12]
        out_dir = GENERATED_DIR / run_id
        out_dir.mkdir(parents=True, exist_ok=True)

        written = []
        for item in result.get("files", []):
            rel = str(item.get("path", "")).strip().replace("\\", "/")
            content = str(item.get("content", ""))
            if not rel or rel.startswith("/") or ".." in Path(rel).parts:
                continue
            path = out_dir / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
            written.append(rel)

        metadata = {
            "run_id": run_id,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "openai_model": os.getenv("OPENAI_MODEL", "gpt-4.1-mini"),
            "experiment_purpose": purpose,
            "paper_ids": [m["paper_id"] for m in manifests],
            "selected_resources": selected,
            "summary": result.get("summary", ""),
            "assumptions": result.get("assumptions", []),
            "files": written,
        }
        (out_dir / "_generation_metadata.json").write_text(
            json.dumps(metadata, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        return metadata

    def run(
        self,
        purpose: str,
        paper_ids: list[str],
    ) -> dict[str, Any]:
        manifests = [get_manifest(pid) for pid in paper_ids]
        candidates = self.discover_repositories(manifests)
        ranked = self.rank_repositories(purpose, manifests, candidates)

        # [TEST] Temporarily disable the existing-repository branch for testing.
        # if ranked["suitable"]:
        #     return {
        #         "mode": "existing_repository",
        #         "repository_search": ranked,
        #         "generated": None,
        #     }

        generated = self.generate_codebase(purpose, manifests)
        return {
            "mode": "generated_codebase",
            "repository_search": ranked,
            "generated": generated,
        }


def zip_generated_run(run_id: str) -> bytes:
    run_dir = GENERATED_DIR / run_id
    if not run_dir.exists() or not run_dir.is_dir():
        raise FileNotFoundError(run_id)

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in run_dir.rglob("*"):
            if path.is_file():
                zf.write(path, arcname=path.relative_to(run_dir))
    return buffer.getvalue()
