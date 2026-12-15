"""/process error paths and /health of the Paper Processor; Agent 1 is a fake."""

from test_process import BODY, app, fake_result, make_pdf, post  # noqa: F401  (app is a fixture)


def test_health_reports_pipeline_version(app):  # noqa: F811
    _, client, _, _, _ = app
    assert client.get("/health").json() == {"status": "ok", "pipeline_version": "v-test"}


def test_corrupt_cached_manifest_is_rebuilt(app):  # noqa: F811
    _, client, calls, _, root = app
    pdf = make_pdf(BODY)
    paper_id = post(client, pdf).json()["paper_id"]
    manifest = root / "skills" / paper_id / "manifest.json"
    manifest.write_text("{ cut off", encoding="utf-8")

    r = post(client, pdf)

    assert r.status_code == 200 and r.json()["paper_id"] == paper_id
    assert len(calls) == 2  # the broken cache was not trusted
    assert '"paper_id"' in manifest.read_text(encoding="utf-8")


def test_unparsable_pdf_is_400_and_not_stored(app):  # noqa: F811
    _, client, calls, _, root = app
    r = post(client, b"this is not a PDF file", "paper.pdf")
    assert r.status_code == 400
    assert r.json()["detail"].startswith("Could not parse PDF")
    assert calls == [] and not any((root / "uploads").iterdir())


def test_agent1_without_resources_is_502_and_leaves_no_skill(app, monkeypatch):  # noqa: F811
    main, client, _, _, root = app

    def empty_result(pdf, paper_id="paper", **kwargs):
        result = fake_result(paper_id)
        result["merged"]["resources"] = type(result["merged"]["resources"])()
        return result

    monkeypatch.setattr(main, "run_agent1", empty_result)
    r = post(client, make_pdf(BODY))
    assert r.status_code == 502
    assert r.json()["detail"] == "Agent 1 produced no resources for this paper."
    assert not list((root / "skills").glob("*/manifest.json"))
