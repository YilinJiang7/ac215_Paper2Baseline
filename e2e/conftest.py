"""Start the backend stub and the real React frontend, then give tests a browser page.

Both servers run as child processes for the whole test session:
  backend stub  uvicorn stub_backend:app   (this folder's environment)
  frontend      the production build of frontend/, served by `vite preview`,
                which forwards /api/* to the stub the way nginx forwards it
                to the backend in the Docker image

The frontend needs its Node dependencies once: `cd frontend && npm ci`.
The build itself runs here at the start of every session, so the tests always
see the current source.

Environment variables:
  E2E_STUB_PORT, E2E_FRONTEND_PORT   ports (defaults 8765 and 8599)
  E2E_HEADED=1                       show the browser window when debugging
  E2E_ARTIFACTS                      folder for screenshots (default e2e/artifacts)
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest
from playwright.sync_api import expect, sync_playwright

E2E_DIR = Path(__file__).resolve().parent
FRONTEND_DIR = E2E_DIR.parent / "frontend"
STUB_PORT = int(os.getenv("E2E_STUB_PORT", "8765"))
FRONTEND_PORT = int(os.getenv("E2E_FRONTEND_PORT", "8599"))
STUB_URL = f"http://127.0.0.1:{STUB_PORT}"
FRONTEND_URL = f"http://127.0.0.1:{FRONTEND_PORT}"
ARTIFACTS = Path(os.getenv("E2E_ARTIFACTS", E2E_DIR / "artifacts"))
HEADLINE = "Upload a paper. Get code that runs."
expect.set_options(timeout=20_000)


def wait_until_healthy(url: str, process: subprocess.Popen, log: Path, timeout_s: float = 90) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"Process for {url} exited early:\n{log.read_text()}")
        try:
            with urllib.request.urlopen(url, timeout=2):
                return
        except OSError:
            time.sleep(0.5)
    raise RuntimeError(f"No healthy answer from {url} within {timeout_s}s:\n{log.read_text()}")


def start(command: list[str], cwd: Path, env: dict[str, str], log: Path) -> subprocess.Popen:
    handle = log.open("w")
    return subprocess.Popen(command, cwd=cwd, env=env, stdout=handle, stderr=subprocess.STDOUT)


def build_frontend(env: dict[str, str], log: Path) -> None:
    if not (FRONTEND_DIR / "node_modules").is_dir():
        raise RuntimeError("Frontend dependencies are missing. Run `npm ci` in frontend/ first.")
    with log.open("w") as handle:
        done = subprocess.run(["npm", "run", "build"], cwd=FRONTEND_DIR, env=env, stdout=handle, stderr=subprocess.STDOUT)
    if done.returncode != 0:
        raise RuntimeError(f"`npm run build` failed in frontend/:\n{log.read_text()}")


@pytest.fixture(scope="session")
def servers():
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "PYTHONUNBUFFERED": "1"}
    stub_log, frontend_log = ARTIFACTS / "stub_backend.log", ARTIFACTS / "frontend.log"
    build_frontend(env, ARTIFACTS / "frontend_build.log")
    stub = start(
        [sys.executable, "-m", "uvicorn", "stub_backend:app",
         "--host", "127.0.0.1", "--port", str(STUB_PORT)],
        E2E_DIR, env, stub_log,
    )
    frontend = start(
        ["npm", "run", "preview", "--", "--host", "127.0.0.1",
         "--port", str(FRONTEND_PORT), "--strictPort"],
        FRONTEND_DIR,
        {**env, "BACKEND_URL": STUB_URL},
        frontend_log,
    )
    try:
        wait_until_healthy(f"{STUB_URL}/health", stub, stub_log)
        wait_until_healthy(FRONTEND_URL, frontend, frontend_log)
        # The same path the browser uses: frontend server -> /api -> backend stub.
        wait_until_healthy(f"{FRONTEND_URL}/api/health", frontend, frontend_log)
        yield
    finally:
        for process in (frontend, stub):
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()


@pytest.fixture(scope="session")
def browser(servers):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=os.getenv("E2E_HEADED") != "1")
        yield browser
        browser.close()


@pytest.fixture
def page(browser, request):
    # A new context per test: no saved "Recent" baselines carry over from another test.
    context = browser.new_context(viewport={"width": 1400, "height": 1000}, accept_downloads=True)
    page = context.new_page()
    page.set_default_timeout(30_000)
    # Every test starts with an empty request log in the stub.
    urllib.request.urlopen(urllib.request.Request(f"{STUB_URL}/_stub/requests", method="DELETE"))
    page.goto(FRONTEND_URL)
    page.get_by_role("heading", name=HEADLINE).wait_for()
    yield page
    failed = getattr(request.node, "rep_call", None) is not None and request.node.rep_call.failed
    page.screenshot(path=ARTIFACTS / f"{request.node.name}{'-FAILED' if failed else ''}.png", full_page=True)
    context.close()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    # Keep each phase's report on the test item so the page fixture knows if the test failed.
    report = yield
    setattr(item, f"rep_{report.when}", report)
    return report
