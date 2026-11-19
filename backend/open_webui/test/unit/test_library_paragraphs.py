import pymupdf

from open_webui.utils.library.parse import parse_pdf
from open_webui.utils.library.paragraphs import join_lines


def test_visual_line_breaks_do_not_split_a_sentence_or_word(tmp_path):
    path = tmp_path / "wrapped.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=600, height=700)
        page.insert_text((50, 70), "A clear heading", fontsize=18)
        page.insert_text((50, 120), "We evaluate a longer retrieval experiment with an inter-", fontsize=12)
        page.insert_text((50, 144), "national cohort and retain the complete evidence.", fontsize=12)
        page.insert_text((50, 190), "The next paragraph stays separate.", fontsize=12)
        pdf.save(path)
    parsed = parse_pdf(path, document_id="native-wrap", user_id="test")
    assert [b["text"] for b in parsed["blocks"]] == [
        "A clear heading",
        "We evaluate a longer retrieval experiment with an international cohort and retain the complete evidence.",
        "The next paragraph stays separate.",
    ]
    paragraph = parsed["blocks"][1]
    assert len(paragraph["meta"]["spans"]) == 2
    assert paragraph["bbox"][1] < 120 / 700 < 144 / 700 < paragraph["bbox"][3]


def test_cjk_join_and_paragraph_indent(tmp_path):
    assert join_lines(["模型进行", "测试验证，周期为3天。 "]) == "模型进行测试验证，周期为3天。"
    path = tmp_path / "cjk.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=600, height=700)
        page.insert_text((70, 120), "我们提供完整的模型测试，根据要求进行", fontname="china-s", fontsize=14)
        page.insert_text((42, 146), "验证，周期为三天，保留相关测试记录。", fontname="china-s", fontsize=14)
        page.insert_text((70, 172), "具体内容如下：", fontname="china-s", fontsize=14)
        pdf.save(path)
    parsed = parse_pdf(path, document_id="cjk-wrap", user_id="test")
    assert [b["text"] for b in parsed["blocks"]] == [
        "我们提供完整的模型测试，根据要求进行验证，周期为三天，保留相关测试记录。",
        "具体内容如下：",
    ]


def test_table_encoded_as_one_drawing_is_structured_markdown(tmp_path):
    import asyncio
    from open_webui.utils.library.parse import parse_pdf_isolated
    from open_webui.utils.library.layout import extract_layout_isolated
    path = tmp_path / "single-path-table.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=600, height=700)
        shape = page.new_shape()
        for x in [40, 160, 360, 560]:
            shape.draw_line((x, 250), (x, 370))
        for y in [250, 290, 330, 370]:
            shape.draw_line((40, y), (560, y))
        shape.finish(color=(0, 0, 0))
        shape.commit()
        for row, values in enumerate([("Item", "Description", "Total"), ("One", "First test", "123"), ("Two", "Second test", "456")]):
            for column, text in enumerate(values):
                page.insert_text(([50, 170, 370][column], 275 + row * 40), text)
        assert len(page.get_drawings()) == 1
        pdf.save(path)
    parsed = parse_pdf(path, document_id="table", user_id="test")
    assert len(parsed["blocks"]) == 1
    table = parsed["blocks"][0]
    assert table["kind"] == "table"
    assert table["text"] == "| Item | Description | Total |\n| --- | --- | --- |\n| One | First test | 123 |\n| Two | Second test | 456 |"
    assert len(table["meta"]["cells"]) == 9
    isolated = asyncio.run(parse_pdf_isolated(path, document_id="table", user_id="test"))
    assert isolated["blocks"] == parsed["blocks"]
    layout = asyncio.run(extract_layout_isolated(path))
    assert layout["pages"][0]["regions"][0]["kind"] == "table"


def test_columns_and_finished_paragraphs_do_not_merge(tmp_path):
    path = tmp_path / "columns.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=600, height=700)
        for x, prefix in [(40, "Left"), (330, "Right")]:
            page.insert_text((x, 100), f"{prefix} column includes a long", fontsize=11)
            page.insert_text((x, 121), "continuation with evidence.", fontsize=11)
            page.insert_text((x, 142), "New paragraph remains separate.", fontsize=11)
        pdf.save(path)
    parsed = parse_pdf(path, document_id="columns", user_id="test")
    assert [b["text"] for b in parsed["blocks"]] == [
        "Left column includes a long continuation with evidence.", "New paragraph remains separate.",
        "Right column includes a long continuation with evidence.", "New paragraph remains separate.",
    ]


def test_bold_run_in_sentence_and_regular_prose_share_one_paragraph(tmp_path):
    path = tmp_path / "run-in.pdf"
    lead = "Deep learning to identify eigenfunctions."
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=600, height=700)
        page.insert_text((40, 100), lead, fontname="hebo", fontsize=11)
        x = 40 + pymupdf.get_text_length(lead, fontname="hebo", fontsize=11) + 3
        page.insert_text((x, 100), "The goal is compact", fontsize=11)
        page.insert_text((40, 115), "representations that preserve the full dynamics.", fontsize=11)
        page.insert_text((40, 160), "Results", fontname="hebo", fontsize=15)
        page.insert_text((40, 185), "A separate section remains separate.", fontsize=11)
        pdf.save(path)
    parsed = parse_pdf(path, document_id="run-in", user_id="test")
    assert [item["text"] for item in parsed["blocks"]] == [
        lead + " The goal is compact representations that preserve the full dynamics.",
        "Results", "A separate section remains separate.",
    ]
