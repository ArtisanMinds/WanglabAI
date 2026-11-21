from open_webui.utils.library.citation_style import anchored_citation_source, numeric_citations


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
