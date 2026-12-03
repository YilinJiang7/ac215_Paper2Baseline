"""Start the backend stub and the real Streamlit frontend, then give tests a browser page.

Both servers run as child processes for the whole test session:
  backend stub  uvicorn stub_backend:app       (this folder's environment)
  frontend      streamlit run frontend/app.py  (the frontend's own uv environment,
                with BACKEND_URL pointing at the stub)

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
# Streamlit reruns the script after every interaction; give each check time to settle.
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


@pytest.fixture(scope="session")
def servers():
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "PYTHONUNBUFFERED": "1"}
    stub_log, frontend_log = ARTIFACTS / "stub_backend.log", ARTIFACTS / "frontend.log"
    stub = start(
        [sys.executable, "-m", "uvicorn", "stub_backend:app",
         "--host", "127.0.0.1", "--port", str(STUB_PORT)],
        E2E_DIR, env, stub_log,
    )
    frontend = start(
        ["uv", "run", "--frozen", "streamlit", "run", "app.py",
         "--server.headless", "true", "--server.address", "127.0.0.1",
         "--server.port", str(FRONTEND_PORT), "--browser.gatherUsageStats", "false"],
        FRONTEND_DIR,
        {**env, "BACKEND_URL": STUB_URL, "PIPELINE_TIMEOUT": "60"},
        frontend_log,
    )
    try:
        wait_until_healthy(f"{STUB_URL}/health", stub, stub_log)
        wait_until_healthy(f"{FRONTEND_URL}/_stcore/health", frontend, frontend_log)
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
    # A new context per test: no cookies or Streamlit session carry over.
    context = browser.new_context(viewport={"width": 1400, "height": 1000}, accept_downloads=True)
    page = context.new_page()
    page.set_default_timeout(30_000)
    # Every test starts with an empty request log in the stub.
    urllib.request.urlopen(urllib.request.Request(f"{STUB_URL}/_stub/requests", method="DELETE"))
    page.goto(FRONTEND_URL)
    page.get_by_text("1. Describe your experiment").wait_for()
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
