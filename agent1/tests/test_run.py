from agent1 import llm, run
from agent1.metadata import PaperMetadata
from agent1.unit_prompt import UnitOutput

UNITS = [
    {"unit_id": "p:u0", "path": ["Front matter"], "tag": None, "skip": "front_matter",
     "text": "A Test Paper Ada Lovelace", "char_span": [0, 25], "words": 5},
    {"unit_id": "p:u1", "path": ["Abstract"], "tag": "abstract", "skip": "verbatim",
     "text": "Abstract We propose a test method.", "char_span": [25, 60], "words": 6},
    {"unit_id": "p:u2", "path": ["1 Introduction"], "tag": "introduction", "skip": None,
     "text": "Testing matters because untested code breaks in surprising ways.", "char_span": [60, 130], "words": 9},
    {"unit_id": "p:u3", "path": ["2 Method"], "tag": "method", "skip": None,
     "text": "We train with a learning rate of 0.001 for ten epochs on CIFAR-10.", "char_span": [130, 200], "words": 13},
]


def test_location_comes_from_tuned_endpoint():
    assert llm.location_for(run.TUNED_ENDPOINT) == "us"
    assert llm.location_for("gemini-3.8-flash") == llm.LOCATION


def test_pipeline_version_changes_with_model():
    assert run.pipeline_version("model-a") == run.pipeline_version("model-a")
    assert run.pipeline_version("model-a") != run.pipeline_version("model-b")


def test_run_agent1_end_to_end(monkeypatch, tmp_path):
    calls = []

    def fake_structured(model, system, user, schema, thinking=None):
        calls.append(model)
        if schema is UnitOutput:
            if "learning rate" in user and "failed_once" not in calls:
                calls.append("failed_once")
                raise RuntimeError("transient")  # first attempt fails, retry succeeds
            return UnitOutput(summary="A unit summary.", facts=[], secondary_tags=[])
        assert schema is PaperMetadata
        return PaperMetadata(title="A Test Paper", authors=["Ada Lovelace"], description="Tests.",
                             overall_summary="Summary.", capabilities=["testing"], method_names=[], keywords=[])

    monkeypatch.setattr(llm, "structured", fake_structured)
    monkeypatch.setattr(run, "step1", lambda doc, pid: ("A Test Paper", {"source": "embedded"}, UNITS))
    pdf = tmp_path / "x.pdf"
    import pymupdf
    d = pymupdf.open()
    d.new_page()
    d.save(pdf)

    result = run.run_agent1(pdf.read_bytes(), unit_model="tuned-model")
    assert result["stats"]["summarized"] == 2 and result["stats"]["missing"] == 0
    assert calls.count("tuned-model") == 3  # two units, one retry

    m = run.manifest_fields(result)
    assert m["available_resources"] == ["abstract", "introduction", "method"]
    assert m["resource_units"]["method"] == {"primary": ["u3"], "secondary": []}
    assert m["title"] == "A Test Paper" and m["outline_source"] == "embedded"
    assert m["models"]["unit"] == "tuned-model" and m["pipeline_version"] == run.pipeline_version("tuned-model")


def test_failed_unit_is_listed_as_missing(monkeypatch):
    def fake(u, context, model, thinking):
        if u["unit_id"] == "p:u3":
            raise RuntimeError("always fails")
        return {"output": {"summary": "s", "facts": [], "secondary_tags": []}}

    monkeypatch.setattr(run, "summarize_unit", fake)
    results = run.step2(UNITS, {}, "m", run.UNIT_THINKING, workers=2)
    assert set(results) == {"p:u2"}
