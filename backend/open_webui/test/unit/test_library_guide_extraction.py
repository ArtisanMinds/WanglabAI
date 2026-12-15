"""Page-image extraction keeps reading order, bilingual pairs and original PDF evidence."""

import asyncio
import base64
import json
from copy import deepcopy

import pymupdf
import pytest

from open_webui.utils.library import guide, layout
from open_webui.utils.library.model_gateway import OutputTruncated, cache_key


def region(kind, text, bbox, **extra):
    return {"kind": kind, "text": text, "translation": f"译文：{text}" if text else "", "bbox": bbox, **extra}


def test_page_rejects_introduced_replacement_characters():
    source = {"regions": [region("paragraph", "learning curve", [50, 50, 950, 100],
                                 language="en", translation="���习曲线")]}
    with pytest.raises(ValueError, match="invalid_translation"):
        guide.page_regions(source, [0, 0, 1, 1], require_translation=True, target_language="zh-CN")


def test_same_language_regions_preserve_source_while_mixed_language_abstract_still_translates():
    source = {"regions": [
        region("heading", "磁吸附爬壁机器人研究进展", [50, 50, 950, 100], language="zh", translation=""),
        region("paragraph", "这是论文原文，不应重新改写。", [50, 110, 950, 200], language="zh-CN", translation="错误改写"),
        region("paragraph", "This review covers climbing robots.", [50, 210, 950, 300], language="en", translation="本综述涵盖爬壁机器人。"),
    ]}
    regions = guide.page_regions(source, [0, 0, 1, 1], require_translation=True, target_language="zh-CN")
    assert [(r["language"], r["translation"]) for r in regions] == [
        ("zh", ""), ("zh-CN", ""), ("en", "本综述涵盖爬壁机器人。")]
    blocks = guide.recognized({"id": "doc", "user_id": "owner", "sha256": "hash"},
                              {0: {"regions": regions}}, "vision")["blocks"]
    assert [block["meta"]["language"] for block in blocks] == ["zh", "zh-CN", "en"]
    source["regions"][-1]["translation"] = ""
    with pytest.raises(ValueError, match="guide_translation_missing"):
        guide.page_regions(source, [0, 0, 1, 1], require_translation=True, target_language="zh-CN")
    source["regions"][-1].pop("language")
    with pytest.raises(ValueError, match="guide_translation_missing"):
        guide.page_regions(source, [0, 0, 1, 1], require_translation=True, target_language="zh-CN")


def test_two_column_body_is_continuous_while_publication_and_affiliation_notes_are_metadata():
    source = {"regions": [
        region("heading", "Paper title", [70, 30, 930, 90]),
        region("paragraph", "Left introduction", [70, 140, 480, 310]),
        region("paragraph", "Right continuation", [520, 140, 930, 510]),
        region("paragraph", "Left explanation", [70, 380, 480, 640]),
        # A short paragraph at the bottom of the LEFT column must still precede the right.
        region("paragraph", "Left conclusion", [70, 900, 480, 950]),
        region("paragraph", "Right results", [520, 550, 930, 940]),
        # This note spans the page and overlaps the body vertically: it is not a column cut.
        region("footnote", "A. Author is with the Department of Robotics, Example University.", [70, 700, 930, 850]),
        region("paragraph", "Manuscript received June 1, 2025; revised July 2, 2025.", [70, 650, 930, 690]),
        region("footnote", "A scientific qualification about the experiment.", [520, 960, 930, 990]),
        # Models sometimes append equations after all paragraphs.
        region("formula", r"x = Ay \tag{1}", [90, 320, 470, 365], label="(1)"),
    ]}
    regions = guide.page_regions(source, [0, 0, 1, 1])
    body = guide.text_regions(regions)
    assert [item["text"] for item in body] == [
        "Paper title", "Left introduction", r"x = Ay \tag{1}", "Left explanation", "Left conclusion",
        "Right continuation", "Right results", "A scientific qualification about the experiment.",
    ]
    notes = [item for item in regions if item.get("role") == "metadata"]
    assert {item["metadata_type"] for item in notes} == {"affiliations", "publication"}
    assert all(item["translation"] == "" for item in notes)
    assert next(item for item in body if item["text"] == "Left explanation")["bbox"] == [.07, .38, .48, .64]


def test_crop_coordinates_and_missing_boxes_are_distinguished_without_losing_bilingual_association():
    regions = guide.page_regions({"regions": [
        region("paragraph", "A small source paragraph", [120, 250, 900, 280]),
        {"kind": "paragraph", "text": "No position supplied", "translation": "未提供位置"},
    ]}, [.5, .1, 1, .9])
    assert regions[0]["bbox"] == [.56, .3, .95, .324]
    assert regions[0]["bbox_source"] == "model"
    assert regions[1]["bbox"] == [.5, .1, 1, .9] and regions[1]["bbox_source"] == "page"
    assert [item["translation"] for item in regions] == ["译文：A small source paragraph", "未提供位置"]
    assert "_position" not in regions[0]


@pytest.mark.parametrize("legacy_split", [False, True], ids=["tiled-page", "legacy-page-split"])
@pytest.mark.parametrize("failure", ["truncated", "timeout"])
def test_only_truncated_crop_is_subdivided_and_replayed_after_interruption(monkeypatch, legacy_split, failure):
    page = {"page_index": 0, "width": 1400, "height": 700}
    left, right = ([[0, 0, .53, 1], [.47, 0, 1, 1]] if legacy_split else layout.page_crops(page))
    x = right[0]
    top, bottom = [x, 0, 1, .53], [x, .47, 1, 1]
    middle, end = [x, .47, 1, .7509], [x, .7191, 1, 1]
    steps = {"split": {"bounds": [left, right]}} if legacy_split else {}
    renders, requests = [], []

    def render(_path, _index, bounds):
        renders.append(bounds)
        return {"image": json.dumps(bounds)}

    async def load_step(key):
        return steps.get(key)

    async def save_step(key, value):
        steps[key] = value

    async def complete(_model, _system, _payload, *, images):
        bounds = json.loads(images[0])
        requests.append(bounds)
        if bounds in [right, bottom]:
            if failure == "timeout":
                raise TimeoutError
            raise OutputTruncated({"total_cost": .01, "prompt_tokens": 7, "completion_tokens": 3})
        if bounds == end and requests.count(end) == 1:
            raise ConnectionError
        name = {tuple(left): "Left", tuple(top): "Right top", tuple(middle): "Right middle", tuple(end): "Right end"}
        payload = {"regions": [region("paragraph", name[tuple(bounds)], [100, 100, 900, 900])]}
        return {"text": json.dumps(payload), "usage": {"total_cost": .01, "prompt_tokens": 7, "completion_tokens": 3}}

    monkeypatch.setattr(layout, "vision_crop", render)
    monkeypatch.setattr(guide, "calibrate_page_regions", lambda _path, _page, regions: regions)
    options = dict(model_id="test", system="test", complete=complete, load_step=load_step, save_step=save_step)
    with pytest.raises(ConnectionError):
        asyncio.run(guide.read_page("x.pdf", page, **options))
    assert requests == [left, right, top, bottom, middle, end]
    assert steps[cache_key("crop", right)] == {"bounds": [top, bottom]}
    assert steps[cache_key("crop", bottom)] == {"bounds": [middle, end]}

    completed = asyncio.run(guide.read_page("x.pdf", page, **options))
    assert requests == renders == [left, right, top, bottom, middle, end, end]
    assert completed["cost"] == .01 and completed["tokens"] == 10
    assert [item["text"] for item in completed["regions"]] == ["Left", "Right top", "Right middle", "Right end"]
    replayed = asyncio.run(guide.read_page("x.pdf", page, **options))
    assert len(requests) == len(renders) == 7
    assert replayed == {**completed, "cost": 0, "tokens": 0}


@pytest.mark.parametrize("spanning", ["third-column", "wide-heading"])
def test_truncated_multicolumn_page_keeps_text_across_the_middle(tmp_path, monkeypatch, spanning):
    import pymupdf

    path = tmp_path / "columns.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=600, height=800)
        for x in [40, 410]:
            for y in [160, 220]:
                page.insert_text((x, y), "A complete column line.", fontsize=10)
        if spanning == "third-column":
            page.insert_text((230, 160), "Middle column must stay complete.", fontsize=10)
        else:
            page.insert_text((40, 70), "A heading extending across the middle of the research page", fontsize=16)
        pdf.save(path)
    assert not guide.pdf_two_columns(path, 0)
    requests = []

    async def complete(_model, _system, _payload, *, images):
        bounds = json.loads(images[0])
        requests.append(bounds)
        if len(requests) == 1:
            raise OutputTruncated({})
        return {"text": json.dumps({"regions": [region("paragraph", "Complete passage", [100, 100, 900, 900])]})}

    monkeypatch.setattr(layout, "vision_crop", lambda _path, _index, bounds: {"image": json.dumps(bounds)})
    monkeypatch.setattr(guide, "calibrate_page_regions", lambda _path, _page, regions: regions)
    asyncio.run(guide.read_page(path, {"page_index": 0, "width": 600, "height": 800},
                               model_id="test", system="test", complete=complete))
    assert requests == [[0, 0, 1, 1], [0, 0, 1, .53], [0, .47, 1, 1]]


@pytest.mark.parametrize("failure", [OutputTruncated({}), TimeoutError()])
def test_repeatedly_truncated_crop_stops_at_depth_limit(monkeypatch, failure):
    page = {"page_index": 0, "width": 612, "height": 792}
    requests = []

    async def complete(_model, _system, _payload, *, images):
        requests.append(json.loads(images[0]))
        raise failure

    monkeypatch.setattr(layout, "vision_crop", lambda _path, _index, bounds: {"image": json.dumps(bounds)})
    monkeypatch.setattr(guide, "pdf_two_columns", lambda _path, _index: False)
    with pytest.raises(type(failure)):
        asyncio.run(guide.read_page("x.pdf", page, model_id="test", system="test", complete=complete))
    # Halves run together and each finishes its own paid call; the split never goes deeper.
    heights = {round(bounds[3] - bounds[1], 6) for bounds in requests}
    assert heights == {1, .53, .2809, .148877} and len(requests) == 15
    assert [bounds[3] for bounds in requests[:2]] == [1, .53]


def test_split_crop_halves_run_together_and_keep_their_order(monkeypatch):
    page = {"page_index": 0, "width": 612, "height": 792}
    started, release = [], asyncio.Event()

    async def complete(_model, _system, _payload, *, images):
        bounds = json.loads(images[0])
        if bounds == [0, 0, 1, 1]:
            raise OutputTruncated({})
        started.append(bounds)
        if len(started) == 2:
            release.set()
        await asyncio.wait_for(release.wait(), 1)
        if bounds[1] == 0:
            # The first half answers last; its regions still come first for the overlap merge.
            await asyncio.sleep(.01)
        text = "Upper passage" if bounds[1] == 0 else "Lower passage"
        return {"text": json.dumps({"regions": [region("paragraph", text, [100, 100, 900, 900])]})}

    monkeypatch.setattr(layout, "vision_crop", lambda _path, _index, bounds: {"image": json.dumps(bounds)})
    monkeypatch.setattr(guide, "pdf_two_columns", lambda _path, _index: False)
    monkeypatch.setattr(guide, "calibrate_page_regions", lambda _path, _page, regions: regions)
    read = asyncio.run(guide.read_page("x.pdf", page, model_id="test", system="test", complete=complete))
    assert started == [[0, 0, 1, .53], [0, .47, 1, 1]]
    assert [item["text"] for item in read["regions"]] == ["Upper passage", "Lower passage"]


def test_overlap_merge_never_drops_the_second_translation_or_merges_different_figure_labels():
    first = {"kind": "paragraph", "text": "First clause. Overlapping evidence sentence.",
             "translation": "第一句。重叠的证据句。", "bbox": [0, 0, .4, .55]}
    last = {"kind": "paragraph", "text": "Overlapping evidence sentence. Last clause.",
            "translation": "重复证据采用另一种措辞。最后一句。", "bbox": [0, .5, .4, 1]}
    pairs = layout.merge_crop_regions([first, last], ordered=False)
    assert [(item["text"], item["translation"]) for item in pairs] == [
        (first["text"], first["translation"]), (last["text"], last["translation"])]
    last["translation"] = "重叠的证据句。最后一句。"
    merged = layout.merge_crop_regions([deepcopy(first), last], ordered=False)
    assert len(merged) == 1
    assert merged[0]["text"] == "First clause. Overlapping evidence sentence. Last clause."
    assert merged[0]["translation"] == "第一句。重叠的证据句。最后一句。"
    assert len(layout.merge_crop_regions([
        {"kind": "figure", "text": "", "label": "Fig. 1", "bbox": [.1, .1, .8, .6]},
        {"kind": "figure", "text": "", "label": "Fig. 2", "bbox": [.11, .1, .81, .6]},
    ])) == 2


def test_materials_use_the_same_pages_caption_and_keep_formula_algorithm_and_region_links():
    pages = {}
    for index in (0, 1):
        pages[index] = {"regions": guide.page_regions({"regions": [
            region("heading", f"Heading {index}", [60, 10, 940, 60]),
            region("figure", "", [60, 100, 480, 360], label="Fig. 1"),
            region("caption", f"Fig. 1. Page {index + 1} apparatus.", [60, 370, 480, 410], label="Figure 1"),
            region("table", "| Method | Value |\n|---|---|\n| A | 1.25 |", [520, 100, 940, 300], label="Table I"),
            region("caption", f"Table I. Page {index + 1} results.", [520, 70, 940, 95], label="Table I"),
            region("formula", r"\sum_{i=1}^{n} x_i = y \tag{2}", [60, 450, 480, 510], label="(2)"),
            region("pseudocode", "```\n1: for t = 1 to T\n2:   update(x)\n```", [520, 450, 940, 650], label="Algorithm 1"),
            region("caption", "Algorithm 1. Estimation.", [520, 420, 940, 445], label="Algorithm 1"),
        ]}, [0, 0, 1, 1])}
    items = guide.materials(pages)
    figures = [item for item in items if item["kind"] == "figure"]
    assert [item["caption"] for item in figures] == ["Fig. 1. Page 1 apparatus.", "Fig. 1. Page 2 apparatus."]
    assert figures[0]["caption_bbox"] == [.06, .37, .48, .41]
    assert figures[0]["caption_translation"] == "译文：Fig. 1. Page 1 apparatus."
    assert figures[0]["bbox"] == [.06, .1, .48, .36]
    formulas = [item for item in items if item["kind"] == "formula"]
    assert formulas[0]["text"] == formulas[0]["translation"] == r"\sum_{i=1}^{n} x_i = y \tag{2}"
    assert any(item["kind"] == "algorithm" for item in items)
    recognized = guide.recognized({"id": "doc", "user_id": "owner"}, pages, "test-vision")
    caption = next(block for block in recognized["blocks"] if block["text"] == figures[0]["caption"])
    assert caption["meta"]["region_id"] == figures[0]["caption_region_id"]
    assert caption["meta"]["material_region_ids"] == [figures[0]["region_id"]]
    assert caption["bbox"] == figures[0]["caption_bbox"]
    assert figures[0]["heading_id"].startswith("page-1-region-")
    assert recognized["pages"][0]["regions"][0]["region_id"].startswith("page-1-region-")


def test_evidence_ids_survive_translation_changes_and_metadata_stays_available_to_cataloguing():
    regions = guide.page_regions({"regions": [
        region("paragraph", "The method reduces error by 12%.", [60, 200, 480, 300]),
        region("metadata", "*Corresponding author: A. Author.", [60, 800, 480, 850], metadata_type="correspondence"),
    ]}, [0, 0, 1, 1])
    pages = {2: {"regions": regions}}
    first = guide.recognized({"id": "doc", "user_id": "owner"}, pages, "test-vision")
    assert len(first["blocks"]) == 1
    assert first["pages"][0]["metadata_regions"][0]["text"] == "*Corresponding author: A. Author."
    text = guide.paper_text(pages)
    assert f"region_id={first['blocks'][0]['meta']['region_id']}" in text
    assert "role=metadata; metadata_type=correspondence" in text
    assert "*Corresponding author: A. Author." in text and "page_index=2" in text
    regions[0]["translation"] = "该方法将误差降低 12%。"
    second = guide.recognized({"id": "another-doc", "user_id": "other-owner"}, pages, "test-vision")
    assert second["blocks"][0]["meta"]["region_id"] == first["blocks"][0]["meta"]["region_id"]
    assert first["blocks"][0]["id"] != second["blocks"][0]["id"]


def test_unlabelled_material_does_not_take_a_nearby_caption_of_another_kind():
    regions = guide.page_regions({"regions": [
        region("figure", "", [60, 100, 480, 360]),
        region("caption", "TABLE I. Results.", [60, 370, 480, 410], label="Table I"),
        region("caption", "Fig. 1. Apparatus.", [60, 420, 480, 455], label="Fig. 1"),
    ]}, [0, 0, 1, 1])
    material = guide.materials({0: {"regions": regions}})[0]
    assert material["caption"] == "Fig. 1. Apparatus."


def test_author_roles_use_printed_matching_symbols_and_validated_source_evidence_with_language_keywords():
    regions = guide.page_regions({"regions": [
        region("metadata", "A. Author1,+, B. Author2,*, Last Author2", [60, 100, 940, 140], metadata_type="authors"),
        region("metadata", "+These authors contributed equally. *Corresponding author: B. Author.",
               [60, 800, 940, 900], metadata_type="contribution"),
    ]}, [0, 0, 1, 1])
    anchored = guide._anchor_regions(regions, 0)
    statement = next(item for item in anchored if item["metadata_type"] == "contribution")
    evidence = {"page_index": 0, "region_id": statement["region_id"], "text": statement["text"]}
    value = {"authors": [
        {"id": "author-a", "name": "A. Author", "markers": ["+"], "co_first": True, "corresponding": False,
         "affiliation": ["aff-1"], "affiliation_ids": ["aff-1"], "evidence": [{**evidence, "role": "co_first"}]},
        {"id": "author-b", "name": "B. Author", "markers": ["*"], "corresponding": True,
         "email": "b@example.edu", "evidence": [{**evidence, "role": "corresponding"}]},
        {"name": "Last Author", "markers": ["*"], "co_first": True, "corresponding": True},
        {"name": "Invented Author", "co_first": True,
         "evidence": [{**evidence, "text": "Invented Author contributed equally."}]},
    ], "affiliations": [{"id": "aff-1", "name": "Example Institute", "markers": ["1"], "evidence": [evidence]}],
        "keywords_en": ["shape estimation", "continuum robot"], "keywords_zh": ["形状估计", "连续体机器人"],
        "graph": {"entities": [], "relations": []}}
    record = guide.paper_record(value, pages={0: {"regions": regions}})
    authors = record["bib"]["authors"]
    assert authors[0]["co_first"] and authors[0]["markers"] == ["+"]
    assert authors[1]["corresponding"] and authors[1]["email"] == "b@example.edu"
    assert not authors[2]["co_first"] and not authors[2]["corresponding"]
    assert not authors[3]["co_first"] and "evidence" not in authors[3]
    assert record["bib"]["affiliations"][0]["id"] == authors[0]["affiliation_ids"][0]
    assert authors[0]["affiliation"] == ["Example Institute"]
    assert record["bib"]["keywords_en"] == ["shape estimation", "continuum robot"]
    assert record["bib"]["keywords_zh"] == ["形状估计", "连续体机器人"]
    assert record["graph"] == {"entities": [], "relations": []}


def test_envelope_marks_corresponding_authors_in_bylines_and_email_notes():
    byline, note = "Li Zhang2,✉ and Ben Wang1,✉", "✉e-mail: benwang@szu.edu.cn; lizhang@cuhk.edu.hk"
    regions = guide.page_regions({"regions": [
        region("metadata", byline, [60, 100, 940, 140], metadata_type="authors"),
        region("metadata", note, [60, 900, 940, 940], metadata_type="correspondence"),
    ]}, [0, 0, 1, 1])
    byline_id, note_id = (item["region_id"] for item in guide._anchor_regions(regions, 0))
    record = guide.paper_record({"authors": [
        {"name": "Li Zhang", "markers": ["2", "✉"], "corresponding": True,
         "evidence": [{"page_index": 0, "region_id": byline_id, "text": "Li Zhang2,✉", "role": "corresponding"}]},
        {"name": "Ben Wang", "markers": ["1", "✉"], "email": "benwang@szu.edu.cn", "corresponding": True,
         "evidence": [{"page_index": 0, "region_id": note_id, "text": note, "role": "corresponding"}]},
        # An envelope beside another author's e-mail is no evidence for this one.
        {"name": "Tiantian Xu", "markers": ["3", "✉"], "corresponding": True,
         "evidence": [{"page_index": 0, "region_id": byline_id, "text": "Li Zhang2,✉", "role": "corresponding"},
                      {"page_index": 0, "region_id": note_id, "text": note, "role": "corresponding"}]},
    ]}, pages={0: {"regions": regions}})
    assert [author["corresponding"] for author in record["bib"]["authors"]] == [True, True, False]


def test_author_role_legend_binds_printed_markers_and_keeps_multiple_named_authors():
    texts = (
        ("authors", "Marta Blake^{1,†}, Rowan Vega^{b,†}, J. K. Wu^{2}, Jo Chen^{a,2}"),
        ("contribution", "†These authors contributed equally in 2024."),
        ("correspondence", "Correspondence: J. K. Wu (wu@example.org) and Jo Chen (chen@example.org)."),
    )
    regions = guide.page_regions({"regions": [
        region("metadata", text, [60, 100 + index * 100, 940, 140 + index * 100], metadata_type=kind)
        for index, (kind, text) in enumerate(texts)
    ]}, [0, 0, 1, 1])
    quotes = {r["metadata_type"]: {"page_index": 0, "region_id": r["region_id"], "text": r["text"]}
              for r in guide._anchor_regions(regions, 0)}
    authors = [{"name": name, "markers": markers, "email": email, "co_first": True, "corresponding": True,
                "evidence": [{**quotes["contribution"], "role": "co_first"},
                             {**quotes["correspondence"], "role": "corresponding"}]}
               for name, markers, email in (("Marta Blake", ["1", "†"], "wu@example.org"),
                                            ("Rowan Vega", ["b", "†"], ""),
                                            ("J. K. Wu", ["2"], ""), ("Jo Chen", ["a", "2"], ""))]
    record = guide.paper_record({"authors": authors}, pages={0: {"regions": regions}})
    assert [(a["co_first"], a["corresponding"]) for a in record["bib"]["authors"]] == [
        (True, False), (True, False), (False, True), (False, True),
    ]


@pytest.mark.parametrize(("byline", "note", "expected"), [
    ("Ava Moore, Sam Vega*", "E-mail: sam@example.org", [False, True]),
    ("Ava Moore*, Sam Vega*", "E-mail: sam@example.org", [False, False]),
    ("Ava Moore, Sam Vega*", "E-mail: ava@example.org, sam@example.org", [False, False]),
])
def test_starred_author_and_contact_note(byline, note, expected):
    regions = guide.page_regions({"regions": [
        region("metadata", byline, [60, 100, 940, 140], metadata_type="authors"),
        region("metadata", note, [60, 900, 940, 940], metadata_type="correspondence"),
    ]}, [0, 0, 1, 1])
    contact = next(r for r in guide._anchor_regions(regions, 0) if r["metadata_type"] == "correspondence")
    authors = [{"name": name, "email": "sam@example.org", "corresponding": True, "evidence": [
        {"page_index": 0, "region_id": contact["region_id"], "text": note, "role": "corresponding"}]}
        for name in ("Ava Moore", "Sam Vega")]
    record = guide.paper_record({"authors": authors}, pages={0: {"regions": regions}})
    assert [a["corresponding"] for a in record["bib"]["authors"]] == expected


def test_numeric_role_marker_requires_a_printed_legend():
    regions = guide.page_regions({"regions": [
        region("metadata", "王倩倩^{12}, 张三^{2}", [60, 100, 940, 140], metadata_type="authors"),
        region("metadata", "12. 同等贡献", [60, 200, 940, 240], metadata_type="contribution"),
    ]}, [0, 0, 1, 1])
    legend = next(r for r in guide._anchor_regions(regions, 0) if r["metadata_type"] == "contribution")
    authors = [{"name": name, "co_first": True, "evidence": [
        {"page_index": 0, "region_id": legend["region_id"], "text": legend["text"], "role": "co_first"}]}
        for name in ("王倩倩", "张三")]
    record = guide.paper_record({"authors": authors}, pages={0: {"regions": regions}})
    assert [author["co_first"] for author in record["bib"]["authors"]] == [True, False]


@pytest.mark.parametrize(("byline", "note", "role", "authors", "expected"), [
    ("Li Zhang, Qianqian Wang, Tiantian Xu and Ada Moore",
     "This article was recommended by Associate Editor H. Han. (Corresponding authors: Li Zhang; Qianqian Wang; Tiantian Xu.)",
     "corresponding", ["Li Zhang", "Qianqian Wang", "Tiantian Xu", "Ada Moore"], [True, True, True, False]),
    ("Ada Moore 1,*\nand Jules Vega 2,*", "*\nCorrespondence: ada@example.org; jules@example.org", "corresponding",
     ["Ada Moore", "Jules Vega"], [True, True]),
    ("Ada Moore 1,* and Jules Vega 2,*",
     "1 Department of Robotics, Example University\n2 Department of Engineering, Example University\n"
     "*\nCorrespondence: ada@example.org; jules@example.org", "corresponding",
     ["Ada Moore", "Jules Vega"], [True, True]),
    ("Ada Moore, Jules Vega1", "1Corresponding author.", "corresponding", ["Ada Moore", "Jules Vega"], [False, True]),
    ("Ada Moore,‡ Jules Vega,‡ Li Song", "Author Contributions\n‡Ada Moore and Jules Vega contributed\nequally to this work.",
     "co_first", ["Ada Moore", "Jules Vega", "Li Song"], [True, True, False]),
    ("Ada Moore1,∗, Jules Vega2,∗ and Li Song1", "∗Authors to whom any correspondence should be addressed.",
     "corresponding", ["Ada Moore", "Jules Vega", "Li Song"], [True, True, False]),
    ("Ada Moore1, Jules Vega2", "1 Department of Engineering, Example University", "corresponding",
     ["Ada Moore", "Jules Vega"], [False, False]),
    ("Ada Moore*, Jules Vega*", "E-mail: ada@example.org; jules@example.org", "corresponding",
     ["Ada Moore", "Jules Vega"], [False, False]),
    ("Ada Moore*, Ada Moore and Jules Vega", "*Correspondence: ada@example.org", "corresponding",
     ["Ada Moore", "Jules Vega"], [False, False]),
    ("Ada Moore and Jules Vega", "Ada Moore did not contribute equally to this work.", "co_first",
     ["Ada Moore", "Jules Vega"], [False, False]),
])
def test_printed_byline_roles_survive_missing_synthesis_flags(byline, note, role, authors, expected):
    body = guide.page_regions({"regions": [region("metadata", byline, [60, 100, 940, 140], metadata_type="authors")]},
                              [0, 0, 1, 1])
    notes = guide.page_regions({"regions": [region("footnote", note, [60, 900, 940, 940])]}, [0, 0, 1, 1])
    result = guide.paper_record({"authors": [{"name": name} for name in authors]},
                               pages={0: {"regions": body}, 4: {"regions": notes}})
    assert [author[role] for author in result["bib"]["authors"]] == expected
    for author in result["bib"]["authors"]:
        if author[role]:
            proof, = author["evidence"]
            assert proof["page_index"] == 4 and proof["role"] == role and proof["text"] in note


def test_author_roles_from_split_correspondence_and_native_footnote_symbols():
    first = guide.page_regions({"regions": [
        region("metadata", "Ada Moore,‡ Jules Vega,‡ Li Song,* and Lee Chen*", [60, 100, 940, 140],
               metadata_type="authors"),
    ]}, [0, 0, 1, 1])
    notes = guide.page_regions({"regions": [
        region("heading", "Corresponding Authors", [515, 500, 690, 520]),
        region("metadata", "Li Song – Example University; Email: li@example.org", [530, 525, 925, 575],
               metadata_type="correspondence"),
        region("metadata", "Lee Chen – Example University; Email: lee@example.org", [530, 580, 925, 630],
               metadata_type="correspondence"),
        region("heading", "Authors", [515, 640, 690, 660]),
        region("metadata", "Ada Moore – Example University", [530, 665, 925, 700], metadata_type="authors"),
        region("metadata", "Jules Vega – Example University", [530, 710, 925, 745], metadata_type="authors"),
        region("metadata", "Lee Chen – Example University; Email: lee@example.org", [530, 755, 925, 800],
               metadata_type="correspondence"),
        region("metadata", "†A-da Moore and Ju-les Vega contributed equally to this work.", [60, 820, 450, 860],
               metadata_type="contribution"),
    ]}, [0, 0, 1, 1])
    contribution = next(item for item in notes if item.get("metadata_type") == "contribution")
    native = "‡A-da Moore and Ju-les Vega contributed\nequally to this work."
    contribution["source_lines"] = [{"text": text} for text in native.splitlines()]
    authors = [{"name": name} for name in ("Ada Moore", "Jules Vega", "Li Song", "Lee Chen")]
    bib = guide.paper_record({"authors": authors}, pages={0: {"regions": first}, 4: {"regions": notes}})["bib"]
    assert [(author["co_first"], author["corresponding"]) for author in bib["authors"]] == [
        (True, False), (True, False), (False, True), (False, True),
    ]
    assert bib["authors"][0]["evidence"][0]["text"] == native.rstrip(".")
    assert [entry["text"] for entry in bib["authors"][2]["evidence"]] == [
        "Corresponding Authors", "Li Song – Example University; Email: li@example.org",
    ]
    heading = next(item for item in notes if item["text"] == "Corresponding Authors")
    heading["text"] = "Author Information"
    bib = guide.paper_record({"authors": authors}, pages={0: {"regions": first}, 4: {"regions": notes}})["bib"]
    assert all(not author["corresponding"] for author in bib["authors"])


@pytest.mark.parametrize(("symbol", "printed", "recognized"), [
    ("1", "1Corresponding author.", "Corresponding author."),
    ("*", "∗Authors to whom any correspondence should be addressed.", "Authors to whom any correspondence should be addressed."),
    ("*", "Correspondence: ada@example.org", "* Correspondence: ada@example.org"),
])
def test_author_role_uses_printed_or_recognized_footnote_mark(symbol, printed, recognized):
    regions = guide.page_regions({"regions": [
        region("metadata", f"Ada Moore{symbol}, Jules Vega", [60, 100, 940, 140], metadata_type="authors"),
        region("footnote", recognized, [60, 900, 940, 940]),
    ]}, [0, 0, 1, 1])
    next(item for item in regions if item["kind"] == "footnote")["source_lines"] = [{"text": printed}]
    bib = guide.paper_record({"authors": [{"name": "Ada Moore"}, {"name": "Jules Vega"}]},
                             pages={0: {"regions": regions}})["bib"]
    assert [author["corresponding"] for author in bib["authors"]] == [True, False]


def test_funding_metadata_keeps_grants_and_recipient_with_exact_source_and_rejects_invented_evidence():
    statement = "Supported by Example Foundation under grant 123456789012345678901234 to A. Author."
    regions = guide.page_regions({"regions": [region("metadata", statement, [60, 800, 940, 900], metadata_type="funding")]}, [0, 0, 1, 1])
    anchored = guide._anchor_regions(regions, 0)
    evidence = {"page_index": 0, "region_id": anchored[0]["region_id"], "text": statement}
    record = guide.paper_record({"funding": [
        {"funder": "Example Foundation", "award_numbers": ["123456789012345678901234"], "recipient": "A. Author", "text": statement, "evidence": [evidence]},
        {"funder": "Imaginary Foundation", "evidence": [{**evidence, "text": "Invented grant"}]},
        {"funder": "No evidence"},
    ]}, pages={0: {"regions": regions}})
    assert len(record["bib"]["funding"]) == 1
    item = record["bib"]["funding"][0]
    assert item["award_numbers"] == ["123456789012345678901234"]
    assert item["funder"] == "Example Foundation" and item["recipient"] == "A. Author"
    assert item["evidence"] == [evidence]


def test_guide_canonicalizes_publication_metadata_and_requests_funding_in_source_order():
    record = guide.paper_record({"item_type": "journal_article", "month": "September"})
    assert record["bib"] == {"item_type": "journalArticle", "month": 9}
    assert "appear in the paper" in guide.prompt("paper", target_language="zh")
    assert "the supporting evidence in the same entry" in guide.prompt("paper", target_language="zh")


def test_article_type_uses_the_first_page_printed_header_and_not_reference_text():
    pages = {0: {"regions": [region("header", "B R I E F R E P O R T", [.1, .02, .8, .05]),
                              region("paragraph", "A review of earlier research.", [.1, .4, .8, .5])]},
             1: {"regions": [region("heading", "REVIEW", [.1, .02, .8, .05])]}}
    assert guide.paper_record({"article_type": "research"}, pages=pages)["bib"]["article_type"] == "report"
    assert guide.paper_record({}, pages=pages)["bib"]["article_type"] == "report"
    assert "article_type" not in guide.paper_record({}, pages={0: {"regions": [
        region("reference", "Review", [.1, .1, .8, .2]),
    ]}})["bib"]
    assert "article_type" in guide.PAPER_SECTIONS["paper_bibliography"]
    assert "Brief Report" in guide.prompt("paper_bibliography", target_language="zh")


def test_original_material_crop_uses_unrotated_cropbox_coordinates(tmp_path):
    path = tmp_path / "source.pdf"
    pdf = pymupdf.open()
    page = pdf.new_page(width=400, height=500)
    page.draw_rect(pymupdf.Rect(100, 125, 200, 225), color=None, fill=(1, 0, 0))
    page.set_cropbox(pymupdf.Rect(50, 75, 350, 475))
    page.set_rotation(90)
    pdf.save(path)
    pdf.close()
    # Normalized against the original unrotated CropBox (300 x 400), not the MediaBox.
    crop = layout.crop_page(path, 0, [1 / 6, .125, .5, .375], max_pixels=200)
    encoded = crop["image"].split(",", 1)[1]
    image = pymupdf.Pixmap(base64.b64decode(encoded))
    center = image.pixel(image.width // 2, image.height // 2)
    assert center == (255, 0, 0)
    assert image.width == image.height == 200


def test_cmyk_figure_exports_pdf_colors_in_browser_rgb_and_keeps_vector_paths(tmp_path):
    from io import BytesIO
    from xml.etree import ElementTree
    from PIL import Image
    from open_webui.utils.library.material_sources import original_figure

    pdf = tmp_path / "print.pdf"
    jpeg = BytesIO()
    Image.new("CMYK", (80, 40), (0, 220, 240, 10)).save(jpeg, "JPEG")
    with pymupdf.open() as doc:
        page = doc.new_page(width=80, height=40)
        page.insert_image(page.rect, stream=jpeg.getvalue())
        page.draw_line((0, 0), (10, 10), color=(0, 0, 1))
        doc.save(pdf)
        expected = page.get_pixmap().pixel(40, 20)
    svg = ElementTree.fromstring(original_figure(pdf, 0, [0, 0, 1, 1]))
    assert svg.find(".//{*}path") is not None
    image = svg.find(".//{*}image")
    url = image.get("{http://www.w3.org/1999/xlink}href")
    with Image.open(BytesIO(base64.b64decode(url.split(",", 1)[1]))) as decoded:
        assert decoded.mode == "RGB" and decoded.size == (80, 40)
        assert max(abs(x-y) for x, y in zip(decoded.getpixel((40, 20)), expected)) <= 2


def test_a_figure_only_page_is_valid_and_keeps_a_crop():
    regions = guide.page_regions({"regions": [region("figure", "", [100, 100, 900, 900], label="Fig. 5")]}, [0, 0, 1, 1])
    assert len(regions) == 1 and regions[0]["material"] and guide.text_regions(regions) == []


def test_complete_metadata_requires_the_guide_as_well_as_the_bibliography():
    from open_webui.utils.library import guide

    bib = {"title": "Paper", "summary": "Summary"}
    sections = [{"title": title, "content": title + "（第 1 页）"} for title in guide.GUIDE_TITLES]
    assert guide.metadata_stage(bib, sections, "zh-CN", pages=[0])["status"] == "ready"
    assert guide.metadata_stage(bib, sections[:-1], "zh-CN", pages=[0])["missing_sections"] == [guide.GUIDE_TITLES[-1]]
    assert guide.metadata_stage(bib, [*sections[1:], sections[0]], "zh-CN", pages=[0])["status"] == "partial"
    assert guide.metadata_stage({"title": "Paper"}, sections, "zh-CN", pages=[0])["missing_fields"] == ["summary"]
    sections[0]["content"] = "Unlinked conclusion."
    sections[1]["content"] = "A range (pp. 1–3), then (p. 0)."
    result = guide.metadata_stage(bib, sections, "zh-CN", pages=[0, 2])
    assert result["status"] == "partial"
    assert [issue["reason"] for issue in result["invalid_section_pages"]] == [
        "missing_page_citation", "invalid_page_range", "invalid_page_range"]


def test_prepared_guide_requires_all_seven_outputs_for_one_revision():
    stages = {name: {"status": "ready", "source_version": "pdf:v2"} for name in guide.PIPELINE_STAGES}
    assert guide.pipeline_status(stages) == "ready"
    assert guide.pipeline_status({key: value for key, value in stages.items() if key != "references"}) == "partial"
    assert guide.pipeline_status({**stages, "embedding": {"status": "ready", "source_version": "pdf:v1"}}) == "partial"


def test_material_stage_pairs_caption_inventory_and_requires_verified_crops():
    from open_webui.utils.library import guide

    items = [{"label": "Figure 1", "page_index": 0, "geometry_status": "verified"},
             {"label": "Extended Data Fig. 2", "page_index": 1, "geometry_status": "verified"}]
    captions = [{"kind": "caption", "label": label, "region_id": str(index)}
                for index, label in enumerate(("Fig. 1", "Extended Data Fig. 2", "Table III"))]
    pages = [{"page_index": 1, "regions": captions}]
    result = guide.material_stage(items, range(2), covered=True, pages=pages)
    assert result["status"] == "partial"
    assert result["missing_materials"] == [{"label": "Table III", "page_index": 1, "region_id": "2"}]
    table = {"label": "Table III", "page_index": 1, "crop_available": True}
    result = guide.material_stage([*items, table], range(2), covered=True, pages=pages)
    assert result["status"] == "partial" and result["unverified_locations"] == 1 and not result["missing_materials"]
    table["geometry_status"] = "verified"
    assert guide.material_stage([*items, table], range(2), covered=True, pages=pages)["status"] == "ready"


def test_material_caption_on_next_page_uses_printed_caption_and_keeps_missing_figures():
    figure = region("figure", "", [.1, .1, .9, .85], material=True,
                    geometry_status="verified", crop_available=True)
    pointer = region("caption", "(caption on next page)", [.8, .86, .95, .9])
    caption = region("caption", "Fig. 1. Promotion of neuronal differentiation.", [.1, .05, .9, .2], label="Fig. 1")
    missing = region("caption", "Fig. 2. A figure absent from recognized regions.", [.1, .05, .9, .2], label="Fig. 2")
    pages = {0: {"regions": [figure, pointer]}, 1: {"regions": [caption]}, 2: {"regions": [missing]}}
    item, = guide.materials(pages)
    assert item["label"] == "Fig. 1" and item["caption"] == caption["text"]
    assert item["caption_translation"] == caption["translation"] and item["caption_page_index"] == 1
    assert item["page_index"] == 0 and item["bbox"] == figure["bbox"]
    checked = [{"page_index": index, "regions": guide._anchor_regions(page["regions"], index)} for index, page in pages.items()]
    assert [entry["label"] for entry in guide.unmatched_material_captions([item], checked)] == ["Fig. 2"]
    pages[0]["regions"] = [figure]
    assert guide.materials(pages)[0]["caption"] == ""
    pages[0]["regions"] = [figure, {**figure, "bbox": [.1, .1, .4, .4]}, pointer]
    assert all(item["caption"] == "" for item in guide.materials(pages))


def test_material_inventory_checks_printed_supplement_directory_numbers(tmp_path, monkeypatch):
    import pymupdf

    original = tmp_path / "source.pdf"
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((50, 50), "Supplemental Information includes:\nFigure S1. Image\n"
            "Figure S2-S4. Plots\nTable S1. Results\nFigure S6. Duplicate\nFigure S8. Missing")
        pdf.new_page().insert_text((50, 50), "Figure S8. Actual caption, without a local figure")
        for _ in range(5):
            pdf.new_page()
        pdf.save(original)
    entries = ("Figure S1", "Figure S2-S4", "Table S1", "Figure S6", "Figure S8", "Figure S9")
    regions = [{"kind": "caption", "label": label, "region_id": str(index)} for index, label in enumerate(entries)]
    pages = [{"page_index": 0, "regions": regions}, {"page_index": 1, "regions": [
        {"kind": "caption", "label": "Figure S8", "region_id": "real-caption"}]}]
    items = [{"label": label, "page_index": index} for label, index in (
        ("Fig. S1", 4), ("Fig. S2", 1), ("Fig. S3", 4), ("Table S1", 4), ("Fig. S6", 4), ("Fig. S6", 5),
        ("Fig. S9", 5), ("Fig. 8", 3), ("Extended Data Fig. S8", 4))]
    items[1]["caption_region_id"] = "1"
    original_open = pymupdf.open
    opened = []

    def open_source(path):
        opened.append(path)
        return original_open(path)

    monkeypatch.setattr(pymupdf, "open", open_source)
    result = guide.unmatched_material_captions(items, pages, path=original)
    assert opened == [original]
    assert [item["region_id"] for item in result] == ["1", "3", "4", "5", "real-caption"]
    assert result[0]["label"] == "Figure S2-S4"
    items.append({"label": "Fig. S4", "page_index": 6})
    assert [item["region_id"] for item in guide.unmatched_material_captions(items, pages, path=original)] == [
        "3", "4", "5", "real-caption"]


def test_guide_sections_are_not_repeated_and_author_year_labels_are_not_numbers():
    record = guide.paper_record({"guide": [
        {"title": "实验与结果", "content": "在三个系统上检验。"},
        {"title": "实验与结果", "content": "在三个系统上重复检验。"},
        {"title": "另一节", "content": "在三个系统上检验。"},
        {"title": "局限与启发", "content": "仅覆盖给定的系统。"},
    ]})
    assert [part["title"] for part in record["guide"]] == ["实验与结果", "局限与启发"]
    refs = guide.references({0: {"regions": [{"kind": "reference", "label": "Smith (2020)", "text": "Smith (2020). A paper."}]}})
    assert refs[0]["number"] is None


def test_square_heading_recovers_printed_reference_numbers(tmp_path):
    import pymupdf

    path = tmp_path / "square-heading.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((72, 100), "\u25a0REFERENCES", fontname="china-s")
        page.insert_text((72, 120), "(1) First printed reference.\n(2) Second printed reference.")
        pdf.save(path)

    recognized = {"kind": "reference", "label": "(1)", "text": "First printed reference."}
    rows = guide.references({0: {"regions": [recognized]}}, path=path)
    assert [row["number"] for row in rows] == [1, 2]
    assert guide.reference_stage(rows, path=path, recognition_complete=True)["coverage_source"] == "printed"


def test_references_fill_printed_gaps_only_on_recognized_pages(tmp_path):
    import pymupdf

    path = tmp_path / "bibliography.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((72, 650), "References\n1. Published first book\n2. Published second article doi:10.5555/verified")
        page = pdf.new_page()
        page.insert_text((72, 90), "3. Published third article\nSupporting Online Material\nNot a bibliographic entry")
        pdf.save(path)
    first = {"kind": "reference", "label": "1.", "text": "Published first book", "ref": {"title": "First book"}}
    partial = guide.references({0: {"regions": [first]}}, path=path)
    assert [(item["number"], item["page_index"]) for item in partial] == [(1, 0), (2, 0)]
    assert partial[0]["title"] == "First book" and partial[1]["doi"] == "10.5555/verified"
    assert guide.reference_stage(partial, path=path, recognition_complete=False) == {
        "status": "partial", "coverage_source": "printed", "expected_numbered": 3,
        "missing_numbers": [3], "duplicate_numbers": [], "items": 2, "abstracts": 0, "missing_abstracts": 2,
    }
    complete = guide.references({0: {"regions": [first]}, 1: {"regions": []}}, path=path)
    assert complete[-1]["text"] == "Published third article"
    status = guide.reference_stage(complete, path=path, recognition_complete=True)
    assert (status["status"], status["missing_numbers"], status["missing_abstracts"]) == ("ready", [], 3)


def test_printed_bibliography_corrects_shifted_labels_and_cross_page_duplicates(tmp_path):
    import pymupdf

    from open_webui.utils.library.references import keep_known

    path = tmp_path / "numbered.pdf"
    second = "B. Example, The overlooked article (2020)."
    third = "C. Example, The misnumbered article (2021)."
    continuation = "a complete citation continues across the page (2022)."
    fourth = f"D. Example, The long article where {continuation}"
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((72, 650), f"References\n1. A. Example, The first article (2019).\n2. {second}\n"
                                    f"3. {third}\n4. D. Example, The long article where")
        page = pdf.new_page()
        page.insert_text((72, 90), f"{continuation}\n5. E. Example, The final article (2023).")
        pdf.save(path)

    pages = {
        0: {"regions": [{"kind": "reference", "label": "2.", "text": third},
                        {"kind": "reference", "label": "4.", "text": f"4. {fourth}"}]},
        1: {"regions": [{"kind": "reference", "label": "4.", "text": continuation}]},
    }
    entries = guide.references(pages, path=path)
    assert [(item["number"], item["text"]) for item in entries[1:4]] == [(2, second), (3, third), (4, f"4. {fourth}")]
    assert guide.reference_stage(entries, path=path, recognition_complete=True)["status"] == "ready"
    known = {"number": 2, "page_index": 0, "text": third, "abstract": "Previously fetched abstract"}
    carried = keep_known(entries, [known])
    assert not carried[1].get("abstract") and carried[2]["abstract"] == known["abstract"]

    pages[1]["regions"][0]["text"] = "4. F. Example, A different citation (2010)."
    ambiguous = guide.references(pages, path=path)
    assert guide.reference_stage(ambiguous, path=path, recognition_complete=True)["duplicate_numbers"] == [4]


def test_parenthesized_reference_joins_pdf_page_boundary_and_keeps_same_doi_abstract(tmp_path):
    import pymupdf

    from open_webui.utils.library.references import keep_known

    path = tmp_path / "parenthesized.pdf"
    first_title = "A Microrobotic System Guided by Photoacoustic Computed"
    second_title = "Tomography for Targeted Navigation in Intestines in Vivo"
    head = f"(1) Wu, Z.; Li, L.; Yang, Y. {first_title}"
    doi = "10.1126/scirobotics.aax0613"
    suffix = f"{second_title}. Science Robotics 2019, DOI: {doi}."
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((72, 650), f"References\n{head}")
        page.insert_text((420, 810), "https://doi.org/10.1111/footer")
        page = pdf.new_page()
        page.insert_text((72, 90), f"{suffix}\n(2) Next printed paper in the numbered bibliography.", fontsize=8)
        pdf.save(path)

    for suffix_label in ("(1)", ""):
        entries = guide.references({
            0: {"regions": [{"kind": "reference", "label": "(1)", "text": head, "ref": {"title": first_title}}]},
            1: {"regions": [{"kind": "reference", "label": suffix_label, "text": suffix,
                             "ref": {"title": second_title, "doi": doi, "year": "2019"}}]},
        }, path=path)
        assert [(row["number"], row["page_index"]) for row in entries] == [(1, 0), (2, 1)]
        first = entries[0]
        assert (first["text"], first["title"], first["doi"], first["doi_source"]) == (
            f"{head} {suffix}", f"{first_title} {second_title}", doi, "printed")
        known = {"number": 1, "page_index": 1, "text": suffix, "title": second_title, "doi": doi,
                 "abstract": "Cached public abstract", "abstract_source": "crossref"}
        assert keep_known(entries, [known])[0]["abstract"] == known["abstract"]


@pytest.mark.parametrize("raised", [False, True])
def test_cross_page_references_restore_printed_year_or_first_author(tmp_path, raised):
    import pymupdf

    path = tmp_path / "cross-page.pdf"
    label = "1" if raised else "[1]"
    title = "A complete paper title spanning two reference pages"
    authors = "I. B. Example, J. Smith, K. Williams, A. K. Johnson, P. Castillo, and H."
    tail_authors = "J. Patel" if raised else ""
    tail = (f'{tail_authors}, "{title}," Journal 9, 44 (2022).' if raised
            else f"2020. {title}. Journal 9, 44.")
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((72, 650), "References")
        if raised:
            page.insert_htmlbox(pymupdf.Rect(72, 663, 500, 705), f"<sup>1</sup>{authors}")
        else:
            page.insert_text((72, 665), f"{label} {authors}")
        page = pdf.new_page()
        page.insert_text((72, 90), tail)
        if raised:
            page.insert_htmlbox(pymupdf.Rect(72, 105, 500, 135), "<sup>2</sup>A. Author, Second paper.")
        else:
            page.insert_text((72, 110), "[2] A. Author, Second paper.")
        pdf.save(path)

    first = authors.removeprefix("I. ") if raised else authors
    pages = {
        0: {"regions": [{"kind": "reference", "label": label, "text": first, "ref": {"authors": first}}]},
        1: {"regions": [{"kind": "reference", "label": label, "text": tail,
                         "ref": {"authors": tail_authors, "title": title, "venue": "Journal",
                                 "year": "2022" if raised else "2020"}}]},
    }
    entries = guide.references(pages, path=path)
    assert [(entry["number"], entry["page_index"]) for entry in entries] == [(1, 0), (2, 1)]
    assert entries[0]["text"] == f"{authors} {tail}"
    assert entries[0]["authors"] == (f"{authors} {tail_authors}" if raised else authors)
    assert entries[0]["title"] == title
    assert guide.reference_stage(entries, path=path, recognition_complete=True)["status"] == "ready"

    pages[1]["regions"][0].update(text=f"2020. {title} from another paper. Journal 9, 44.")
    separate = guide.references(pages, path=path)
    assert [entry["number"] for entry in separate] == [1, 1, 2]
    assert guide.reference_stage(separate, path=path, recognition_complete=True)["duplicate_numbers"] == [1]


def test_native_bibliography_uses_printed_sequence_to_confirm_reversed_pdf_columns(tmp_path):
    import pymupdf

    path = tmp_path / "reversed-columns.pdf"
    native = "J. Smith. Complete title supported by the native source (2024)."
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((310, 75), f"2. {native}\n3. Third printed article.", fontsize=8)
        page.insert_text((72, 350), "References\n1. First printed article.", fontsize=8)
        pdf.save(path)

    entries = guide.references({0: {"regions": [
        {"kind": "reference", "label": "2.", "text": "2. X"},
        {"kind": "reference", "label": "2.", "text": f"2. {native}"},
    ]}}, path=path)
    assert [row["number"] for row in entries] == [1, 2, 3]
    assert entries[1]["text"] == f"2. {native}"


def test_reference_stage_distinguishes_absent_unreadable_and_unnumbered_bibliographies(tmp_path):
    import pymupdf

    def create_pdf(name, text):
        path = tmp_path / name
        with pymupdf.open() as pdf:
            page = pdf.new_page()
            if text:
                page.insert_text((72, 100), text)
            pdf.save(path)
        return path

    without = create_pdf("body-only.pdf", "Readable body text with no cited works.")
    scan = create_pdf("scan.pdf", "")
    unextracted = create_pdf("references-heading.pdf", "Some body text\nReferences\nSmith, 2020. A scholarly work.")
    assert guide.reference_stage([], path=without, recognition_complete=True)["coverage_source"] == "none"
    assert guide.reference_stage([], path=without, recognition_complete=True)["status"] == "ready"
    for path in (scan, unextracted):
        status = guide.reference_stage([], path=path, recognition_complete=True)
        assert (status["status"], status["coverage_source"]) == ("partial", "unverified")
    rows = [{"number": None, "text": "Smith, 2020. A scholarly work."}]
    status = guide.reference_stage(rows, path=unextracted, recognition_complete=True)
    assert (status["status"], status["coverage_source"], status["expected_numbered"]) == ("ready", "recognized", None)
    duplicate = guide.reference_stage([{"number": 1}, {"number": 1}, {"number": 3}], path=scan, recognition_complete=True)
    assert (duplicate["status"], duplicate["missing_numbers"], duplicate["duplicate_numbers"]) == ("partial", [2], [1])


def test_summary_rewrite_receives_year_verified_authors_and_affiliations():
    import asyncio
    import json
    bib = {"summary": "本文提出一种方法。", "year": "2018", "venue": "Nature Communications", "venue_short": "Nat Commun",
           "authors": [{"name": "Bethany Lusch", "family": "Lusch", "affiliation": ["University of Washington"]},
                       {"name": "Steven L. Brunton", "family": "Brunton", "corresponding": True,
                        "affiliation": ["University of Washington"]}],
           "affiliations": [{"name": "University of Washington"}]}
    rewritten = ("华盛顿大学的 Bethany Lusch 与 Steven L. Brunton 团队在 Nature Communications (2018) 提出了一种学习非线性动力学表示的方法。"
                 "该方法用深度学习寻找可按线性动力学演化的坐标。研究在多个动力系统中检验了所学表示的状态重构和预测能力。")
    calls = []
    async def complete(model, system, payload):
        calls.append(json.loads(payload))
        return {"text": json.dumps({"summary": rewritten}), "usage": {"total_cost": .001}}
    record, cost = asyncio.run(guide.fixed_summary({"bib": bib}, model_id="synthetic", target_language="zh-CN", complete=complete))
    assert calls[0]["year"] == "2018" and calls[0]["affiliations"] == bib["affiliations"]
    assert calls[0]["authors"][1]["corresponding"] is True
    assert record["bib"]["summary"] == rewritten and cost == .001
    assert guide.summary_problems(rewritten, "zh-CN", bib) == []
    assert guide.summary_problems(rewritten.replace("Nature Communications", "Nat Commun"), "zh-CN", bib) == []
    assert guide.summary_problems(rewritten.replace("Nature Communications (2018)", "期刊"), "zh-CN", bib) == [
        "publication_year", "publication_venue"]
    assert guide.summary_problems(rewritten + "该研究的通讯作者为 Brunton。", "zh-CN", bib) == ["separate_author_roles"]


def test_ai_guide_translation_contract_preserves_terms_and_never_duplicates_source_prose():
    prompt = guide.prompt("page", target_language="zh-CN", glossary={"Koopman operator": "库普曼算子"})
    assert "bold lead-in" in prompt and "one semantic paragraph" in prompt
    assert "target-language version" in prompt and "personal terms take priority" in prompt
    assert "specific entries take priority" in prompt and "Koopman operator → 库普曼算子" in prompt
    # Personal terms follow group terms in the effective glossary, which holds up to 600 entries.
    effective = {**{f"group term {index}": f"组术语{index}" for index in range(300)}, "personal term": "个人术语"}
    assert "personal term → 个人术语" in guide.prompt("page", target_language="zh-CN", glossary=effective)


def test_translation_requirements_are_applied_and_separate_nonempty_page_caches():
    ordinary = guide.page_key("source", "model", "zh-CN", {}, 0)
    assert ordinary == guide.page_key("source", "model", "zh-CN", {}, 0, "  ")
    assert ordinary != guide.page_key("source", "model", "zh-CN", {}, 0, "Use concise prose")
    system = guide.prompt("page", target_language="zh-CN", instructions="Use concise prose")
    assert "Use concise prose" in system and "exact glossary terms" in system


def test_segmented_synthesis_keeps_all_source_when_it_fits(monkeypatch):
    monkeypatch.setattr(guide, "PAPER_SECTION_LENGTH", 2_000)
    pages = {
        0: {"regions": [
            region("paragraph", "Earlier body text. " * 60, [.1, .1, .4, .4]),
            region("paragraph", "The primary result is 12.4 mm.", [.1, .5, .4, .6]),
        ]},
        1: {"regions": [region("paragraph", "A short final page.", [.1, .1, .4, .4])]},
    }
    full = guide.paper_text(pages)
    assert len(full) < guide.PAPER_SECTION_LENGTH
    assert "The primary result is 12.4 mm." in full
    assert guide.paper_text(pages, bounded=True) == full


@pytest.mark.parametrize("earlier_heading", [None, "HIGHLIGHTS"])
def test_long_review_bibliography_keeps_the_printed_title_before_metadata(earlier_heading):
    title = "Soft Materials and Devices Enabling Sensorimotor Functions in Soft Robots"
    pages = {index: {"regions": [region("paragraph", "Research evidence. " * 200, None)]}
             for index in range(130)}
    pages[0] = {"regions": [region("heading", title, None),
        {**region("metadata", "Jiangtao Su, Ke He, Yanzhen Li, Jiaqi Tu, and Xiaodong Chen", None),
         "role": "metadata", "metadata_type": "authors"},
        *[{**region("metadata", "Received and accepted publication information. " * 10, None),
           "role": "metadata", "metadata_type": "publication"} for _ in range(4)]]}
    if earlier_heading:
        pages[0]["regions"].insert(0, region("heading", earlier_heading, None))
    prompt = guide.paper_text(pages, bounded=True, bibliography=True)
    assert title in prompt
    assert "Jiangtao Su" in prompt
    assert prompt.index(title) < prompt.index("Jiangtao Su")
    assert "[Page 130]" in prompt


def test_paper_summary_version_refreshes_only_paper_cache(monkeypatch):
    page = guide.page_key("source", "model", "zh-CN", {}, 0)
    paper = guide.paper_key("source", "model", "zh-CN", ["recognized-page"])
    legacy = guide.cache_key("guide-paper", guide.GUIDE_VERSION, "source", "model", "zh-CN", ["recognized-page"])
    assert paper != legacy
    monkeypatch.setattr(guide, "PAPER_VERSION", "future-summary-requirements")
    assert page == guide.page_key("source", "model", "zh-CN", {}, 0)
    assert paper != guide.paper_key("source", "model", "zh-CN", ["recognized-page"])


def test_whole_paper_prompt_and_cache_use_only_the_supplied_canonical_labels():
    vocabulary = [" 路径规划 ", "English", "超声成像", "超声成像", "成像、导航", "路径规划/强化学习"]
    args = ("source", "model", "en", ["recognized-page"])
    generic = guide.paper_key(*args)
    group = guide.paper_key(*args, vocabulary=vocabulary)
    assert group != generic and group != guide.paper_key(*args, vocabulary=["超声成像"])
    assert group == guide.paper_key(*args, vocabulary=["超声成像", "路径规划"])
    assert generic == guide.paper_key(*args, vocabulary=["English"])
    prompt = guide.prompt("paper", target_language="en", vocabulary=vocabulary)
    assert 'Controlled vocabulary for categories: ["超声成像", "路径规划"]' in prompt
    assert "2 to 8 Chinese characters" in prompt
    assert "Controlled vocabulary" not in guide.prompt("page", target_language="en", vocabulary=vocabulary)


def test_category_candidates_are_short_chinese_labels_and_leave_paper_keywords_intact():
    record = guide.paper_record({"categories": [" Reinforcement learning ", "路径规划、强化学习", "路径 规划",
        " 超声导航 ", "超声导航", "路径规划", "极小型机器人控制研究", "强化学习"],
        "keywords_zh": ["路径规划、强化学习", "基于深度强化学习的实时路径规划"],
        "keywords_en": ["Planning and reinforcement learning", "Deep reinforcement learning for real-time planning"]})
    assert record["bib"]["categories"] == ["超声导航", "路径规划", "强化学习"]
    assert record["bib"]["keywords_zh"] == ["路径规划、强化学习", "基于深度强化学习的实时路径规划"]
    assert record["bib"]["keywords_en"][0] == "Planning and reinforcement learning"


def test_category_evidence_keeps_scientific_prefix_and_recovers_unique_quote_on_its_original_page():
    heading = {"kind": "heading", "text": "Submucosal electronics for diagnosis", "bbox": [.1, .05, .9, .1]}
    body = {"kind": "paragraph", "text": "DNA self-assembly is controlled by an in-plane strain gradient.", "bbox": [.1, .2, .9, .3]}
    pages = {0: {"regions": [heading, body]}}
    title, paragraph = guide._anchor_regions(pages[0]["regions"], 0)
    value = {"categories": ["DNA自组装", "黏膜下电子", "应变梯度"], "category_evidence": [
        {"label": "DNA自组装", "page_index": 0, "region_id": title["region_id"], "text": "DNA self-assembly"},
        {"label": "黏膜下电子", "page_index": 0, "region_id": title["region_id"], "text": heading["text"]},
        {"label": "应变梯度", "page_index": 1, "region_id": "wrong-page", "text": "in-plane strain gradient"},
    ]}
    record = guide.paper_record(value, pages=pages)
    assert record["bib"]["categories"] == value["categories"]
    assert list(record["category_evidence"]) == ["DNA自组装", "黏膜下电子"]
    assert record["category_evidence"]["DNA自组装"]["region_id"] == paragraph["region_id"]
    assert guide.category_candidates(["3D打印", "DNA折纸", "RNA递送", "DNA", "标签、标签", "123"]) == ["3D打印", "DNA折纸", "RNA递送"]
