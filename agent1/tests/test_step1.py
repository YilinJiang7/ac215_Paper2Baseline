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
