from agent1 import metadata
from agent1.metadata import PaperMetadata, build_meta_prompt, clean, describe_paper, render_skill_md

UNITS = [
    {"unit_id": "p:u0", "skip": "front_matter", "tag": None, "text": "A Test Paper Ada Lovelace Alan Turing MIT"},
    {"unit_id": "p:u1", "skip": "verbatim", "tag": "abstract", "text": "Abstract We propose a test method."},
    {"unit_id": "p:u2", "skip": None, "tag": "introduction", "text": "..."},
    {"unit_id": "p:u3", "skip": "references", "tag": None, "text": "[1] Someone."},
]
SECTIONS = [
    {"path": ["1 Introduction"], "tag": "introduction", "summary": "Motivates testing."},
    {"path": ["3 Method", "3.1 Loss"], "tag": "method", "summary": "Defines the loss."},
]


def test_prompt_has_first_page_abstract_and_summaries_in_order():
    p = build_meta_prompt(UNITS, SECTIONS, "A Test Paper")
    assert "Extracted title: A Test Paper" in p
    assert "Ada Lovelace" in p and "We propose a test method." in p
    assert p.index("Motivates testing.") < p.index("Defines the loss.")
    assert "## 3 Method > 3.1 Loss (method)" in p
    assert "[1] Someone." not in p  # references never reach the model


def test_clean_dedupes_strips_and_limits():
    meta = PaperMetadata(
        title="  ", authors=["Ada  Lovelace", "ada lovelace", ""], description="d", overall_summary="s",
        capabilities=[f"tag {i}" for i in range(25)], method_names=["SAC", "sac", " DDPG "], keywords=[],
    )
    out = clean(meta, "Fallback Title")
    assert out.title == "Fallback Title"
    assert out.authors == ["Ada Lovelace"]
    assert out.method_names == ["SAC", "DDPG"]
    assert len(out.capabilities) == 20


def test_describe_paper_uses_shared_llm(monkeypatch):
    seen = {}

    def fake_structured(model, system, user, schema, thinking=None):
        seen.update(model=model, user=user)
        return schema(title="A Test Paper", authors=["Ada Lovelace"], description="Tests things.",
                      overall_summary="Summary.", capabilities=["testing"], method_names=["TM"], keywords=["unit"])

    monkeypatch.setattr(metadata.llm, "structured", fake_structured)
    out = describe_paper(UNITS, SECTIONS, "A Test Paper")
    assert seen["model"] == metadata.META_MODEL and "Defines the loss." in seen["user"]
    assert out["authors"] == ["Ada Lovelace"] and out["method_names"] == ["TM"]


def test_skill_md_matches_milestone2_layout():
    meta = {"title": "A Test Paper", "description": "Tests things.", "overall_summary": "Summary.",
            "capabilities": ["testing"]}
    md = render_skill_md("abc123", meta, ["introduction", "method"])
    assert md.startswith("---\nname: paper-abc123\ndescription: Tests things.\n---")
    assert "- references/method.md" in md and "## Usage guidance" in md
