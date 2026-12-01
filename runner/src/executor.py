"""One execution from start to finish: copy, install, run, collect, record."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import subprocess
import time
import tomllib
from pathlib import Path
from typing import Any

from . import store
from .config import Settings, get_settings
from .result import FINISHED, ExecutionResult, OutputFile, PhaseResult, Status
from .sandbox import child_env, give_to, limiter, limits_for, run_phase, tail
from .spec import SpecError, code_revision, resolve_spec

logger = logging.getLogger("runner")

# Agent 3's own bookkeeping files at the run folder root; not part of the program.
RESERVED_PREFIXES = ("_generation_", "_writer_", "_review_")
RESERVED_NAMES = {"_review.json"}
DATA_SUBDIR = "data"
CARD_FILE = "dataset_card.json"
SKIP_OUTPUT_PARTS = {DATA_SUBDIR, "__pycache__"}
ERROR_SUMMARY_CHARS = 2000


def _is_reserved(relative: Path) -> bool:
    name = relative.parts[0]
    return len(relative.parts) == 1 and (name in RESERVED_NAMES or name.startswith(RESERVED_PREFIXES))


def copy_code(run_dir: Path, code_dir: Path) -> tuple[set[str], str]:
    """Copy the program's regular files into the workdir.

    Returns the copied relative paths and a SHA-256 over their names and
    contents, which identifies this version of the code.
    """
    digest = hashlib.sha256()
    copied: set[str] = set()
    for source in sorted(p for p in run_dir.rglob("*") if p.is_file() and not p.is_symlink()):
        relative = source.relative_to(run_dir)
        if _is_reserved(relative):
            continue
        target = code_dir / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        content = source.read_bytes()
        target.write_bytes(content)
        digest.update(relative.as_posix().encode() + b"\0" + content + b"\0")
        copied.add(relative.as_posix())
    return copied, digest.hexdigest()


def copy_data(data_dir: Path, code_dir: Path, exec_dir: Path) -> str:
    """Copy a prepared dataset into <workdir>/data and return its id.

    The dataset card is also copied next to the result, so one execution folder says
    which data was used even when the dataset belongs to an earlier run.
    """
    shutil.copytree(data_dir, code_dir / DATA_SUBDIR, dirs_exist_ok=True)
    try:
        text = (data_dir / CARD_FILE).read_text(encoding="utf-8")
        card = json.loads(text)
        (exec_dir / CARD_FILE).write_text(text, encoding="utf-8")
        return str(card.get("dataset_id") or data_dir.name)
    except (OSError, ValueError, AttributeError):
        return data_dir.name


def error_summary(stderr_tail: str) -> str:
    """The last Python traceback in stderr, or its last lines if there is none."""
    marker = stderr_tail.rfind("Traceback (most recent call last):")
    text = stderr_tail[marker:] if marker >= 0 else "\n".join(stderr_tail.strip().splitlines()[-15:])
    return text.strip()[-ERROR_SUMMARY_CHARS:]


def collect_outputs(code_dir: Path, outputs_dir: Path, before: set[str], metrics_path: str,
                    max_bytes: int) -> list[OutputFile]:
    """List files the program created and copy the small ones next to the result."""
    created = []
    for path in sorted(p for p in code_dir.rglob("*") if p.is_file() and not p.is_symlink()):
        relative = path.relative_to(code_dir)
        if relative.as_posix() in before or SKIP_OUTPUT_PARTS & set(relative.parts):
            continue
        if any(part.startswith(".") for part in relative.parts):
            continue
        created.append(relative)
    created.sort(key=lambda r: (r.as_posix() != metrics_path, r.as_posix()))  # metrics first

    files, used = [], 0
    for relative in created:
        size = (code_dir / relative).stat().st_size
        copy = used + size <= max_bytes
        if copy:
            target = outputs_dir / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(code_dir / relative, target)
            used += size
        files.append(OutputFile(path=relative.as_posix(), bytes=size, copied=copy))
    return files


def read_metrics(code_dir: Path, metrics_path: str) -> tuple[Any, str]:
    path = code_dir / metrics_path
    if not path.is_file():
        return None, f"{metrics_path} was not written"
    try:
        return json.loads(path.read_text(encoding="utf-8")), ""
    except (OSError, ValueError) as exc:
        return None, f"{metrics_path} is not valid JSON: {exc}"


INSTALL_PASSTHROUGH = ("PIP_EXTRA_INDEX_URL", "PIP_INDEX_URL", "UV_TORCH_BACKEND", "UV_EXTRA_INDEX_URL")


def _poetry_requirement(name: str, spec: object) -> str:
    """A pip requirement for one Poetry dependency; only the lower bound is kept."""
    version = spec.get("version", "") if isinstance(spec, dict) else spec if isinstance(spec, str) else ""
    version = version.strip()
    if version[:1] in {"^", "~"}:
        return f"{name}>={version[1:].lstrip('=')}"
    return f"{name}{version}" if version[:1] in {">", "<", "=", "!"} else name


def requirements_file(code_dir: Path, dependency_file: str, workdir: Path) -> Path | None:
    """A pip requirements file for the program, or None if it has no dependencies.

    For pyproject.toml only the dependency list is used, so the project itself
    never has to be buildable: `[project].dependencies` first; if that is
    missing, a requirements.txt next to it; if that is missing too, the names
    under `[tool.poetry.dependencies]`.
    """
    source = code_dir / dependency_file
    if source.name != "pyproject.toml":
        return source if source.read_text(encoding="utf-8", errors="replace").strip() else None
    document = tomllib.loads(source.read_text(encoding="utf-8"))
    dependencies = document.get("project", {}).get("dependencies", [])
    if not isinstance(dependencies, list) or not all(isinstance(d, str) for d in dependencies):
        raise ValueError("[project].dependencies must be a list of strings")
    if not dependencies:
        fallback = source.with_name("requirements.txt")
        if fallback.is_file() and fallback.read_text(encoding="utf-8", errors="replace").strip():
            return fallback
        poetry = document.get("tool", {}).get("poetry", {}).get("dependencies", {})
        if isinstance(poetry, dict):
            dependencies = [_poetry_requirement(name, spec) for name, spec in poetry.items()
                            if name.lower() != "python"]
    if not dependencies:
        return None
    target = workdir / "requirements.txt"
    target.write_text("\n".join(dependencies) + "\n", encoding="utf-8")
    return target


def install_command(settings: Settings, uv: str, venv: Path, requirements: Path) -> list[str]:
    """pip from the base interpreter when it has one, else uv.

    pip counts packages of the base interpreter as installed (the venv sees
    them), so preinstalled packages are not downloaded again. uv does not.
    """
    python = str(venv / "bin" / "python")
    has_pip = subprocess.run([settings.base_python, "-m", "pip", "--version"], capture_output=True).returncode == 0
    if has_pip:
        return [settings.base_python, "-m", "pip", "--python", python, "install", "--no-input",
                "--disable-pip-version-check", "-r", str(requirements)]
    return [uv, "pip", "install", "--python", python, "-r", str(requirements)]


def install(spec_dependency_file: str | None, *, code_dir: Path, venv: Path, home: Path, tmp: Path,
            exec_dir: Path, settings: Settings, timeout: int) -> PhaseResult:
    """Create the venv, then install the program's dependencies into it."""
    workdir = code_dir.parent
    caches = {"UV_CACHE_DIR": settings.work_dir / "uv-cache", "PIP_CACHE_DIR": settings.work_dir / "pip-cache"}
    for cache in caches.values():
        cache.mkdir(parents=True, exist_ok=True)
        give_to(settings.sandbox_user, cache)
    extra = {name: str(path) for name, path in caches.items()}
    extra.update({name: os.environ[name] for name in INSTALL_PASSTHROUGH if name in os.environ})
    env = child_env(home, tmp, extra=extra)
    log_name = store.LOG_STREAMS["install"]
    common = dict(cwd=code_dir, env=env, log_dir=exec_dir, logs={"install": log_name},
                  max_log_bytes=settings.max_log_bytes, kill_grace=settings.kill_grace,
                  user=settings.sandbox_user or None)
    deadline = time.monotonic() + timeout
    # The child PATH is fixed, so find uv with the runner's own PATH first.
    uv = shutil.which(settings.uv_bin) or settings.uv_bin
    phase = run_phase("install", [uv, "venv", "--system-site-packages",
                                  "--python", settings.base_python, str(venv)],
                      timeout=timeout, **common)
    if phase.exit_code != 0 or phase.timed_out or not spec_dependency_file:
        return phase
    try:
        requirements = requirements_file(code_dir, spec_dependency_file, workdir)
    except (OSError, ValueError) as exc:
        with (exec_dir / log_name).open("a", encoding="utf-8") as log:
            log.write(f"[runner] cannot read dependencies from {spec_dependency_file}: {exc}\n")
        phase.exit_code, phase.tails = 2, {"install": tail(exec_dir / log_name)}
        return phase
    if requirements is None:
        return phase
    if requirements.parent == workdir:
        give_to(settings.sandbox_user, requirements)
    with (exec_dir / log_name).open("a", encoding="utf-8") as log:
        log.write(f"[runner] installing: {' '.join(requirements.read_text(encoding='utf-8').split())}\n")
    remaining = max(1, int(deadline - time.monotonic()))
    pip = run_phase("install", install_command(settings, uv, venv, requirements),
                    timeout=remaining, append=True, **common)
    pip.duration_s = round(pip.duration_s + phase.duration_s, 3)
    pip.timeout_s = timeout
    return pip


def execute(run_dir: Path, run_id: str, execution_id: str, *, settings: Settings | None = None,
            spec_override: dict[str, Any] | None = None, data_dir: Path | None = None,
            install_timeout: int | None = None, run_timeout: int | None = None) -> ExecutionResult:
    """Run the code in `run_dir` once and write status, logs and result files."""
    settings = settings or get_settings()
    exec_dir = store.execution_dir(settings.executions_dir, run_id, execution_id)
    exec_dir.mkdir(parents=True, exist_ok=True)
    created_at = (store.read_status(exec_dir) or {}).get("created_at") or store.now()
    result = ExecutionResult(run_id=run_id, execution_id=execution_id, status=Status.queued,
                             created_at=created_at, started_at=store.now())
    workdir = settings.work_dir / f"{run_id}-{execution_id}"

    def step(status: Status, message: str = "", final: bool = False) -> None:
        result.status, result.message = status, message
        if status in FINISHED and not final:
            return  # the finished status is published only after result.json exists
        store.write_status(exec_dir, run_id, execution_id, status, message, created_at)
        logger.info("execution run_id=%s execution_id=%s status=%s %s",
                    run_id, execution_id, status.value, message)

    try:
        _run(result, run_dir, exec_dir, workdir, settings, step, spec_override, data_dir,
             min(install_timeout or settings.install_timeout, settings.max_timeout),
             min(run_timeout or settings.run_timeout, settings.max_timeout))
    except Exception as exc:  # the runner failed, not the program
        logger.exception("execution crashed run_id=%s execution_id=%s", run_id, execution_id)
        result.status, result.message = Status.error, f"runner error: {exc}"
    finally:
        if not settings.keep_workdir:
            shutil.rmtree(workdir, ignore_errors=True)
    result.finished_at = store.now()
    store.write_result(exec_dir, result)
    step(result.status, result.message, final=True)
    return result


def _run(result: ExecutionResult, run_dir: Path, exec_dir: Path, workdir: Path, settings: Settings,
         step, spec_override, data_dir: Path | None, install_timeout: int, run_timeout: int) -> None:
    if not run_dir.is_dir():
        return step(Status.invalid_spec, f"run folder not found: {run_dir.name}")
    result.code_revision = code_revision(run_dir)
    try:
        spec = resolve_spec(run_dir, spec_override)
    except SpecError as exc:
        return step(Status.invalid_spec, str(exc))
    result.spec = spec

    code_dir, venv, home, tmp = (workdir / name for name in ("code", "venv", "home", "tmp"))
    shutil.rmtree(workdir, ignore_errors=True)
    for folder in (code_dir, home, tmp):
        folder.mkdir(parents=True)
    before, result.code_sha256 = copy_code(run_dir, code_dir)
    (code_dir / DATA_SUBDIR).mkdir(exist_ok=True)
    if data_dir is not None:
        if not data_dir.is_dir():
            return step(Status.invalid_spec, f"data_dir not found: {data_dir}")
        result.dataset_id, result.data_dir = copy_data(data_dir, code_dir, exec_dir), str(data_dir)

    give_to(settings.sandbox_user, workdir)

    step(Status.installing)
    phase = install(spec.dependency_file, code_dir=code_dir, venv=venv, home=home, tmp=tmp,
                    exec_dir=exec_dir, settings=settings, timeout=install_timeout)
    result.phases.append(phase)
    if phase.timed_out or phase.exit_code != 0:
        result.error_summary = error_summary(phase.tails.get("install", ""))
        reason = f"timed out after {install_timeout}s" if phase.timed_out else f"exit code {phase.exit_code}"
        return step(Status.install_failed, f"dependency install failed: {reason}")

    step(Status.running)
    result.limits = limits_for(settings)
    env = child_env(home, tmp, venv, extra={"P2B_DATA_DIR": str(code_dir / DATA_SUBDIR)})
    phase = run_phase("run", spec.command, cwd=code_dir, env=env, timeout=run_timeout, log_dir=exec_dir,
                      logs={"stdout": store.LOG_STREAMS["stdout"], "stderr": store.LOG_STREAMS["stderr"]},
                      max_log_bytes=settings.max_log_bytes, kill_grace=settings.kill_grace,
                      preexec=limiter(result.limits), user=settings.sandbox_user or None)
    # Scratch paths in tracebacks are noise for whoever reads the feedback.
    for prefix in sorted({f"{code_dir.resolve()}/", f"{code_dir}/"}, key=len, reverse=True):
        phase.tails = {stream: text.replace(prefix, "") for stream, text in phase.tails.items()}
    result.phases.append(phase)

    result.metrics_raw, result.metrics_error = read_metrics(code_dir, spec.metrics_path)
    result.output_files = collect_outputs(code_dir, exec_dir / "outputs", before, spec.metrics_path,
                                          settings.max_output_mb * 1024 * 1024)
    if phase.timed_out:
        return step(Status.timeout, f"program killed after {run_timeout}s")
    if phase.exit_code != 0:
        result.error_summary = error_summary(phase.tails.get("stderr", ""))
        return step(Status.failed, f"program exited with code {phase.exit_code}")
    step(Status.succeeded)

