"""Static contract for generated Python projects."""
from __future__ import annotations

import tomllib
from typing import Any

from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.utils import InvalidName, canonicalize_name
from packaging.version import InvalidVersion, Version

ENTRYPOINT = "main.py"
DEPENDENCY_FILE = "pyproject.toml"
INSTALL_COMMAND = ["uv", "sync", "--no-dev", "--no-install-project"]
RUNNER_ENTRY = ["python", ENTRYPOINT]
RUN_COMMAND = ["uv", "run", "--no-sync", *RUNNER_ENTRY]


def validate_entry_command(value: Any) -> list[str] | None:
    """Accept argv for the Runner's Python environment."""
    if (
        isinstance(value, list)
        and value[:len(RUNNER_ENTRY)] == RUNNER_ENTRY
        and all(isinstance(arg, str) and arg.strip() and "\x00" not in arg for arg in value)
    ):
        return value
    return None


def validate_artifact(files: dict[str, str]) -> tuple[dict[str, Any], list[str]]:
    """Describe commands relative to the ZIP root and report static contract errors."""
    errors = []
    if ENTRYPOINT not in files:
        errors.append(f"Missing root entry point: {ENTRYPOINT}")

    for command in (INSTALL_COMMAND, RUN_COMMAND):
        command_text = " ".join(command)
        if command_text not in files["README.md"]:
            errors.append(f"README.md must document: {command_text}")

    artifact = {
        "entrypoint": ENTRYPOINT,
        "dependency_file": DEPENDENCY_FILE,
        "install_command": INSTALL_COMMAND.copy(),
        "run_command": RUN_COMMAND.copy(),
    }
    try:
        project = tomllib.loads(files[DEPENDENCY_FILE]).get("project")
    except tomllib.TOMLDecodeError as exc:
        errors.append(f"pyproject.toml is invalid: {exc}")
        return artifact, errors
    if not isinstance(project, dict):
        errors.append("pyproject.toml must have a [project] table")
        return artifact, errors

    try:
        canonicalize_name(project["name"], validate=True)
        Version(project["version"])
    except (KeyError, TypeError, InvalidName, InvalidVersion):
        errors.append("[project] must declare a valid name and version")

    requires_python = project.get("requires-python")
    try:
        if not isinstance(requires_python, str) or not SpecifierSet(requires_python.strip()):
            raise InvalidSpecifier
    except InvalidSpecifier:
        errors.append("[project].requires-python must declare a Python version range")
    else:
        artifact["requires_python"] = requires_python

    dependencies = project.get("dependencies")
    if not isinstance(dependencies, list) or any(not isinstance(dep, str) for dep in dependencies):
        errors.append("[project].dependencies must be an array of requirement strings")
    else:
        for dependency in dependencies:
            try:
                Requirement(dependency)
            except InvalidRequirement:
                errors.append(f"Invalid dependency requirement: {dependency!r}")
        artifact["dependencies"] = dependencies
    return artifact, errors
