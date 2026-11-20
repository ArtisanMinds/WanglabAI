import pymupdf
import pytest

from open_webui.utils.library import guide
from open_webui.utils.library.citation_style import citation_styles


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
