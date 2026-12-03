"""Browser end-to-end tests: a real Chromium drives the real Streamlit frontend.

The backend is the stub in stub_backend.py, so these tests check the user flow
and the frontend-backend contract, not model quality. Each test is one thing a
user does on the page.
"""
from __future__ import annotations

import json
import re
import urllib.request
import zipfile

from playwright.sync_api import Page, expect

from conftest import STUB_URL
from stub_backend import FAIL_MESSAGE

# The smallest file the uploader accepts as a PDF; the stub does not parse it.
PDF_BYTES = b"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\ntrailer << /Root 1 0 R >>\n%%EOF\n"


def pdf(name: str) -> dict:
    return {"name": name, "mimeType": "application/pdf", "buffer": PDF_BYTES}


def enter_purpose(page: Page, text: str) -> None:
    box = page.get_by_label("Experiment purpose")
    box.fill(text)
    # Streamlit sends a text area's value to the server when it loses focus.
    box.blur()


def upload(page: Page, *names: str) -> None:
    page.locator('input[type="file"]').set_input_files([pdf(name) for name in names])
    count = len(names)
    expect(page.get_by_text(f"{count} paper(s) ready")).to_be_visible()


def generate_button(page: Page):
    return page.get_by_role("button", name="Generate baseline →")


def open_tab(page: Page, name: str):
    """Click a result tab and return its panel, so checks only look inside it."""
    tab = page.get_by_role("tab", name=name)
    tab.click()
    expect(tab).to_have_attribute("aria-selected", "true")
    return page.get_by_role("tabpanel", name=name)


def stub_requests() -> list[dict]:
    with urllib.request.urlopen(f"{STUB_URL}/_stub/requests") as response:
        return json.load(response)


def test_generate_is_disabled_until_purpose_and_paper_are_given(page: Page):
    button = generate_button(page)
    expect(button).to_be_disabled()

    enter_purpose(page, "Reproduce a text classification baseline")
    expect(button).to_be_disabled()

    upload(page, "paper.pdf")
    expect(button).to_be_enabled()

    # A purpose of only spaces does not count.
    enter_purpose(page, "   ")
    expect(button).to_be_disabled()
    assert stub_requests() == []


def test_successful_run_shows_every_result_tab_and_downloads_code(page: Page, tmp_path):
    purpose = "Reproduce a text classification baseline"
    enter_purpose(page, purpose)
    upload(page, "first.pdf", "second.pdf")
    generate_button(page).click()

    expect(page.get_by_text("Processing finished")).to_be_visible()
    expect(page.get_by_text("4 / 4 main stages finished")).to_be_visible()
    expect(page.get_by_text("Your research, connected")).to_be_visible()
    expect(page.get_by_text(f"Results for: {purpose}")).to_be_visible()
    expect(page.get_by_test_id("stMetric").filter(has_text="Papers processed")).to_contain_text("2")
    expect(page.get_by_test_id("stMetric").filter(has_text="Code output")).to_contain_text("Generated")

    # The frontend sent the purpose and both PDFs to the streaming endpoint.
    sent = stub_requests()
    assert [r["route"] for r in sent] == ["/pipeline/stream", "/pipeline/stream"]
    assert [r["filename"] for r in sent] == ["first.pdf", "second.pdf"]
    assert all(r["purpose"] == purpose and r["content_type"] == "application/pdf" for r in sent)
    assert all(r["bytes"] == len(PDF_BYTES) for r in sent)

    panel = open_tab(page, "Paper Skills")
    expect(panel.get_by_text("Stub paper 1", exact=True)).to_be_visible()
    expect(panel.get_by_text("Stub paper 2", exact=True)).to_be_visible()

    panel = open_tab(page, "Relevance")
    expect(panel.get_by_text("Stub paper 1 — Relevant")).to_be_visible()
    expect(panel.get_by_text("Clear training recipe").first).to_be_visible()

    panel = open_tab(page, "Run & evaluation")
    expect(panel.get_by_text("Execution and evaluation checks passed")).to_be_visible()
    expect(panel.get_by_text("Evaluation: ok")).to_be_visible()
    expect(panel.get_by_test_id("stMetric").filter(has_text="Latest execution")).to_contain_text("Succeeded")

    # Last on purpose: a download button click makes Streamlit rerun the page,
    # and a rerun resets the selected tab to the first one.
    panel = open_tab(page, "Code & download")
    expect(panel.get_by_text("Generated a stub baseline implementation.")).to_be_visible()
    with page.expect_download() as download_info:
        panel.get_by_role("button", name="Download generated codebase").click()
    download = download_info.value
    assert download.suggested_filename == "generated_code_e2e_run.zip"
    archive_path = tmp_path / download.suggested_filename
    download.save_as(archive_path)
    with zipfile.ZipFile(archive_path) as archive:
        assert "main.py" in archive.namelist()


def test_backend_error_is_shown_without_results(page: Page):
    enter_purpose(page, "Reproduce a baseline [fail]")
    upload(page, "paper.pdf")
    generate_button(page).click()

    expect(page.get_by_text(f"Pipeline failed: {FAIL_MESSAGE}")).to_be_visible()
    expect(page.get_by_text("Processing interrupted")).to_be_visible()
    expect(page.get_by_text("Your research, connected")).to_have_count(0)
    # The empty-state card stays, and the user can try again.
    expect(page.get_by_text("A clear path from paper to implementation")).to_be_visible()
    expect(generate_button(page)).to_be_enabled()


def test_older_backend_without_streaming_falls_back_to_pipeline(page: Page):
    enter_purpose(page, "Reproduce a baseline [legacy]")
    upload(page, "paper.pdf")
    generate_button(page).click()

    expect(page.get_by_text("Your research, connected")).to_be_visible()
    expect(page.get_by_test_id("stMetric").filter(has_text="Papers processed")).to_contain_text("1")
    # The stream route refused, so the only recorded upload went to /pipeline.
    assert [r["route"] for r in stub_requests()] == ["/pipeline"]


def test_new_experiment_clears_inputs_and_results(page: Page):
    enter_purpose(page, "Reproduce a text classification baseline")
    upload(page, "paper.pdf")
    generate_button(page).click()
    expect(page.get_by_text("Your research, connected")).to_be_visible()

    page.get_by_role("button", name="New experiment").click()

    expect(page.get_by_text("Your research, connected")).to_have_count(0)
    expect(page.get_by_label("Experiment purpose")).to_have_value("")
    expect(page.get_by_text(re.compile(r"\d+ paper\(s\) ready"))).to_have_count(0)
    expect(generate_button(page)).to_be_disabled()
