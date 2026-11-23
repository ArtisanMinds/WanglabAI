import pymupdf
import pytest

from open_webui.utils.library import guide
from open_webui.utils.library.citation_style import (
    anchored_citation_source,
    citation_sequence,
    citation_styles,
    correct_printed_citations,
    numeric_citations,
    printed_citation_lines,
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


@pytest.mark.parametrize("citation", [False, True])
def test_page_ignores_native_math_exponents_and_keeps_neighboring_citations(citation):
    box = [0, 0, 1, .1]
    region = {"region_id": "paragraph", "kind": "paragraph", "bbox_source": "text_layer",
              "text": "The Reynolds number $Re^{2}$" + ("²" if citation else "") + " matters.",
              "translation": "雷诺数 $Re^{2}$" + ("<sup>2</sup>" if citation else "") + " 很重要。",
              "source_lines": [{"bbox": box, "text": "The Reynolds number Re" + ("22" if citation else "2") + " matters."}]}
    printed = [(box, region["source_lines"][0]["text"],
                "The Reynolds number Re" + ("²²" if citation else "²") + " matters.")]
    checked, quality = guide.check_page_citations([region], ("superscript",), printed_lines=printed)
    assert checked == [region]
    assert quality == {"citation_issues": []}

    if citation:
        bad = {**region, "translation": "雷诺数 $Re^{2}$ 很重要。"}
        checked, quality = guide.check_page_citations([bad], ("superscript",), printed_lines=printed)
        assert checked[0]["translation"] == ""
        assert quality["citation_issues"] == [{"region_id": "paragraph", "status": "translation_mismatch"}]


@pytest.mark.parametrize("translation", [
    "结果见²，现场见¹，补充说明见¹。",
    "结果见¹，现场见²，补充说明。",
    "结果见［1］，现场见²，补充说明见¹。",
    "结果见¹，现场见²，补充说明见¹²。",
])
def test_page_rejects_changed_citation_order_count_and_style(translation):
    region = {"region_id": "paragraph", "kind": "paragraph",
              "text": "The result¹, the field observation², and the additional detail¹.",
              "translation": translation}
    checked, quality = guide.check_page_citations([region], ("bracketed", "superscript"))
    assert checked[0]["translation"] == ""
    assert quality["citation_issues"] == [{"region_id": "paragraph", "status": "translation_mismatch"}]


def test_citations_keep_delimiters_and_accept_equivalent_typography():
    styles = ("bracketed", "parenthesized", "superscript", "author-year")
    source = "Evidence [12–14] and reports¹,³ (Smith et al., 2020; Jones & Ng, 2021a)."
    faithful = "证据［12—14］及报告<sup>1、3</sup>（Smith et al.，2020；Jones & Ng，2021a）。"
    expected = (("bracketed", "12-14"), ("superscript", "1,3"),
                ("author-year", "(smithetal.,2020;jones&ng,2021a)"))
    assert citation_sequence(source, styles) == citation_sequence(faithful, styles) == expected
    assert citation_sequence(faithful.replace("［12—14］", "（12—14）"), styles) != expected
    assert citation_sequence(faithful.replace("12—14", "12，14"), styles) != expected
    assert citation_sequence(faithful.replace("2021a", "2021b"), styles) != expected
    assert citation_sequence("模型见图（12），公式（3），$x=(5)$。", styles) == ()
    assert citation_sequence("Evidence<sup>3</sup>^{3}.", styles) == (("superscript", "3"),) * 2


def test_page_preserves_latex_wrapped_superscript_citations_and_inline_math():
    box = [0, 0, 1, .1]
    plain = "Prior work35 reports the Reynolds number Re2. Other studies28,37 confirm it."
    printed = "Prior work³⁵ reports the Reynolds number Re². Other studies²⁸,³⁷ confirm it."
    region = {"region_id": "paragraph", "kind": "paragraph", "bbox_source": "text_layer",
              "text": r"Prior work$^{35}$ reports the Reynolds number $Re^{2}$. Other studies\({}^{28,37}\) confirm it.",
              "translation": "既有研究³⁵报告了雷诺数 $Re^{2}$。其他研究$^{28,37}$证实了这一结果。",
              "source_lines": [{"bbox": box, "text": plain}]}
    checked, quality = guide.check_page_citations([region], ("superscript",), printed_lines=[(box, plain, printed)])
    assert checked == [region]
    assert quality == {"citation_issues": []}


@pytest.mark.parametrize(("clipped", "source"), [
    ("A published result [ 81", "A published result [81]."),
    ("164, 165, 202 ]. Several follow-up studies confirm this.", "[164, 165, 202]. Several follow-up studies confirm this."),
])
def test_saved_fragment_recovers_only_brackets_present_on_its_original_pdf_line(tmp_path, clipped, source):
    path = tmp_path / "citations.pdf"
    full = ("A published result [ 81 ]." if clipped.startswith("A published")
            else "[ 164, 165, 202 ]. Several follow-up studies confirm this.")
    styles = ("bracketed",)
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((50, 80), full)
        pdf.save(path)
    glyphs = printed_citation_lines(path, 0, styles)
    (bbox, _, _), = glyphs
    draft = next(number for _, number in citation_sequence(source, styles))
    region = {"region_id": "paragraph", "kind": "paragraph", "bbox_source": "text_layer", "text": source,
              "translation": "", "citation_draft": f"已发表的证据 [{draft}]。",
              "source_lines": [{"text": clipped, "bbox": bbox}]}
    checked, quality = guide.check_page_citations([region], styles, printed_lines=glyphs)
    assert checked[0]["translation"] == region["citation_draft"] and not quality["citation_issues"]
    region["source_lines"][0]["bbox"] = [0, .5, 1, .6]
    checked, quality = guide.check_page_citations([region], styles, printed_lines=glyphs)
    assert not checked[0]["translation"]
    assert quality["citation_issues"] == [{"region_id": "paragraph", "status": "source_unconfirmed"}]


@pytest.mark.parametrize("wrapper", ("$^{[49]}$", "$^{49}$", "^{49}", "^49", "⁴⁹", "<sup>49</sup>"))
def test_bracketed_citation_restores_printed_notation_without_rewriting_equations(wrapper):
    source = f"Evidence supports the conclusion.{wrapper} The value $Re^{{2}}$ matters."
    printed = "Evidence supports the conclusion.[49] The value Re2 matters."
    translation = f"证据支持此结论。{wrapper} 数值 $Re^{{2}}$ 很重要。"
    region = {"region_id": "paragraph", "kind": "paragraph", "text": source, "translation": "",
              "bbox_source": "text_layer", "citation_draft": translation, "source_lines": [{"text": printed}]}
    styles = ("bracketed",)
    checked, quality = guide.check_page_citations([region], styles)
    assert not quality["citation_issues"]
    assert checked[0]["text"] == source.replace(wrapper, "[49]")
    assert checked[0]["translation"] == translation.replace(wrapper, "[49]")

    region["source_lines"][0]["text"] = "Evidence supports the conclusion. The value Re2 [49] matters."
    checked, quality = guide.check_page_citations([region], styles)
    assert checked[0]["text"] == source and not checked[0]["translation"]
    assert quality["citation_issues"] == [{"region_id": "paragraph", "status": "source_unconfirmed"}]
