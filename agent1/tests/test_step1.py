import pymupdf
import pytest

from agent1.normalize import normalize, quote_ok
from agent1.outline import from_embedded, locate, split_number
from agent1.text import extract
from agent1.units import check_tiling, make_units


# ---------------------------------------------------------------- normalization
def test_normalize_ligatures_hyphens_quotes_whitespace():
    raw = "We use the ﬁrst con-\ncatenated “base” model –  fine"
    assert normalize(raw) == 'We use the first concatenated "base" model - fine'


def test_quote_ok_is_case_sensitive_and_length_bounded():
    text = normalize("We train for 1M steps with Adam and a learning rate of 3e-4.")
    assert quote_ok("train for 1M steps with Adam", text)
    assert not quote_ok("Train for 1M steps with Adam", text)
    assert not quote_ok("with Adam", text)  # under 5 words
    assert not quote_ok("train for 2M steps with Adam", text)


def test_split_number():
    assert split_number("3.2 Reverse process") == ("3.2", "Reverse process")
    assert split_number("A Extended derivations") == ("A", "Extended derivations")
    assert split_number("Introduction") == (None, "Introduction")


# ---------------------------------------------------------------- synthetic paper
def make_pdf(pages: list[list[str]], toc: list[list]) -> pymupdf.Document:
    doc = pymupdf.open()
    for lines in pages:
        page = doc.new_page()
        y = 72
        for line in lines:
            page.insert_text((72, y), line, fontsize=10)
            y += 14
    doc.set_toc(toc)
    return doc


@pytest.fixture
def paper():
    doc = make_pdf(
        [
            ["A Test Paper", "Abstract", "We study tests.", "1", "Introduction", "Tests matter."],
            ["2 Method", "Our method is simple.", "2.1 Loss", "We minimize a loss.",
             "References", "[1] Someone. 2020."],
        ],
        [[1, "1 Introduction", 1], [1, "2 Method", 2], [2, "2.1 Loss", 2]],
    )
    return doc, extract(doc)


def test_locate_number_on_its_own_line(paper):
    doc, text = paper
    offset = locate(text, "1 Introduction", 1, 0)
    assert offset is not None and text.full[offset:].startswith("1\nIntroduction")


def test_outline_finds_references_missing_from_toc(paper):
    doc, text = paper
    outline = from_embedded("test", doc, text)
    assert [h.title for h in outline.headings] == ["1 Introduction", "2 Method", "2.1 Loss", "References"]
    assert outline.headings[-1].skip == "references"


def test_units_tile_text_and_skip_references(paper):
    doc, text = paper
    outline = from_embedded("test", doc, text)
    for h in outline.headings:
        h.tag = h.tag or ("method" if "Method" in h.title or "Loss" in h.title else "introduction")
    units = make_units(outline, text.full)
    check_tiling(units, len(text.full))
    by_path = {tuple(u["path"]): u for u in units}
    assert by_path[("Abstract",)]["skip"] == "verbatim"
    assert by_path[("References",)]["skip"] == "references"
    # short section: subsection stays inside its parent unit
    assert "We minimize a loss." in by_path[("2 Method",)]["text"]


def test_long_section_splits_into_subsections(paper):
    doc, text = paper
    outline = from_embedded("test", doc, text)
    units = make_units(outline, text.full, split_tokens=5)
    paths = [u["path"] for u in units]
    assert any(p[0] == "2 Method" and len(p) == 2 and p[1].startswith("2.1 Loss") for p in paths)
    check_tiling(units, len(text.full))


# ---------------------------------------------------------------- model path validation
def test_repair_tasks_find_numbering_gap_and_fix_level_jump():
    from agent1.outline import Heading, find_repair_tasks

    hs = [
        Heading(0, 1, "1 Intro", "1", 1, 0),
        Heading(1, 1, "2 Method", "2", 1, 100),
        Heading(2, 3, "2.1.1 Loss", "2.1.1", 1, 150),  # level jump 1 -> 3
        Heading(3, 1, "4 Results", "4", 1, 200),       # 3 is missing
    ]
    flags = []
    tasks = find_repair_tasks(hs, 300, split_tokens=6000, flags=flags)
    assert hs[2].level == 2 and flags[0]["issue"] == "level_jump_fixed"
    gaps = [t for t in tasks if t["type"] == "numbering_gap"]
    assert len(gaps) == 1 and gaps[0]["expected_number"] == "3"


def test_long_section_with_subsections_is_not_a_repair_task():
    from agent1.outline import Heading, find_repair_tasks

    hs = [Heading(0, 1, "1 Intro", "1", 1, 0), Heading(1, 1, "2 Experiments", "2", 1, 100),
          Heading(2, 2, "2.1 Setup", "2.1", 1, 120), Heading(3, 1, "3 Conclusion", "3", 1, 900)]
    tasks = find_repair_tasks(hs, 1000, split_tokens=6000, flags=[])
    assert not [t for t in tasks if t["type"] == "long_span" and t["after"].title == "2 Experiments"]


# ---------------------------------------------------------------- step 2 output cleaning
def test_clean_drops_unquoted_facts_and_disallowed_tags():
    from agent1.summarize import clean
    from agent1.unit_prompt import UnitOutput

    unit = {"text": normalize("We train for 1M steps with Adam and a learning rate of 3e-4 on MuJoCo tasks."),
            "tag": "experiments"}
    out = UnitOutput(
        summary="Training setup.",
        facts=[
            {"type": "hyperparameter", "text": "lr 3e-4", "quote": "a learning rate of 3e-4 on"},
            {"type": "dataset", "text": "Atari", "quote": "we evaluate on Atari games"},      # not in text
            {"type": "other", "label": None, "text": "x", "quote": "train for 1M steps with"},  # other needs label
        ],
        secondary_tags=[
            {"tag": "training", "quote": "We train for 1M steps with Adam"},
            {"tag": "experiments", "quote": "We train for 1M steps with Adam"},  # same as primary
        ],
    )
    cleaned, stats = clean(out, unit)
    assert [f.text for f in cleaned.facts] == ["lr 3e-4"]
    assert [t.tag for t in cleaned.secondary_tags] == ["training"]
    assert stats["facts_valid"] == 1 and stats["facts_total"] == 3


# ---------------------------------------------------------------- model output parsing
def test_parse_accepts_raw_control_characters():
    from agent1.llm import parse
    from agent1.unit_prompt import UnitOutput

    # what failed for 2006.04779:u13: a raw 0x14 (math-font bracket) inside a quote
    text = '{"summary": "Proof.", "facts": [{"type": "other", "label": "bound", ' \
           '"text": "x", "quote": "the bound \x14 holds for all states s"}], "secondary_tags": []}'
    with pytest.raises(Exception):
        UnitOutput.model_validate_json(text)  # the old strict parsing
    out = parse(text, UnitOutput)
    assert out.facts[0].quote == "the bound \x14 holds for all states s"


# ---------------------------------------------------------------- abstract boundary (outline_v2)
def _abstract(lines: list[str]) -> str:
    from agent1.units import abstract_end

    full = "\n".join(lines) + "\n"
    return full[: abstract_end(full, 0, len(full))]


def test_abstract_stops_before_page1_figure():
    # DrQ-v2: chart axis labels follow the abstract on page 1
    text = _abstract(["Abstract", "We present DrQ-v2, a model-free RL algorithm.", "It is simple.",
                      "0.0", "0.5", "1.0", "Frames (x106)", "Figure 1: DrQ-v2 is efficient."])
    assert text.rstrip().endswith("It is simple.")


def test_abstract_stops_at_caption_and_contents():
    # Decision Transformer: caption, footnote, arXiv stamp and a printed table of contents
    text = _abstract(["Abstract", "We introduce a framework.", "Figure 1: Decision Transformer architecture.",
                      "arXiv:2106.01345v2 [cs.LG] 24 Jun 2021", "Contents", "1", "Introduction", "3"])
    assert text.rstrip().endswith("We introduce a framework.")


def test_normal_abstract_is_unchanged():
    # SimCLR: narrow two-column lines, one short paragraph end, no figure
    lines = ["Abstract", "This paper presents SimCLR: a simple framework", "for contrastive learning.",
             "labels.", "We show that (1) composition of augmentations", "matters a lot."]
    full = "\n".join(lines) + "\n"
    assert _abstract(lines) == full
