import pymupdf
import pytest

from open_webui.utils.library import guide
from open_webui.utils.library.citation_style import (
    anchored_citation_source,
    citation_styles,
    correct_printed_citations,
    numeric_citations,
)


@pytest.mark.parametrize(("lines", "expected"), [
    (["Several teams investigated these questions (1-3).", "Other models give consistent predictions (4, 5)."], ("parenthesized",)),
    (["The authors tested several candidate devices [ 1 ].", "Subsequent studies replicated the findings [ 2-5 ]."], ("bracketed",)),
    (["Similar results were reported by Smith et al. (2019).", "The same effect was measured earlier (Wang, 2017)."], ("author-year",)),
    (["We identified two features: (1) cancellation and (2) reversal.",
      "Their values can be found in Fig. (1). See also equation (2)."], ()),
])
def test_document_profile_uses_repeated_body_evidence(tmp_path, lines, expected):
    path = tmp_path / "source.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        for index, line in enumerate(lines):
            page.insert_text((50, 80 + index * 40), line)
        pdf.save(path)
    assert citation_styles(str(path), "source") == expected


def test_paragraph_flag_is_typed_and_attached_only_to_its_own_recognized_block():
    source = {"regions": [
        {"kind": "paragraph", "text": "continues", "translation": "续文", "paragraph_start": False},
        {"kind": "paragraph", "text": "A new idea.", "translation": "新段", "paragraph_start": True},
        {"kind": "paragraph", "text": "Unclear.", "translation": "不确定", "paragraph_start": "false"},
        {"kind": "footnote", "text": "A note.", "translation": "注释", "paragraph_start": True},
    ]}
    regions = guide.page_regions(source, [0, 0, 1, 1])
    result = guide.recognized({"id": "doc", "user_id": "reader"}, {1: {"regions": regions}}, "vision")
    assert [block["meta"].get("paragraph_start") for block in result["blocks"]] == [False, True, None, None]


def test_numeric_citations_compare_this_papers_markers_without_counting_math():
    styles = ("parenthesized",)
    assert numeric_citations("The result (4、5) follows $x=(28)$.", styles) == {"4,5": 1}
    assert numeric_citations("The result (4, 5) follows $x=(28)$.", styles) == {"4,5": 1}


def test_native_source_repairs_an_ocr_changed_citation_number():
    region = {
        "text": "The simulation agrees with earlier work (28).",
        "meta": {"source_lines": [{"text": "The simulation agrees with earlier work (18)."}]},
    }
    assert anchored_citation_source(region, ("parenthesized",)) == "The simulation agrees with earlier work (18)."


def test_native_source_does_not_replace_unrelated_text_or_chinese_comma_translation():
    region = {
        "text": "The groups were social insects (4、5).",
        "meta": {"source_lines": [{"text": "The groups were social insects (4, 5)."}]},
    }
    assert anchored_citation_source(region, ("parenthesized",)) == region["text"]


def test_source_corrects_adjacent_citations_and_preserves_figure_and_equation_markers():
    source = r"See Fig. (1) and equation (3). The evidence (28)(6) supports $x=(28)$."
    native = r"See Fig. (1) and equation (3). The evidence (18)(6) supports $x=(28)$."
    translation = "见图（1）和公式（3）。证据（28）（6）支持 $x=(28)$。"
    assert correct_printed_citations(source, translation, native, ("parenthesized",)) == (
        native, "见图（1）和公式（3）。证据（18）（6）支持 $x=(28)$。"
    )


def test_source_number_correction_requires_matching_text_between_markers():
    source = "The regression (28) confirms the field experiments (6)."
    native = "The regression (18) corroborates the laboratory trials (6)."
    translation = "回归结果（28）证实了现场实验（6）。"
    assert correct_printed_citations(source, translation, native, ("parenthesized",)) == (source, translation)


def test_source_correction_cannot_guess_where_to_restore_a_missing_adjacent_translation_marker():
    source = "Prior evidence (28)(28) supports this conclusion."
    native = "Prior evidence (18)(28) supports this conclusion."
    translation = "既有证据（28）支持这一结论。"
    assert correct_printed_citations(source, translation, native, ("parenthesized",)) == (native, translation)
