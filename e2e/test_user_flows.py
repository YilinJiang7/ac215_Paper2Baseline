"""Browser end-to-end tests: a real Chromium drives the real React frontend.

The backend is the stub in stub_backend.py, so these tests check the user flow
and the frontend-backend contract, not model quality. Each test is one thing a
user does on the page.
"""
from __future__ import annotations

import json
import urllib.request
import zipfile

from playwright.sync_api import Page, expect

from conftest import HEADLINE, STUB_URL
from stub_backend import FAIL_MESSAGE

# The smallest file the page accepts as a PDF; the stub does not parse it.
PDF_BYTES = b"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\ntrailer << /Root 1 0 R >>\n%%EOF\n"
GOAL = "Reproduce a text classification baseline"


def pdf(name: str) -> dict:
    return {"name": name, "mimeType": "application/pdf", "buffer": PDF_BYTES}


def goal_box(page: Page):
    return page.get_by_label("What do you want to build?")


def upload(page: Page, *names: str) -> None:
    page.locator('input[type="file"]').set_input_files([pdf(name) for name in names])
    papers = page.get_by_role("list", name="Papers")
    for name in names:
        expect(papers.get_by_text(name, exact=True)).to_be_visible()


def build_button(page: Page):
    return page.get_by_role("button", name="Build baseline")


def start_run(page: Page, goal: str, *names: str) -> None:
    goal_box(page).fill(goal)
    upload(page, *names)
    build_button(page).click()


def open_step(page: Page, name: str):
    """Click a step of the track and return its details panel, so checks only look inside it."""
    page.get_by_role("button", name=name).click()
    panel = page.get_by_role("region", name=f"{name} details")
    expect(panel).to_be_visible()
    return panel


def stub_requests() -> list[dict]:
    with urllib.request.urlopen(f"{STUB_URL}/_stub/requests") as response:
        return json.load(response)


def test_build_is_disabled_until_goal_and_paper_are_given(page: Page):
    button = build_button(page)
    expect(button).to_be_disabled()

    goal_box(page).fill(GOAL)
    expect(button).to_be_disabled()

    upload(page, "paper.pdf")
    expect(button).to_be_enabled()

    # A goal of only spaces does not count.
    goal_box(page).fill("   ")
    expect(button).to_be_disabled()
    assert stub_requests() == []


def test_successful_run_shows_result_step_details_and_downloads_code(page: Page, tmp_path):
    start_run(page, GOAL, "first.pdf", "second.pdf")

    expect(page.get_by_role("heading", name="Your baseline is ready")).to_be_visible()
    expect(page.get_by_text("Ran successfully in a sandbox")).to_be_visible()
    expect(page.get_by_text("2 papers", exact=True)).to_be_visible()
    # Generated data is never presented as a reproduction of the paper.
    expect(page.get_by_text("not a reproduction of the paper's results")).to_be_visible()

    # The frontend sent the goal and both PDFs to the streaming endpoint.
    sent = stub_requests()
    assert [r["route"] for r in sent] == ["/pipeline/stream", "/pipeline/stream"]
    assert [r["filename"] for r in sent] == ["first.pdf", "second.pdf"]
    assert all(r["purpose"] == GOAL and r["content_type"] == "application/pdf" for r in sent)
    assert all(r["bytes"] == len(PDF_BYTES) for r in sent)

    panel = open_step(page, "Read paper")
    expect(panel.get_by_text("Read 2 papers.")).to_be_visible()
    expect(panel.get_by_text("Stub paper 2", exact=True)).to_be_visible()

    panel = open_step(page, "Check relevance")
    expect(panel.get_by_text("2 of 2 papers match your goal.")).to_be_visible()
    expect(panel.get_by_text("Relevant. Stub paper 1 matches the experiment purpose.")).to_be_visible()

    panel = open_step(page, "Find or write code")
    expect(panel.get_by_text("Generated a stub baseline implementation.")).to_be_visible()
    expect(panel.get_by_text("main.py, pyproject.toml, README.md")).to_be_visible()
    expect(panel.get_by_text("Added a test split.")).to_be_visible()

    panel = open_step(page, "Prepare data")
    expect(panel.get_by_text("Generated (synthetic)")).to_be_visible()
    expect(panel.get_by_text("test.csv, 20 rows")).to_be_visible()

    panel = open_step(page, "Run in sandbox")
    expect(panel.get_by_text("python main.py --split test")).to_be_visible()
    expect(panel.get_by_text("Finished, exit code 0")).to_be_visible()
    expect(panel.get_by_text("stub training finished")).to_be_visible()

    panel = open_step(page, "Evaluate")
    expect(panel.get_by_text("The results look right.")).to_be_visible()
    expect(panel.get_by_text("accuracy: 0.81")).to_be_visible()
    expect(panel.get_by_text("Not comparable (generated data)")).to_be_visible()

    with page.expect_download() as download_info:
        page.get_by_role("link", name="Download code").click()
    download = download_info.value
    assert download.suggested_filename == "generated_code_e2e_run.zip"
    archive_path = tmp_path / download.suggested_filename
    download.save_as(archive_path)
    with zipfile.ZipFile(archive_path) as archive:
        assert "main.py" in archive.namelist()


def test_backend_error_is_shown_without_a_result(page: Page):
    start_run(page, f"{GOAL} [fail]", "paper.pdf")

    expect(page.get_by_role("heading", name="The run stopped")).to_be_visible()
    expect(page.get_by_role("alert")).to_have_text(FAIL_MESSAGE)
    expect(page.get_by_text("Stopped at: Read paper")).to_be_visible()
    expect(page.get_by_role("link", name="Download code")).to_have_count(0)
    # The run was sent once and never retried.
    assert [r["route"] for r in stub_requests()] == ["/pipeline/stream"]

    # The goal and paper are kept, so the user can try again.
    page.get_by_role("button", name="Back to your inputs").click()
    expect(goal_box(page)).to_have_value(f"{GOAL} [fail]")
    expect(page.get_by_role("list", name="Papers").get_by_text("paper.pdf", exact=True)).to_be_visible()
    expect(build_button(page)).to_be_enabled()


def test_older_backend_without_streaming_falls_back_to_pipeline(page: Page):
    start_run(page, f"{GOAL} [legacy]", "paper.pdf")

    expect(page.get_by_role("heading", name="Your baseline is ready")).to_be_visible()
    expect(page.get_by_text("paper.pdf", exact=True)).to_be_visible()
    # The stream route refused, so the only recorded upload went to /pipeline.
    assert [r["route"] for r in stub_requests()] == ["/pipeline"]


def test_start_a_new_baseline_clears_inputs_and_result(page: Page):
    start_run(page, GOAL, "paper.pdf")
    expect(page.get_by_role("heading", name="Your baseline is ready")).to_be_visible()

    page.get_by_role("button", name="Start a new baseline").click()

    expect(page.get_by_role("heading", name=HEADLINE)).to_be_visible()
    expect(page.get_by_role("heading", name="Your baseline is ready")).to_have_count(0)
    expect(goal_box(page)).to_have_value("")
    expect(page.get_by_role("list", name="Papers")).to_have_count(0)
    expect(build_button(page)).to_be_disabled()


def test_recent_reopens_a_finished_baseline_after_a_reload(page: Page):
    page.get_by_role("button", name="Recent").click()
    expect(page.get_by_text("Nothing here yet.")).to_be_visible()
    page.keyboard.press("Escape")

    start_run(page, GOAL, "paper.pdf")
    expect(page.get_by_role("heading", name="Your baseline is ready")).to_be_visible()
    page.get_by_role("button", name="Start a new baseline").click()

    # The list lives in the browser, so it survives a reload.
    page.reload()
    page.get_by_role("heading", name=HEADLINE).wait_for()
    page.get_by_role("button", name="Recent").click()
    dialog = page.get_by_role("dialog", name="Recent baselines")
    expect(dialog.get_by_text("paper.pdf", exact=True)).to_be_visible()
    expect(dialog.get_by_text("Ran successfully in a sandbox")).to_be_visible()
    dialog.get_by_role("button", name="paper.pdf").first.click()

    expect(page.get_by_role("heading", name="Your baseline is ready")).to_be_visible()
    expect(page.get_by_text("Saved ")).to_be_visible()
    panel = open_step(page, "Find or write code")
    expect(panel.get_by_text("Generated a stub baseline implementation.")).to_be_visible()
    page.keyboard.press("Escape")

    page.get_by_role("button", name="View your goal").click()
    expect(page.get_by_role("dialog", name="Your goal").get_by_text(GOAL)).to_be_visible()
    page.keyboard.press("Escape")

    # Leaving a reopened baseline also gives an empty form.
    page.get_by_role("button", name="Start a new baseline").click()
    expect(goal_box(page)).to_have_value("")
    expect(build_button(page)).to_be_disabled()
