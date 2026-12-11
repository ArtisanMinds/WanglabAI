import asyncio
import hashlib
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from open_webui.utils.library import evidence, graph_index, model_gateway, parse, search


def block(id="b1", text="Alpha uses DatasetBeta to test retrieval.", **changes):
    return {"id": id, "user_id": "owner", "document_id": "doc", "parse_version": "v1",
            "page_index": 0, "block_index": 0, "kind": "paragraph", "bbox": [0, 0, 1, 1],
            "text": text, "meta": {}, **changes}


def graph_payload():
    return {"entities": [{"name": "Alpha", "type": "method", "block_ids": ["b1"]},
                         {"name": "DatasetBeta", "type": "dataset", "block_ids": ["b1"]}],
            "relations": [{"source": "Alpha", "target": "DatasetBeta", "predicate": "uses",
                           "evidence": [{"block_id": "b1", "quote": "Alpha uses DatasetBeta"}]}]}


def test_real_pdf_has_stable_original_page_coordinates_and_version(tmp_path):
    import pymupdf

    path = tmp_path / "paper.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=400, height=600)
        page.insert_text((40, 80), "Alpha uses DatasetBeta.")
        pdf.new_page()
        pdf.save(path)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    result = parse.parse_pdf(path, document_id="doc", user_id="owner", expected_sha256=digest)
    assert result["status"] == "ready"
    assert result["page_count"] == 2
    assert len(result["blocks"]) == 1
    first = result["blocks"][0]
    assert first["id"] == parse.block_id("doc", 0, 0)
    assert first["page_index"] == 0
    assert first["text"] == "Alpha uses DatasetBeta."
    assert all(0 <= value <= 1 for value in first["bbox"])
    with pytest.raises(parse.PDFParseError, match="revision_changed"):
        parse.parse_pdf(path, document_id="doc", user_id="owner", expected_sha256="wrong")


def test_empty_pdf_is_readable_but_never_claims_text_extraction(tmp_path):
    import pymupdf

    path = tmp_path / "scan.pdf"
    with pymupdf.open() as pdf:
        pdf.new_page()
        pdf.save(path)
    result = parse.parse_pdf(path, document_id="scan", user_id="owner")
    assert result["status"] == "no_text"
    assert result["blocks"] == []


def test_pdf_page_labels_can_start_after_the_first_page(tmp_path):
    import pymupdf

    path = tmp_path / "sparse-labels.pdf"
    with pymupdf.open() as pdf:
        pdf.new_page()
        pdf.new_page()
        pdf.set_page_labels([{"startpage": 1, "style": "D", "prefix": "S", "firstpagenum": 1}])
        pdf.save(path)

    result = parse.parse_pdf(path, document_id="doc", user_id="owner")
    assert [page["label"] for page in result["pages"]] == ["1", "S1"]


def test_graph_requires_exact_source_scope_and_verbatim_evidence():
    payload = graph_payload()
    valid = graph_index.validate_graph(payload, [block()], user_id="owner", document_id="doc", parse_version="v1")
    assert len(valid["relations"]) == 1
    for changes in ({"user_id": "other"}, {"document_id": "other"}, {"parse_version": "v0"}):
        rejected = graph_index.validate_graph(payload, [block(**changes)], user_id="owner", document_id="doc", parse_version="v1")
        assert rejected["entities"] == rejected["relations"] == []
    payload["relations"][0]["evidence"][0]["quote"] = "Alpha improves DatasetBeta"
    rejected = graph_index.validate_graph(payload, [block()], user_id="owner", document_id="doc", parse_version="v1")
    assert rejected["relations"] == []


def test_graph_merging_does_not_merge_author_homonyms_or_document_versions():
    payload = {"entities": [{"name": "Alex Smith", "type": "author", "block_ids": ["b1"]}], "relations": []}
    graphs = [graph_index.validate_graph(payload, [block(text="Alex Smith wrote this.", document_id=doc)],
              user_id="owner", document_id=doc, parse_version="v1") for doc in ("doc1", "doc2")]
    assert graphs[0]["entities"][0]["id"] != graphs[1]["entities"][0]["id"]
    with pytest.raises(ValueError, match="scope_mismatch"):
        graph_index.merge_graphs(graphs)


def test_retrieval_no_answer_and_owner_document_isolation():
    sources = [block(), block("private", "RareSecretOnly appears here", user_id="other")]
    assert search.search_library("RareSecretOnly", sources, user_id="owner")["status"] == "no_results"
    assert search.search_library("Alpha", sources, user_id="owner", document_ids={"not-doc"})["results"] == []
    assert search.search_library("unrelated quantum entanglement", sources, user_id="owner")["results"] == []
    found = search.search_library("Alpha", sources, user_id="owner")["results"]
    assert len(found) == 1 and found[0]["block_id"] == "b1" and found[0]["page"] == 1


def test_graph_extends_lexical_retrieval_with_matching_source_versions():
    b1 = block()
    b2 = block("b2", "DatasetBeta includes human annotated examples.")
    payload = graph_payload()
    payload["entities"][1]["block_ids"].append("b2")
    graph = graph_index.validate_graph(payload, [b1, b2], user_id="owner", document_id="doc", parse_version="v1")
    found = search.search_library("Alpha", [b1, b2], [graph], user_id="owner")["results"]
    assert {r["block_id"] for r in found} == {"b1", "b2"}
    graph["parse_version"] = "old"
    assert [r["block_id"] for r in search.search_library("Alpha", [b1, b2], [graph], user_id="owner")["results"]] == ["b1"]


def test_translation_preserves_math_and_cache_is_scoped():
    source = block(text="The value E=mc2 is constant [3].", meta={"formulas": [{"text": "E=mc2"}]})
    async def translate(model, system, prompt):
        data = json.loads(prompt)
        return {"text": json.dumps({"translation": data["paragraph"].replace("The value", "数值")}), "usage": {"total_tokens": 4}}
    result = asyncio.run(model_gateway.translate_block(source, model_id="text", target_language="zh-CN", glossary={}, complete=translate))
    assert "E=mc2" in result["translation"] and "[3]" in result["translation"]
    args = dict(user_id="owner", revision="hash", model_id="text", target_language="zh-CN", glossary={})
    key = model_gateway.translation_key(source, **args)
    assert key != model_gateway.translation_key(source, **{**args, "user_id": "other"})
    assert key != model_gateway.translation_key(source, **{**args, "glossary": {"value": "值"}})
    broken = AsyncMock(return_value={"text": '{"translation":"数值已省略"}'})
    with pytest.raises(ValueError, match="formula_changed"):
        asyncio.run(model_gateway.translate_block(source, model_id="text", target_language="zh", glossary={}, complete=broken))


def test_no_evidence_does_not_charge_and_fabricated_citations_are_rejected():
    completion = AsyncMock()
    result = asyncio.run(evidence.answer_with_evidence("test", [], model_id="text", complete=completion))
    assert result["status"] == "insufficient_evidence"
    completion.assert_not_called()
    completion.return_value = {"text": '{"answer":"A claim [S99]","source_keys":["S99"],"sufficient":true}'}
    with pytest.raises(ValueError, match="invalid_evidence"):
        asyncio.run(evidence.answer_with_evidence("test", [{"page": 1, "text": "Evidence"}], model_id="text", complete=completion))


@pytest.mark.parametrize("corrected_source", [False, True])
def test_saved_translation_export_retains_page_mapping_and_original_file(tmp_path, corrected_source):
    import pymupdf
    from open_webui.utils.library.render import render_saved_translations

    source, mono, dual = [tmp_path / f"{name}.pdf" for name in ("original", "mono", "dual")]
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=400, height=600)
        page.insert_textbox(pymupdf.Rect(40, 60, 360, 140), "Original research paragraph with source [3].", fontsize=12)
        page.draw_rect(pymupdf.Rect(40, 200, 200, 300), color=(1, 0, 0))
        pdf.new_page()
        pdf.save(source)
    original = source.read_bytes()
    parsed = parse.parse_pdf(source, document_id="doc", user_id="owner")
    first = parsed["blocks"][0]
    result = render_saved_translations(source, parsed["blocks"], [{"block_id": first["id"],
        "source": first["text"].replace("[3]", "<sup>3</sup>") if corrected_source else first["text"],
        **({"source_block_text": first["text"]} if corrected_source else {}),
        "translation": "Translated research [3]."}], mono, dual)
    assert result["status"] == "ready"
    assert source.read_bytes() == original
    assert result["page_map"][1] == {"source_page_index": 1, "mono_page_index": 1,
                                     "dual_original_page_index": 2, "dual_translation_page_index": 3}
    with pymupdf.open(mono) as pdf:
        assert len(pdf) == 2
        assert "Translated research" in pdf[0].get_text()
        assert "Original research" not in pdf[0].get_text()
        assert len(pdf[0].get_drawings()) >= 1
    with pymupdf.open(dual) as pdf:
        assert len(pdf) == 4
        assert "Original research" in pdf[0].get_text()
        assert "Translated research" in pdf[1].get_text()


def test_pdf_export_keeps_source_and_paginates_translation_when_it_overflows(tmp_path):
    import pymupdf
    from open_webui.utils.library.render import render_saved_translations

    source, mono, dual = [tmp_path / f"{name}.pdf" for name in ("original", "mono", "dual")]
    with pymupdf.open() as pdf:
        pdf.new_page(width=400, height=600).insert_text((40, 80), "Short source.", fontsize=12)
        pdf.save(source)
    parsed = parse.parse_pdf(source, document_id="doc", user_id="owner")
    first = parsed["blocks"][0]
    result = render_saved_translations(source, parsed["blocks"], [{"block_id": first["id"],
        "source": first["text"], "translation": "A much longer translation with details. " * 100}], mono, dual)
    assert result["status"] == "ready"
    assert result["continued_block_ids"] == [first["id"]]
    assert result["unrendered"] == []
    with pymupdf.open(mono) as pdf:
        assert "Short source." in pdf[0].get_text()
        assert len(pdf) > 1
        extracted = " ".join(" ".join(page.get_text() for page in pdf).split())
        assert extracted.count("A much longer translation") == 100
        assert result["page_map"][0]["mono_continuation_page_indices"] == list(range(1, len(pdf)))


def test_saved_translation_renders_formula_from_exact_source_span(tmp_path):
    import pymupdf
    from open_webui.utils.library.render import render_saved_translations

    source, mono, dual = [tmp_path / f"{name}.pdf" for name in ("original", "mono", "dual")]
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=400, height=600)
        page.insert_text((40, 80), "The important equation E=mc2 is unchanged.", fontsize=12)
        pdf.save(source)
    parsed = parse.parse_pdf(source, document_id="doc", user_id="owner")
    first = parsed["blocks"][0]
    # A source-level anchor fixture stands in for a mathematical-font span.
    with pymupdf.open(source) as pdf:
        rect = pdf[0].search_for("E=mc2")[0]
        first["meta"]["formulas"] = [{"text": "E=mc2", "bbox": [rect.x0 / 400, rect.y0 / 600, rect.x1 / 400, rect.y1 / 600]}]
    first["bbox"][3] += 0.03
    result = render_saved_translations(source, [first], [{"block_id": first["id"], "source": first["text"],
        "translation": "Equation E=mc2."}], mono, dual)
    assert result["status"] == "ready"
    with pymupdf.open(mono) as pdf:
        assert "Equation" in pdf[0].get_text()
        assert len(pdf[0].get_images()) == 1


def test_gateway_keeps_requester_and_isolates_state_per_call(monkeypatch):
    import sys
    from starlette.requests import Request

    calls = []
    async def generate(request, payload, user, **kwargs):
        calls.append((request, payload, user, kwargs))
        assert not hasattr(request.state, "chat_id")
        return {"id": f"receipt-{len(calls)}", "choices": [{"message": {"content": '{"translation":"x"}'}}],
                "usage": {"total_tokens": 5}}
    monkeypatch.setitem(sys.modules, "open_webui.routers.openai", SimpleNamespace(generate_chat_completion=generate))
    monkeypatch.setitem(sys.modules, "open_webui.utils.agent_runtime", SimpleNamespace(is_image_model=lambda model: False))
    monkeypatch.setattr(model_gateway, "text_reasoning_levels", lambda *_args: ())
    app = SimpleNamespace(state=SimpleNamespace(MODELS={"catalog-model": {"id": "catalog-model"}}))
    request = Request({"type": "http", "app": app, "state": {"chat_id": "other-chat"}})
    user = SimpleNamespace(id="payer")
    async def run():
        complete = model_gateway.openwebui_complete(request, user, job_id="job", purpose="translate")
        return [await complete("catalog-model", "rules", "paragraph1"),
                await complete("catalog-model", "rules", "paragraph2")]
    results = asyncio.run(run())
    assert [r["provider_response_id"] for r in results] == ["receipt-1", "receipt-2"]
    assert all(call[2] is user for call in calls)
    assert all("bypass_filter" not in call[3] for call in calls)
    assert calls[0][0] is not calls[1][0]
    assert calls[0][0].state.credit_idempotency_prefix == "library:payer:job"
    assert calls[0][1]["metadata"] == {"task": "library_translate", "library_job_id": "job"}


def test_translation_output_budget_handles_long_blocks_without_accepting_truncated_results():
    prompt = json.dumps({"paragraph": "An important scientific result. " * 300})
    assert model_gateway.output_budget("translate", prompt) > 4096
    assert model_gateway.output_budget("index", prompt) == 16384
    assert model_gateway.output_budget("metadata", prompt) == 4096
    for response in ({"choices": [{"finish_reason": "length"}]},
                     {"stop_reason": "max_tokens"},
                     {"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}}):
        with pytest.raises(ValueError, match="model_output_truncated"):
            model_gateway.require_complete_response(response)
    model_gateway.require_complete_response({"choices": [{"finish_reason": "stop"}]})


def test_translation_splits_a_long_block_and_reassembles_every_part(monkeypatch):
    monkeypatch.setattr(model_gateway, "TRANSLATION_SEGMENT_TOKENS", 80)
    text = "\n".join(f"Observation {index}: the measured value E=mc2 was preserved." for index in range(400))
    source = block(text=text, meta={"formulas": [{"text": "E=mc2"}]})
    calls = []

    async def translate(_model, _system, prompt):
        part = json.loads(prompt)["paragraph"]
        calls.append(part)
        return {"text": json.dumps({"translation": part.replace("Observation", "观测")}), "usage": {"total_tokens": 5}}

    result = asyncio.run(model_gateway.translate_block(source, model_id="text", target_language="zh-CN", glossary={}, complete=translate))
    assert len(calls) > 1 and len(text) > 16000
    assert result["translation"] == text.replace("Observation", "观测")
    assert result["receipt"]["usage"]["total_tokens"] == len(calls) * 5


def test_translation_splits_on_truncation_and_stops_when_a_small_segment_still_fails():
    source = block(text="First segment. Second segment. Third segment. Fourth segment.")
    calls = []

    async def translate(_model, _system, prompt):
        part = json.loads(prompt)["paragraph"]
        calls.append(part)
        if len(part) > 20:
            raise model_gateway.OutputTruncated({"total_tokens": 3})
        return {"text": json.dumps({"translation": part}), "usage": {"total_tokens": 5}}

    result = asyncio.run(model_gateway.translate_block(source, model_id="text", target_language="zh-CN", glossary={}, complete=translate))
    assert len(calls) == 7
    assert result["translation"] == source["text"]
    assert result["receipt"]["usage"]["total_tokens"] == 29

    complete = AsyncMock(side_effect=model_gateway.OutputTruncated())
    with pytest.raises(model_gateway.OutputTruncated):
        asyncio.run(model_gateway.translate_block(source, model_id="text", target_language="zh-CN", glossary={}, complete=complete))
    assert complete.await_count <= model_gateway.TRANSLATION_SPLIT_DEPTH + 1


@pytest.mark.parametrize("rotation", [90, 180, 270])
def test_rotated_export_keeps_coordinates_formula_and_figures(tmp_path, rotation):
    import pymupdf
    from open_webui.utils.library.render import render_saved_translations

    source, mono, dual = [tmp_path / f"{name}.pdf" for name in ("original", "mono", "dual")]
    image = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 20), False)
    image.clear_with(60)
    figure_rect, vector_rect = pymupdf.Rect(40, 200, 120, 280), pymupdf.Rect(180, 200, 280, 280)
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=400, height=600)
        page.insert_text((40, 80), "The important equation E=mc2 stays valid.", fontsize=12)
        page.insert_image(figure_rect, pixmap=image)
        page.draw_rect(vector_rect, color=(1, 0, 0), fill=(0, 0.8, 0.1))
        page.set_rotation(rotation)
        pdf.save(source)
    source_bytes = source.read_bytes()
    parsed = parse.parse_pdf(source, document_id="doc", user_id="owner")
    assert parsed["pages"][0]["rotation"] == rotation
    first = parsed["blocks"][0]
    with pymupdf.open(source) as pdf:
        pdf[0].set_rotation(0)
        formula_rect = pdf[0].search_for("E=mc2")[0]
        first["meta"]["formulas"] = [{"text": "E=mc2", "bbox": [formula_rect.x0 / 400,
            formula_rect.y0 / 600, formula_rect.x1 / 400, formula_rect.y1 / 600]}]
        original_figure = pdf[0].get_pixmap(clip=figure_rect).samples
        original_vector = pdf[0].get_pixmap(clip=vector_rect).samples
    first["bbox"][3] += 0.03
    result = render_saved_translations(source, [first], [{"block_id": first["id"],
        "source": first["text"], "translation": "Equation E=mc2."}], mono, dual)
    assert result["status"] == "ready"
    assert source.read_bytes() == source_bytes
    with pymupdf.open(mono) as pdf:
        page = pdf[0]
        assert page.rotation == rotation
        translated_rect = page.search_for("Equation")[0]
        block_rect = pymupdf.Rect(first["bbox"][0] * 400, first["bbox"][1] * 600,
                                  first["bbox"][2] * 400, first["bbox"][3] * 600)
        assert (translated_rect & block_rect).get_area() / translated_rect.get_area() > 0.99
        assert len(page.get_images()) == 2  # original figure + exact formula crop
        page.set_rotation(0)
        assert page.get_pixmap(clip=figure_rect).samples == original_figure
        assert page.get_pixmap(clip=vector_rect).samples == original_vector
    with pymupdf.open(dual) as pdf:
        assert [page.rotation for page in pdf] == [rotation, rotation]
        assert "The important equation" in pdf[0].get_text()
        assert "Equation" in pdf[1].get_text()


def test_export_does_not_paint_over_text_on_a_figure(tmp_path):
    import pymupdf
    from open_webui.utils.library.render import render_saved_translations

    source, mono, dual = [tmp_path / f"{name}.pdf" for name in ("original", "mono", "dual")]
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=400, height=600)
        page.draw_rect(pymupdf.Rect(20, 40, 300, 140), fill=(0.2, 0.5, 0.8))
        page.insert_text((40, 80), "Figure annotation.")
        pdf.save(source)
    parsed = parse.parse_pdf(source, document_id="doc", user_id="owner")
    first = parsed["blocks"][0]
    result = render_saved_translations(source, [first], [{"block_id": first["id"],
        "source": first["text"], "translation": "Translated annotation."}], mono, dual)
    assert result["status"] == "ready"
    assert result["continued_block_ids"] == [first["id"]]
    assert result["unrendered"] == []
    with pymupdf.open(source) as original, pymupdf.open(mono) as output:
        assert original[0].get_pixmap().samples == output[0].get_pixmap().samples
        assert "Translated annotation." in output[1].get_text()


@pytest.mark.parametrize("language,label", [("en", "Source page 1"), ("zh-CN", "译文续页")])
def test_export_groups_continuations_with_page_label_and_footnotes_last(tmp_path, language, label):
    import pymupdf
    from open_webui.utils.library.render import render_saved_translations

    source, mono, dual = [tmp_path / f"{name}.pdf" for name in ("original", "mono", "dual")]
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=400, height=600)
        page.draw_rect(pymupdf.Rect(20, 40, 380, 580), fill=(0.2, 0.5, 0.8))
        pdf.save(source)
    blocks = [block("footer", "Footer.", block_index=0, kind="footnote", bbox=[0.1, 0.88, 0.8, 0.92]),
              block("caption", "Caption.", block_index=1, kind="caption", bbox=[0.5, 0.7, 0.8, 0.75])]
    translations = [{"block_id": item["id"], "source": item["text"],
                     "translation": "Translated " + item["text"], "target_language": language} for item in blocks]
    result = render_saved_translations(source, blocks, translations, mono, dual)
    assert result["continued_block_ids"] == ["caption", "footer"]
    with pymupdf.open(source) as original, pymupdf.open(mono) as output:
        assert len(output) == 2
        assert original[0].get_pixmap().samples == output[0].get_pixmap().samples
        text = output[1].get_text()
        assert label in text.replace(" ", "") if language.startswith("zh") else label in text
        assert text.index("Translated Caption.") < text.index("Translated Footer.")


def test_table_cells_preserve_cjk_adjacent_numbers_grid_and_wrapped_text():
    source = block(kind='table', text=(
        '| 项目 | 说明 | 金额 |\n| --- | --- | --- |\n'
        '| 建站 | 12页×600元/页 | 7200 |\n| 服务 | 套餐含2026年维护<br>覆盖率99.5% | 19,400 |\n'
        '| 合计 | | 26600 |'))
    async def complete(model, system, prompt):
        payload = json.loads(prompt)
        cells = payload['cells']
        assert '1:2' not in cells and '3:1' not in cells
        assert '12' not in cells['1:1'] and '600' not in cells['1:1']
        return {'text': json.dumps({'cells': {
            **cells, '0:0': 'Item', '0:1': 'Description', '0:2': 'Amount',
            '1:0': 'Website', '1:1': cells['1:1'].replace('页', 'pages').replace('元', 'CNY'),
            '2:0': 'Service', '2:1': cells['2:1'].replace('<br>', '\n'), '3:0': 'Total',
        }}), 'usage': {'total_tokens': 45}}
    result = asyncio.run(model_gateway.translate_block(source, model_id='text', target_language='en', glossary={}, complete=complete))
    rows = model_gateway.table_rows(result['translation'])
    assert len(rows) == 4 and all(len(row) == 3 for row in rows)
    assert rows[1] == ['Website', '12pages×600CNY/pages', '7200']
    assert rows[-1] == ['Total', '', '26600']
    assert '2026' in rows[2][1] and '99.5%' in rows[2][1]
    assert result['receipt']['usage']['total_tokens'] == 45


def test_table_rejects_missing_or_changed_placeholders_without_paid_retry():
    source = block(kind='table', text='| Label | Detail |\n| --- | --- |\n| Sample | 12页×600元/页 |')
    for replacement in ('12 pages at 601 CNY per page', '⟪value:1:1:0⟫ pages', '⟪value:1:1:0⟫ pages ⟪value:1:1:1⟫ CNY plus 5'):
        complete = AsyncMock(return_value={'text': json.dumps({'cells': {
            '0:0': 'Label', '0:1': 'Detail', '1:0': 'Sample', '1:1': replacement}})})
        with pytest.raises(ValueError, match='translation_table_values_changed'):
            asyncio.run(model_gateway.translate_block(source, model_id='text', target_language='en', glossary={}, complete=complete))
        assert complete.await_count == 1


def test_translation_keeps_every_table_row_across_batches(monkeypatch):
    monkeypatch.setattr(model_gateway, "TRANSLATION_SEGMENT_TOKENS", 80)
    original_rows = [["Label", "Detail"], *[[f"Sample {index}", f"Recorded measurement {index * 2} µm"] for index in range(1, 15)]]
    source = block(kind="table", text="\n".join("| " + " | ".join(row) + " |" for row in original_rows))
    received = []

    async def complete(_model, _system, prompt):
        data = json.loads(prompt)
        keys = {int(key.split(":")[0]) for key in data["cells"]}
        assert len(data["row_context"]) == len(keys | {0})
        received.extend(keys)
        cells = {key: value.replace("Sample", "样品").replace("Recorded measurement", "测量记录")
                 for key, value in data["cells"].items()}
        return {"text": json.dumps({"cells": cells})}

    result = asyncio.run(model_gateway.translate_block(source, model_id="text", target_language="zh-CN", glossary={}, complete=complete))
    assert sorted(received) == list(range(len(original_rows)))
    assert model_gateway.table_rows(result["translation"]) == [
        [label.replace("Sample", "样品"), value.replace("Recorded measurement", "测量记录")]
        for label, value in original_rows]


def test_table_preserves_empty_cells_pipes_and_has_no_call_for_numeric_grid():
    assert model_gateway.table_rows('| | A \\| B | |\n| --- | --- | --- |\n| 2 | | 3 |') == [['', 'A | B', ''], ['2', '', '3']]
    complete = AsyncMock()
    source = block(kind='table', text='| 1 | 2 |\n| --- | --- |\n| 7200 | 26,600 |')
    value = asyncio.run(model_gateway.translate_block(source, model_id='text', target_language='en', glossary={}, complete=complete))
    assert model_gateway.table_rows(value['translation']) == [['1', '2'], ['7200', '26,600']]
    complete.assert_not_called()


def test_graph_merges_repeated_entity_names_so_their_relations_survive():
    b1, b2 = block(), block("b2", "Alpha  improves recall on DatasetBeta.")
    payload = graph_payload()
    payload["entities"].append({"name": "alpha", "type": "concept", "block_ids": ["b2"]})
    payload["relations"].append({"source": "ALPHA", "target": "DatasetBeta", "predicate": " Uses ",
                                 "evidence": [{"block_id": "b2", "quote": "Alpha  improves recall on DatasetBeta"}]})
    graph = graph_index.validate_graph(payload, [b1, b2], user_id="owner", document_id="doc", parse_version="v1")
    alpha = next(entity for entity in graph["entities"] if entity["label"] == "Alpha")
    assert len(graph["entities"]) == 2 and alpha["type"] == "method" and alpha["block_ids"] == ["b1", "b2"]
    [relation] = graph["relations"]
    assert [proof["block_id"] for proof in relation["evidence"]] == ["b1", "b2"]


def test_retrieval_refills_the_per_paper_cap_and_centers_long_excerpts():
    blocks = [block(f"a{i}", f"Alpha result number {i} on DatasetBeta.", document_id="doc-a") for i in range(6)]
    blocks.append(block("b0", "Alpha and DatasetBeta are named once in a much longer note about other topics.", document_id="doc-b"))
    found = search.search_library("Alpha DatasetBeta", blocks, user_id="owner", limit=6)["results"]
    assert len(found) == 6 and {item["document_id"] for item in found} == {"doc-a", "doc-b"}
    assert all(0 < item["score"] <= 1 for item in found)
    long_text = "Background sentence. " * 200 + "The Koopman embedding reaches 0.91 accuracy." + " Tail." * 600
    [hit] = search.search_library("Koopman embedding", [block(text=long_text)], user_id="owner")["results"]
    assert hit["text"].startswith("…") and hit["text"].endswith("…")
    assert "Koopman embedding reaches 0.91" in hit["text"] and len(hit["text"]) <= search.EXCERPT_CHARS + 2



def test_search_terms_match_typographic_hyphens_from_pdf_text():
    from open_webui.utils.library.service import like_patterns

    assert like_patterns("cell") == ["%cell%"]
    assert "%x‑光%" in like_patterns("x-光") and "%x-光%" in like_patterns("x‑光")
    assert like_patterns("50%_a-b")[0] == "%50\\%\\_a-b%"
