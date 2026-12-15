from __future__ import annotations

import io
import json
import logging
import os
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from .code_artifact import validate_artifact, validate_entry_command
from .github_tool import search_repositories
from .llm import LLMClient
from .skills import discovery_view, get_manifest, load_resources

logger = logging.getLogger(__name__)
GENERATED_DIR = Path(os.getenv("DATA_ROOT", "/data")) / "generated"
GENERATED_DIR.mkdir(parents=True, exist_ok=True)
PROMPTS_DIR = Path(__file__).parent / "prompts" / "code"
MAX_WRITER_REVISIONS = 2
ARTIFACT_PROMPT = "code_artifact_v3"
DATA_HELPER = "_p2b_data.py"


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
                or DATA_HELPER in path.parts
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


def _writer_changes(result: dict[str, Any]) -> list[str]:
    changes = result.get("changes")
    if not isinstance(changes, list) or any(not isinstance(item, str) for item in changes):
        raise ValueError("Writer revision must return changes as a list of strings")
    return changes


def _check_bundle(result: dict[str, Any]):
    final_files = _files(result)
    artifact, artifact_errors = validate_artifact(final_files)
    entry_command = validate_entry_command(result.get("entry_command"))
    if entry_command is None:
        artifact_errors.append(
            'entry_command must be an argument array starting with ["python", "main.py"]'
        )
    else:
        artifact["run_command"].extend(entry_command[2:])
        if any(arg == "--demo" or arg.startswith("--demo=") for arg in entry_command[2:]):
            artifact_errors.append("entry_command must use the experiment path without --demo")
    if not isinstance(result.get("metrics_expected"), bool):
        artifact_errors.append("metrics_expected must be a boolean")
    if "metrics.json" in final_files:
        artifact_errors.append("metrics.json must be produced during evaluation, not bundled")
    syntax_errors = []
    for rel, content in final_files.items():
        if rel.endswith(".py"):
            try:
                compile(content, rel, "exec")
            except SyntaxError as exc:
                syntax_errors.append({"path": rel, "line": exc.lineno, "message": exc.msg})

    return final_files, artifact, entry_command, artifact_errors, syntax_errors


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
        self.progress = lambda *args: None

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
        self.progress("writer", "running", "Generating the initial codebase")
        selected = self.select_generation_resources(purpose, manifests)
        evidence = self._evidence(manifests, selected)
        user = json.dumps(
            {
                "experiment_purpose": purpose,
                "paper_evidence": evidence,
            },
            ensure_ascii=False,
        )
        artifact_prompt = _prompt(ARTIFACT_PROMPT)
        draft = self.llm.json(
            _prompt("code_writer_v1") + "\n\n" + artifact_prompt, user, temperature=0.2
        )
        self.progress("writer", "done", "Initial code drafted")
        result = draft
        changes = []
        rounds = []
        for revision in range(MAX_WRITER_REVISIONS + 1):
            self.progress("reviewer", "running", f"Reviewing code (round {revision + 1})")
            final_files, artifact, entry_command, artifact_errors, syntax_errors = _check_bundle(result)
            review_selected = self.select_generation_resources(purpose, manifests, draft=result)
            review_evidence = self._evidence(manifests, review_selected)
            review_context = {
                "experiment_purpose": purpose,
                "draft": result,
                "paper_evidence": review_evidence,
            }
            feedback = self.llm.json(
                _prompt("code_reviewer_v2") + "\n\n" + artifact_prompt,
                json.dumps(review_context, ensure_ascii=False),
                temperature=0.1,
            )
            for key in ("issues", "blockers"):
                findings = feedback.get(key)
                if not isinstance(findings, list) or any(
                    not isinstance(item, str) or not item.strip() for item in findings
                ):
                    raise ValueError("Reviewer must return issues and blockers as lists of strings")

            self.progress("reviewer", "done", f"Review round {revision + 1} completed")
            rounds.append({
                "revision": revision,
                "issues": feedback["issues"],
                "blockers": feedback["blockers"],
                "selected_resources": review_selected,
                "python_syntax_errors": syntax_errors,
                "artifact_errors": artifact_errors,
            })
            if revision == MAX_WRITER_REVISIONS or not (
                feedback["issues"] or syntax_errors or artifact_errors
            ):
                break

            revision_context = {
                "experiment_purpose": purpose,
                "draft": result,
                "paper_evidence": evidence,
                "review_evidence": review_evidence,
                "feedback": rounds[-1],
            }
            self.progress("writer", "running", f"Revising code from reviewer feedback (round {revision + 1})")
            result = self.llm.json(
                _prompt("code_writer_revision_v1") + "\n\n" + artifact_prompt,
                json.dumps(revision_context, ensure_ascii=False),
                temperature=0.2,
            )
            self.progress("writer", "done", "Reviewer feedback revision drafted")
            changes.extend(_writer_changes(result))

        unresolved = feedback["issues"] + feedback["blockers"]
        needs_attention = bool(unresolved or syntax_errors or artifact_errors)
        review_record = {
            "changes": changes,
            "unresolved": unresolved,
            "rounds": rounds,
            "writer_revisions": revision,
            "selected_resources": review_selected,
            "python_syntax_errors": syntax_errors,
            "artifact_errors": artifact_errors,
            "code_executed": False,
            "status": "needs_attention" if needs_attention else "reviewed",
        }
        return self._save_bundle(
            purpose, [m["paper_id"] for m in manifests], selected, result,
            final_files, artifact, entry_command, review_record,
            writer_draft=draft,
        )

    def revise_after_execution(
        self, original: dict[str, Any], dataset: dict[str, Any], execution: dict[str, Any],
        *, evaluation_report: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        source = GENERATED_DIR / original["run_id"]
        purpose = original["experiment_purpose"]
        paper_ids = original["paper_ids"]
        selected = original["selected_resources"]
        draft = {
            "summary": original["summary"],
            "assumptions": original["assumptions"],
            "entry_command": original.get("entry_command"),
            "metrics_expected": original.get("metrics_expected", False),
            "files": [
                {"path": path, "content": (source / path).read_text(encoding="utf-8")}
                for path in original["files"] if path != DATA_HELPER
            ],
        }
        result = self.llm.json(
            _prompt("code_writer_execution_revision_v1") + "\n\n" + _prompt(ARTIFACT_PROMPT),
            json.dumps({
                "experiment_purpose": purpose,
                "draft": draft,
                "paper_evidence": self._evidence([get_manifest(pid) for pid in paper_ids], selected),
                "dataset_card": dataset,
                "execution_result": execution,
                "evaluation_report": evaluation_report,
            }, ensure_ascii=False),
            temperature=0.2,
        )
        files, artifact, entry_command, artifact_errors, syntax_errors = _check_bundle(result)
        changes = _writer_changes(result)
        if original["metrics_expected"] and result.get("metrics_expected") is not True:
            artifact_errors.append("Writer repair must preserve the required metrics output")
        if artifact_errors or syntax_errors:
            raise ValueError(f"Writer repair failed static checks: {artifact_errors + syntax_errors}")
        return self._save_bundle(
            purpose, paper_ids, selected, result, files, artifact, entry_command,
            {
                "changes": changes,
                "unresolved": [],
                "rounds": [],
                "writer_revisions": 1,
                "selected_resources": {},
                "python_syntax_errors": [],
                "artifact_errors": [],
                "code_executed": False,
                "status": "static_checked",
            },
            lineage={
                "experiment_id": original["experiment_id"],
                "parent_run_id": original["run_id"],
                "code_revision": original["code_revision"] + 1,
                "feedback_execution_id": execution["execution_id"],
            },
        )

    def _save_bundle(
        self, purpose, paper_ids, selected, result, files, artifact, entry_command, review,
        *, writer_draft=None, lineage=None,
    ) -> dict[str, Any]:
        run_id = uuid.uuid4().hex[:12]
        out_dir = GENERATED_DIR / run_id
        prompt_versions = {"artifact": ARTIFACT_PROMPT}
        files = {**files, DATA_HELPER: Path(__file__).with_name(DATA_HELPER).read_text(encoding="utf-8")}
        if writer_draft is None:
            prompt_versions["writer_revision"] = "code_writer_execution_revision_v1"
        else:
            prompt_versions.update(
                writer="code_writer_v1", review_select="code_review_select_v1",
                reviewer="code_reviewer_v2", writer_revision="code_writer_revision_v1",
            )
        metadata = {
            "run_id": run_id,
            "experiment_id": run_id,
            "code_revision": 0,
            **(lineage or {}),
            "created_at": datetime.now(timezone.utc).isoformat(),
            "provider": getattr(self.llm, "provider", "unknown"),
            "model": getattr(self.llm, "model", "unknown"),
            "experiment_purpose": purpose,
            "paper_ids": paper_ids,
            "selected_resources": selected,
            "review": review,
            "prompt_versions": prompt_versions,
            "artifact": artifact,
            "summary": result.get("summary", ""),
            "assumptions": result.get("assumptions", []),
            "metrics_expected": result.get("metrics_expected", False),
            "files": list(files),
        }
        if entry_command is not None:
            metadata["entry_command"] = entry_command

        with TemporaryDirectory(prefix=f".{run_id}-", dir=GENERATED_DIR) as staging:
            staging_dir = Path(staging)
            bundle = staging_dir / run_id
            bundle.mkdir()
            for rel, content in files.items():
                path = bundle / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding="utf-8")
            audit = {"_review.json": review, "_generation_metadata.json": metadata}
            if writer_draft is not None:
                audit["_writer_draft.json"] = writer_draft
            for name, record in audit.items():
                (bundle / name).write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
            bundle.rename(out_dir)
        return metadata

    def run(
        self,
        purpose: str,
        paper_ids: list[str],
    ) -> dict[str, Any]:
        manifests = [get_manifest(pid) for pid in paper_ids]
        self.progress("search", "running", "Searching and assessing existing repositories")
        candidates = self.discover_repositories(manifests)
        ranked = self.rank_repositories(purpose, manifests, candidates)

        self.progress("search", "done", "Repository search completed")
        if ranked["suitable"]:
            return {
                "mode": "existing_repository",
                "repository_search": ranked,
                "generated": None,
            }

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
