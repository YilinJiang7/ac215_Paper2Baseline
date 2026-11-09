from __future__ import annotations

import ast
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
PROMPTS_DIR = Path(__file__).parent / "prompts" / "code"


def _prompt(name: str) -> str:
    return (PROMPTS_DIR / f"{name}.txt").read_text(encoding="utf-8").strip()


def _files(result: dict[str, Any]) -> dict[str, str]:
    """Validate a complete model file bundle before persisting any of it."""
    files = {}
    for item in result.get("files", []):
        rel = str(item.get("path", "")).strip().replace("\\", "/")
        path = Path(rel)
        if (not rel or path.is_absolute() or ".." in path.parts or ":" in rel or "\x00" in rel
                or path.name == "_review.json"
                or path.name.startswith(("_generation_", "_writer_", "_review_"))):
            raise ValueError(f"Unsafe or reserved generated file path: {rel!r}")
        rel = path.as_posix()
        content = item.get("content")
        if rel == "." or rel in files or not isinstance(content, str) or not content.strip():
            raise ValueError(f"Invalid or duplicate generated file: {rel!r}")
        files[rel] = content
    if not {"README.md", "pyproject.toml"}.issubset(files):
        raise ValueError("Generated codebase must contain README.md and pyproject.toml")
    for rel in files:
        if any(parent.as_posix() in files for parent in Path(rel).parents if parent.as_posix() != "."):
            raise ValueError(f"Generated file/directory conflict: {rel}")
    return files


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
        draft: dict[str, Any] | None = None,
    ) -> dict[str, list[str]]:
        system = """
You are selecting paper resources needed to implement a complete research codebase.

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
        if draft is not None:
            system = _prompt("code_review_select_v1")
        context = {
            "experiment_purpose": purpose,
            "papers": [discovery_view(m) for m in manifests],
        }
        if draft is not None:
            context["draft"] = draft
        user = json.dumps(context, ensure_ascii=False)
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
                "Code-agent retrieval stage=%s paper=%s selected_resources=%s",
                "reviewer" if draft is not None else "writer",
                paper_id,
                names,
            )
        return selected

    def _evidence(self, manifests: list[dict[str, Any]], selected: dict[str, list[str]]) -> dict:
        return {m["paper_id"]: {"skill": discovery_view(m),
                                "resources": load_resources(m["paper_id"], selected[m["paper_id"]])}
                for m in manifests}

    def generate_codebase(
        self,
        purpose: str,
        manifests: list[dict[str, Any]],
    ) -> dict[str, Any]:
        selected = self.select_generation_resources(purpose, manifests)
        evidence = self._evidence(manifests, selected)
        user = json.dumps(
            {
                "experiment_purpose": purpose,
                "paper_evidence": evidence,
            },
            ensure_ascii=False,
        )
        draft = self.llm.json(_prompt("code_writer_v1"), user, temperature=0.2)
        _files(draft)
        # Reviewer selects resources independently using the actual draft.
        review_selected = self.select_generation_resources(purpose, manifests, draft=draft)
        review_user = json.dumps({"experiment_purpose": purpose, "draft": draft,
                                  "paper_evidence": self._evidence(manifests, review_selected)}, ensure_ascii=False)
        result = self.llm.json(_prompt("code_reviewer_v1"), review_user, temperature=0.1)
        final_files = _files(result)
        review = result.get("review")
        if not isinstance(review, dict) or any(
            not isinstance(review.get(key), list) or any(not isinstance(v, str) for v in review[key])
            for key in ("changes", "unresolved")
        ):
            raise ValueError("Reviewer must return changes and unresolved lists")
        syntax_errors = []
        for rel, content in final_files.items():
            if rel.endswith(".py"):
                try:
                    ast.parse(content, filename=rel)
                except SyntaxError as exc:
                    syntax_errors.append({"path": rel, "line": exc.lineno, "message": exc.msg})

        run_id = uuid.uuid4().hex[:12]
        out_dir = GENERATED_DIR / run_id
        out_dir.mkdir(parents=True, exist_ok=True)

        written = []
        for rel, content in final_files.items():
            path = out_dir / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
            written.append(rel)
        (out_dir / "_writer_draft.json").write_text(json.dumps(draft, indent=2, ensure_ascii=False), encoding="utf-8")
        review_record = {**review, "selected_resources": review_selected,
                         "python_syntax_errors": syntax_errors, "code_executed": False,
                         "status": "needs_attention" if review["unresolved"] or syntax_errors else "reviewed"}
        (out_dir / "_review.json").write_text(json.dumps(review_record, indent=2, ensure_ascii=False), encoding="utf-8")

        metadata = {
            "run_id": run_id,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "provider": getattr(self.llm, "provider", "unknown"),
            "model": getattr(self.llm, "model", "unknown"),
            "experiment_purpose": purpose,
            "paper_ids": [m["paper_id"] for m in manifests],
            "selected_resources": selected,
            "review": review_record,
            "prompt_versions": {"writer": "code_writer_v1", "review_select": "code_review_select_v1",
                                "reviewer": "code_reviewer_v1"},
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
