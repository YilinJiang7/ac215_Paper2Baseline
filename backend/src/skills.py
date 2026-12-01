from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

DATA_ROOT = Path(os.getenv("DATA_ROOT", "/data"))
SKILLS_DIR = DATA_ROOT / "skills"


def list_manifests() -> list[dict[str, Any]]:
    if not SKILLS_DIR.exists():
        return []
    items = []
    for manifest_path in sorted(SKILLS_DIR.glob("*/manifest.json")):
        try:
            items.append(json.loads(manifest_path.read_text(encoding="utf-8")))
        except Exception:
            continue
    return items


def get_manifest(paper_id: str) -> dict[str, Any]:
    path = SKILLS_DIR / paper_id / "manifest.json"
    if not path.exists():
        raise FileNotFoundError(f"Unknown paper_id: {paper_id}")
    return json.loads(path.read_text(encoding="utf-8"))


def load_resources(paper_id: str, names: list[str]) -> dict[str, str]:
    manifest = get_manifest(paper_id)
    allowed = set(manifest.get("available_resources", []))
    result: dict[str, str] = {}
    for name in names:
        if name not in allowed:
            continue
        path = SKILLS_DIR / paper_id / "references" / f"{name}.md"
        if path.exists():
            result[name] = path.read_text(encoding="utf-8")
    return result


def discovery_view(manifest: dict[str, Any]) -> dict[str, Any]:
    """What an agent sees before it activates a Paper Skill."""
    return {
        "paper_id": manifest["paper_id"],
        "title": manifest.get("title", ""),
        "description": manifest.get("description", ""),
        "overall_summary": manifest.get("overall_summary", ""),
        "capabilities": manifest.get("capabilities", []),
        "available_resources": manifest.get("available_resources", []),
    }


def load_resource_units(paper_id: str, names: list[str]) -> dict[str, list[dict[str, Any]]]:
    """Structured entries of the named resources, with every fact's source quote.

    Reads references/<name>.json. The .md files that load_resources() returns are
    rendered from these and leave the quotes out, so a caller that has to point
    back to the paper's own words reads the JSON instead.
    """
    manifest = get_manifest(paper_id)
    allowed = set(manifest.get("available_resources", []))
    result: dict[str, list[dict[str, Any]]] = {}
    for name in names:
        if name not in allowed:
            continue
        path = SKILLS_DIR / paper_id / "references" / f"{name}.json"
        try:
            units = json.loads(path.read_text(encoding="utf-8")).get("units", [])
        except (OSError, ValueError, AttributeError):
            continue
        result[name] = [unit for unit in units if isinstance(unit, dict)]
    return result
