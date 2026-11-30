"""Run one command as a contained child process.

The child gets its own session (so the whole process group can be killed), an
environment built from an allow-list (nothing is inherited by default),
resource limits, a timeout, and log files with a size cap.
"""
from __future__ import annotations

import os
import pwd
import resource
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable

from .config import Settings
from .result import PhaseResult

# Variables copied from the runner's own environment when present. Everything
# else (credentials, tokens, service settings) is left out.
PASSTHROUGH = ("LANG", "LC_ALL", "TZ", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY",
               "http_proxy", "https_proxy", "no_proxy", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE")
TAIL_BYTES = 4000


def child_env(home: Path, tmp: Path, venv: Path | None = None,
              extra: dict[str, str] | None = None) -> dict[str, str]:
    """Environment for a sandboxed process."""
    path = ["/usr/local/bin", "/usr/bin", "/bin"]
    env = {"HOME": str(home), "TMPDIR": str(tmp), "PYTHONUNBUFFERED": "1",
           "PYTHONDONTWRITEBYTECODE": "1", "MPLBACKEND": "Agg"}
    if venv is not None:
        path.insert(0, str(venv / "bin"))
        env["VIRTUAL_ENV"] = str(venv)
    env["PATH"] = os.pathsep.join(path)
    env.update({name: os.environ[name] for name in PASSTHROUGH if name in os.environ})
    env.update(extra or {})
    return env


def limits_for(settings: Settings) -> dict[str, int]:
    """Limits that will actually be applied on this platform."""
    limits = {"max_file_mb": settings.max_file_mb, "max_procs": settings.max_procs,
              # RLIMIT_AS is not enforced on macOS, so only claim it on Linux.
              "memory_mb": settings.memory_mb if sys.platform.startswith("linux") else 0}
    return {name: value for name, value in limits.items() if value > 0}


def limiter(limits: dict[str, int]) -> Callable[[], None]:
    """Build the function that sets resource limits in the child before exec."""
    wanted = [(resource.RLIMIT_CORE, 0)]
    if limits.get("memory_mb"):
        wanted.append((resource.RLIMIT_AS, limits["memory_mb"] * 1024 * 1024))
    if limits.get("max_file_mb"):
        wanted.append((resource.RLIMIT_FSIZE, limits["max_file_mb"] * 1024 * 1024))
    if limits.get("max_procs"):
        wanted.append((resource.RLIMIT_NPROC, limits["max_procs"]))

    def apply() -> None:
        for kind, value in wanted:
            try:
                hard = resource.getrlimit(kind)[1]
                if hard != resource.RLIM_INFINITY:
                    value = min(value, hard)
                resource.setrlimit(kind, (value, value))
            except (ValueError, OSError):
                pass  # a limit the platform refuses must not stop the run

    return apply


def identity(user: str | None) -> dict[str, object]:
    """Popen arguments that switch the child to `user`."""
    if not user:
        return {}
    entry = pwd.getpwnam(user)
    return {"user": entry.pw_uid, "group": entry.pw_gid, "extra_groups": []}


def give_to(user: str | None, *roots: Path) -> None:
    """Hand folders (and everything in them) to the sandbox user."""
    if not user:
        return
    entry = pwd.getpwnam(user)
    for root in roots:
        if root.stat().st_uid == entry.pw_uid:
            continue  # already theirs, and so is everything they created inside
        os.chown(root, entry.pw_uid, entry.pw_gid)
        for folder, dirs, files in os.walk(root):
            for name in dirs + files:
                os.chown(os.path.join(folder, name), entry.pw_uid, entry.pw_gid, follow_symlinks=False)


def _pump(fd: int, path: Path, cap: int, append: bool, state: dict[str, bool]) -> None:
    """Copy a pipe to a file up to `cap` bytes, then keep draining and drop the rest."""
    written = path.stat().st_size if append and path.exists() else 0
    with path.open("ab" if append else "wb") as out:
        while True:
            try:
                chunk = os.read(fd, 65536)
            except OSError:
                break
            if not chunk:
                break
            if state["truncated"]:
                continue
            room = cap - written
            if len(chunk) > room:
                out.write(chunk[:max(room, 0)])
                out.write(f"\n[runner] output truncated at {cap} bytes\n".encode())
                state["truncated"] = True
            else:
                out.write(chunk)
                written += len(chunk)
            out.flush()


def _kill_group(proc: subprocess.Popen, grace: int) -> None:
    """SIGTERM the child's process group, wait `grace` seconds, then SIGKILL."""
    for sig, wait in ((signal.SIGTERM, grace), (signal.SIGKILL, 5)):
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            proc.wait(timeout=wait)
        except subprocess.TimeoutExpired:
            continue
        if sig == signal.SIGTERM:
            # The leader is gone; make sure nothing it started is left behind.
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        return


def tail(path: Path, max_bytes: int = TAIL_BYTES) -> str:
    if not path.is_file():
        return ""
    with path.open("rb") as handle:
        handle.seek(max(0, path.stat().st_size - max_bytes))
        return handle.read().decode("utf-8", errors="replace")


def run_phase(name: str, command: list[str], *, cwd: Path, env: dict[str, str], timeout: int,
              log_dir: Path, logs: dict[str, str], max_log_bytes: int, kill_grace: int = 5,
              preexec: Callable[[], None] | None = None, append: bool = False,
              user: str | None = None) -> PhaseResult:
    """Run `command` and wait for it, killing its process group at `timeout`.

    `logs` maps stream names to file names in `log_dir`: either
    {"stdout": ..., "stderr": ...} or {"install": ...} to merge both streams.
    With `user`, the child runs as that OS user with no extra groups (the
    runner must be root for this).
    """
    merged = "stdout" not in logs
    result = PhaseResult(name=name, command=command, timeout_s=timeout, logs=dict(logs))
    states = {stream: {"truncated": False} for stream in logs}
    started = time.monotonic()
    try:
        proc = subprocess.Popen(
            command, cwd=cwd, env=env, stdin=subprocess.DEVNULL, bufsize=0,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT if merged else subprocess.PIPE,
            start_new_session=True, preexec_fn=preexec, **identity(user),
        )
    except OSError as exc:
        stream = next(iter(logs)) if merged else "stderr"
        with (log_dir / logs[stream]).open("ab" if append else "wb") as out:
            out.write(f"[runner] could not start {command[0]!r}: {exc}\n".encode())
        result.exit_code = 127
        result.tails = {s: tail(log_dir / f) for s, f in logs.items()}
        return result

    pipes = {next(iter(logs)): proc.stdout} if merged else {"stdout": proc.stdout, "stderr": proc.stderr}
    threads = [
        threading.Thread(target=_pump, daemon=True,
                         args=(pipe.fileno(), log_dir / logs[stream], max_log_bytes, append, states[stream]))
        for stream, pipe in pipes.items()
    ]
    for thread in threads:
        thread.start()
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        result.timed_out = True
        _kill_group(proc, kill_grace)
    finally:
        # Children the program left running would keep the pipes open.
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    for thread in threads:
        thread.join(timeout=5)
    for pipe in pipes.values():
        pipe.close()

    result.exit_code = proc.returncode
    result.duration_s = round(time.monotonic() - started, 3)
    result.tails = {stream: tail(log_dir / name_) for stream, name_ in logs.items()}
    result.truncated = {stream: state["truncated"] for stream, state in states.items()}
    return result
