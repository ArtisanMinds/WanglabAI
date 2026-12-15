"""AI content only gets a precise source box when local PDF evidence confirms it."""

import base64
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Barrier, Lock

import pymupdf
import pytest

from open_webui.utils.library import guide, layout, source_text
from open_webui.utils.library.geometry import distinct_regions, repair_material_crops


def test_repeated_equations_need_the_same_printed_anchor_and_expression():
    eq = dict(kind="formula", label="(1)", text=r"x = -\hat{p}", page_index=2,
              bbox=[.2, .4, .6, .5], bbox_source="structure", index=0)
    duplicate = dict(eq, text=r"x=-\widehat{p}", index=1)
    keep = [dict(eq, index=2, label="(2)"), dict(eq, index=3, text=r"x = +\hat{p}"),
            dict(eq, index=4, bbox=[.2, .6, .6, .7]), dict(eq, index=5, page_index=3),
            dict(eq, index=6, bbox_source="page"), dict(eq, index=7, manually_edited=True)]
    assert distinct_regions([eq, duplicate, *keep]) == [eq, *keep]
    lead = dict(kind="paragraph", page_index=2, text="The matrix chain is used to compute")
    echo = dict(lead, text="The main chain has been chosen to compute.", bbox_source="page", paragraph_start=False)
    assert distinct_regions([lead, eq, echo, duplicate]) == [lead, eq]
    note = dict(echo, text="Where the second matrix is invertible.")
    assert distinct_regions([lead, eq, note, duplicate]) == [lead, eq, note]


def test_crop_fragments_require_verbatim_verified_content():
    first = dict(kind="paragraph", text=r"where $T$ represents the coordinate sys-", bbox=[0, 0, 1, 1],
                 bbox_source="page")
    body = dict(first, text="where T represents the coordinate system from the optical tracker.",
                bbox=[.1, .1, .6, .5], bbox_source="text_layer")
    tail = dict(body, text="system from the optical tracker.", bbox=[.1, .4, .6, .5])
    other = dict(tail, bbox=[.1, .6, .6, .7])
    assert distinct_regions([first, body, tail, other]) == [body, other]
    assert distinct_regions([first, other]) == [first, other]


def _region(kind, text, *, label="", bbox=None):
    return {"kind": kind, "text": text, "translation": "译文" + text,
            "bbox": bbox or [.7, .8, .9, .95], "bbox_source": "model",
            "label": label, "material": kind in guide.MATERIAL_KINDS}


def _align(path, regions, structure=None):
    return guide.calibrate_page_regions(path, {"page_index": 0, "structure_regions": structure or []}, regions)


@pytest.mark.asyncio
async def test_byline_uses_both_sources_once_before_synthesis(tmp_path, monkeypatch):
    from open_webui.utils.library import byline

    path = tmp_path / "authors.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((60, 50), "Names in the article")
        page.insert_text((60, 75), "Marta Blake1, Rowan Vega2*")
        page.insert_text((60, 100), "Contact: rowan.vega@example.org")
        page.insert_text((60, 125), "doi:10.1000/example")
        doc.save(path)
    native = "Marta Blake1, Rowan Vega2*"
    authors = {**_region("metadata", "Marta Blake^{1}, Rowna Vega^{2*}"), "role": "metadata",
               "metadata_type": "authors", "region_id": "page-1-region-000000000001",
               "bbox_source": "text_layer", "source_lines": [{"text": native}]}
    contact = {**_region("metadata", "Contact: rowna.vega@example.org"), "metadata_type": "correspondence"}
    calls = []

    async def lookup(doi):
        calls.append(doi)
        return {"title": "Names in the article", "authors": [{"name": "Marta Blake"}, {"name": "Rowan Vega"}]}

    monkeypatch.setattr(byline.bibliography, "crossref_lookup", lookup)
    resolved, changed = await byline.resolve(path, 0, [authors, contact])
    assert changed and resolved[0]["region_id"] == authors["region_id"]
    assert resolved[0]["text"] == native and resolved[1]["text"] == "Contact: rowan.vega@example.org"
    for bibliography in (False, True):
        text = guide.paper_text({0: {"regions": resolved}}, bibliography=bibliography)
        assert native in text and "Rowna" not in text
    assert await byline.resolve(path, 0, resolved) == (resolved, False)
    for region in [{**authors, "bbox_source": "ocr"}, {**authors, "text": "Marta Blake^{1}, Rowan Vega^{2*}"}]:
        assert await byline.resolve(path, 0, [region]) == ([region], False)
    assert calls == ["10.1000/example"]

    async def unavailable(doi):
        raise ValueError("bibliography_unavailable")

    async def review(choices):
        calls.append("review")
        assert choices[authors["region_id"]]["pdf"] == native
        return {authors["region_id"]: authors["text"]}

    monkeypatch.setattr(byline.bibliography, "crossref_lookup", unavailable)
    resolved, changed = await byline.resolve(path, 0, [authors], review=review)
    assert not changed and resolved[0]["byline_source"] == "vision_review"
    assert await byline.resolve(path, 0, resolved, review=review) == (resolved, False)
    assert calls == ["10.1000/example", "review"]


@pytest.mark.asyncio
async def test_byline_uses_printed_affiliation_marks_and_matching_correspondence(tmp_path, monkeypatch):
    from open_webui.utils.library import byline

    path = tmp_path / "byline.pdf"
    title = "Measured motion along a curved path"
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((50, 40), title)
        page.insert_htmlbox((50, 60, 500, 100),
                            "Marta Blake<sup>a,*</sup>, Rowan Vega<sup>b,c</sup>, J. K. Wu<sup>a</sup>")
        page.insert_text((50, 110), "Correspondence: Marta Blake ( marta.blake@example.org)")
        page.insert_text((50, 130), "Rowan Vega ( rowan.vega@example.org)")
        page.insert_text((50, 150), "doi:10.1000/example")
        lines = [source_text.source_line(line, page.cropbox.width, page.cropbox.height) for block in
                 source_text.raw_source_blocks(page) for line in block.get("lines", [])]
        pdf.save(path)

    calls = []

    async def lookup(doi):
        calls.append(doi)
        return {"title": title, "authors": [{"name": name} for name in ("Marta Blake", "Rowan Vega", "J. K. Wu")]}

    async def review(choices):
        pytest.fail(f"unexpected review for {choices}")

    monkeypatch.setattr(byline.bibliography, "crossref_lookup", lookup)
    authors = {**_region("metadata", "Marta Blake^a,*, Rowna Vega^b,c, J. K. Wu^a"),
               "metadata_type": "authors", "bbox_source": "text_layer", "source_lines": lines[1:2]}
    contact = {**_region("metadata", "Correspondence: Marta Blake (mrta.blake@example.org) | Rowan Vega (rowan.vega@example.org)"),
               "metadata_type": "correspondence", "bbox_source": "text_layer", "source_lines": lines[2:4]}
    resolved, changed = await byline.resolve(path, 0, [authors, contact], review=review)
    assert changed and calls == ["10.1000/example"]
    assert resolved[0]["text"] == "Marta Blake^{a,*}, Rowan Vega^{b,c}, J. K. Wu^{a}"
    assert resolved[1]["text"] == "Correspondence: Marta Blake ( marta.blake@example.org) Rowan Vega ( rowan.vega@example.org)"
    assert [region["byline_source"] for region in resolved] == ["crossref", "pdf"]

    numbered = {**authors, "text": "Marta Blake¹ (Member, IEEE), and Rowan Vega²–⁴",
                "source_lines": [{"text": "Marta Blake 1 (Member, IEEE), and Rowan Vega 2–4"}]}
    assert await byline.resolve(path, 0, [numbered], review=review) == ([numbered], False)
    assert calls == ["10.1000/example"]


def test_two_column_caption_recovers_cached_figure_from_printed_lines(tmp_path):
    from open_webui.utils.library.geometry import GEOMETRY_VERSION

    path = tmp_path / "two-column-caption.pdf"
    left = "Extended Data Fig. 5 | Comparison\nAll panels use a single baseline."
    right = "Results show the original data,\nwith uncertainty bars on each panel."
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=500, height=500)
        page.insert_text((35, 250), left, fontsize=10)
        page.insert_text((260, 250), right, fontsize=10)
        page.insert_text((35, 300), "Next printed paragraph.", fontsize=11)
        pdf.save(path)
    caption = _region("caption", (left + " " + right).replace("\n", " ").replace("original", "orginal"),
                      label="Extended Data Fig. 5", bbox=[0, 0, 1, 1])
    figure = _region("figure", "", label="Extended Data Fig. 5", bbox=[0, 0, 1, 1])
    for region, hint in [(caption, [.07, .46, .93, .55]), (figure, [.1, .2, .9, .45])]:
        region.update(model_bbox=hint, bbox_source="page", geometry_version="source-geometry-v5")
    table = _region("table", "| Method | Score |", bbox=[.1, .65, .8, .8])
    table.update(geometry_version="source-geometry-v5", geometry_status="verified", bbox_source="structure")
    artwork = {"kind": "figure", "bbox": [.1, .2, .9, .45], "confidence": .9}
    regions = _align(path, [figure, caption, table], [artwork])
    aligned = next(item for item in regions if item["kind"] == "caption")
    assert aligned["geometry_version"] == GEOMETRY_VERSION and aligned["bbox_source"] == "text_layer"
    assert aligned["text"] == caption["text"] and aligned["translation"] == caption["translation"]
    assert [line["text"] for line in aligned["source_lines"]] == (left + "\n" + right).splitlines()
    assert [item["bbox"] for item in regions if item["kind"] == "table"] == [table["bbox"]]
    material = next(item for item in guide.materials({0: {"regions": regions}}) if item["kind"] == "figure")
    assert material["bbox"] == artwork["bbox"] and material["crop_available"]
    assert material["caption_region_id"] == aligned["region_id"]


@pytest.mark.parametrize("panels_in_both_columns", [False, True])
def test_saved_figure_repair_verifies_old_caption_columns(tmp_path, panels_in_both_columns):
    from open_webui.utils.library.geometry import FIGURE_CROP_VERSION, repair_material_crops

    path = tmp_path / "split-caption.pdf"
    left = "Fig. 5 | Signal measurements by acquisition time\nThe first two panels show the signals measured"
    right = "under the same conditions over multiple trials\nwith uncertainty bars in the other panels."
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=500, height=500)
        page.insert_text((35, 250), left, fontsize=9.5)
        page.insert_text((260, 250), right, fontsize=9.5)
        pdf.save(path)
    label = "Fig. 5"
    columns = _align(path, [_region("caption", left, label=label), _region("caption", right, label=label)])
    assert len(columns) == 2 and all(item["bbox_source"] == "text_layer" for item in columns)
    left_box, right_box = (column["bbox"] for column in columns)
    if panels_in_both_columns:
        layout_regions = [{"kind": "caption", "label": "figure_caption", "bbox": box}
                          for box in (left_box, right_box)]
        layout_regions.extend({"kind": "figure", "bbox": [box[0], .2, box[2], .46], "confidence": .9}
                              for box in (left_box, right_box))
        expected = [left_box[0], .2, right_box[2], .46]
    else:
        expected = [.35, .2, .65, .46]
        layout_regions = [{"kind": "figure", "bbox": expected, "confidence": .9}]
    item = {**_region("figure", "", label=label, bbox=[0, 0, 1, 1]), "page_index": 0,
            "bbox_source": "page", "crop_available": False, "caption": left, "caption_bbox": columns[0]["bbox"],
            "caption_region_id": columns[0]["region_id"], "caption_page_index": 0, "crop_repair": "figure-crops-v3"}
    pages = [{"page_index": 0, "structure_regions": layout_regions, "regions": columns}]
    assert repair_material_crops(path, pages, [item])
    assert item["bbox"] == expected and item["crop_available"]
    assert item["crop_repair"] == FIGURE_CROP_VERSION


def test_saved_caption_label_and_neighbour_ownership_recover_the_right_figure(tmp_path):
    from open_webui.utils.library.geometry import repair_material_crops

    path = tmp_path / "neighbouring-figures.pdf"
    printed = "Fig. 11. Experimental measurements collected across the entire workspace."
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=600, height=600)
        page.insert_text((50, 200), printed, fontsize=11)
        page.insert_text((50, 345), "Fig. 12. Estimated control error in the second trial.", fontsize=11)
        pdf.save(path)
    caption, lower_caption = _align(path, [
        _region("caption", printed, label="Fig. 11"),
        _region("caption", "Fig. 12. Estimated control error in the second trial.", label="Fig. 12"),
    ])
    first_box = [.08, .1, .9, caption["bbox"][1] - .01]
    lower_box = [.08, caption["bbox"][3] + .009, .9, lower_caption["bbox"][1] - .01]
    layout_regions = [{"kind": "figure", "bbox": box} for box in (first_box, lower_box)]
    lower_figure = {**layout_regions[1], "label": "Fig. 12", "bbox_source": "structure"}
    saved = {**_region("figure", "", label="Fig. 11", bbox=[0, 0, 1, 1]), "page_index": 0,
             "bbox_source": "page", "caption": "Fig. 11. Degraded older caption transcription.",
             "caption_bbox": caption["bbox"], "caption_region_id": caption["region_id"], "caption_page_index": 0}
    page = {"page_index": 0, "structure_regions": layout_regions, "regions": [caption, lower_caption, lower_figure]}
    assert repair_material_crops(path, [page], [saved])
    assert saved["bbox"] == first_box and saved["crop_available"]


def test_independent_artwork_keeps_axes_outside_a_native_bitmap(monkeypatch):
    from open_webui.utils.library import geometry

    inner = {"kind": "figure", "bbox": [.2, .17, .8, .49]}
    outer = {"kind": "figure", "bbox": [.18, .12, .82, .495], "confidence": .51}
    caption = {"bbox": [.1, .5, .9, .55], "bbox_source": "text_layer"}
    monkeypatch.setattr(geometry, "_native_artwork", lambda *_: [inner])
    matched = geometry._figure_match(None, {"label": "Fig. 5"}, caption, [outer], [inner], [])
    assert matched["bbox"] == outer["bbox"]


def test_scan_pages_serialize_mupdf_ocr(tmp_path, monkeypatch):
    monkeypatch.setenv("LIBRARY_OCR_TESSDATA", str(tmp_path))
    (tmp_path / "eng.traineddata").touch()
    ready = Barrier(2)
    backend = Lock()

    class ScanPage:
        def get_text(self):
            return ""

        def get_image_info(self):
            ready.wait(timeout=5)
            return [{}]

        def get_textpage_ocr(self, **kwargs):
            assert backend.acquire(blocking=False), "Leptonica cannot run two OCR calls at once"
            try:
                # Give the other page a chance to reach the OCR backend.
                from time import sleep
                sleep(.05)
                return self
            finally:
                backend.release()

    pages = [ScanPage(), ScanPage()]
    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(source_text.ocr_textpage, pages))
    assert results == pages


def test_native_text_corrects_bad_model_boxes_without_changing_evidence_or_bilingual_content(tmp_path):
    path = tmp_path / "columns.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=400, height=500)
        page.insert_text((25, 50), "LEFT source evidence.")
        page.insert_text((225, 50), "RIGHT source evidence.")
        pdf.save(path)
    regions = [_region("paragraph", "LEFT source evidence."), _region("paragraph", "RIGHT source evidence.")]
    original = deepcopy(regions)
    ids = {r["text"]: r["region_id"] for r in guide._anchor_regions(regions, 0)}
    aligned = _align(path, regions)
    assert regions == original
    assert [r["text"] for r in aligned] == [r["text"] for r in regions]
    for item in aligned:
        assert item["region_id"] == ids[item["text"]]
        assert item["translation"] == "译文" + item["text"]
        assert item["geometry_status"] == "verified" and item["bbox_source"] == "text_layer"
        assert item["bbox"][1] < .11 and item["bbox"][3] < .11
        assert item["model_bbox"] == original[0]["bbox"]
        assert item["source_text_extraction"] == "text_layer"
        assert item["source_lines"][0]["text"] == item["text"]
        assert all(word["bbox"][1] < .11 for word in item["source_lines"][0]["words"])
    recognized = guide.recognized({"id": "source", "user_id": "owner"}, {0: {"regions": aligned}}, "vision-test")
    assert recognized["blocks"][0]["meta"]["source_lines"] == aligned[0]["source_lines"]
    assert _align(path, aligned) == aligned


def test_native_table_uses_original_cell_borders_and_retains_numbers(tmp_path):
    path = tmp_path / "table.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=400, height=500)
        for x in (30, 180, 320):
            page.draw_line((x, 100), (x, 190))
        for y in (100, 130, 160, 190):
            page.draw_line((30, y), (320, y))
        for index, (name, value) in enumerate((("Method", "mm"), ("Baseline", "2.0"), ("Ours", "1.5"))):
            page.insert_text((40, 120 + index * 30), name)
            page.insert_text((190, 120 + index * 30), value)
        pdf.save(path)
    table = _region("table", "| Method | mm |\n|---|---|\n| Baseline | 2.0 |\n| Ours | 1.5 |")
    item = _align(path, [table])[0]
    assert item["bbox"] == [.075, .2, .8, .38]
    assert item["crop_available"] and item["text"] == table["text"]
    crop = layout.crop_page(path, 0, item["bbox"], max_pixels=600)
    image = pymupdf.Pixmap(base64.b64decode(crop["image"].split(",", 1)[1]))
    # The middle horizontal table border survives in the original PDF crop.
    assert max(image.pixel(image.width // 4, round(image.height / 3))) < 100


def test_two_equal_size_native_images_keep_their_own_caption_and_crop(tmp_path):
    path = tmp_path / "images.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=400, height=500)
        for x, color, number in ((20, (255, 0, 0), 1), (220, (0, 0, 255), 2)):
            image = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 10, 10), False)
            image.set_rect(image.irect, color)
            page.insert_image(pymupdf.Rect(x, 80, x + 150, 180), stream=image.tobytes("png"))
            page.insert_text((x, 195), f"Fig. {number}. Original image.")
        pdf.save(path)
    regions = []
    for number in (1, 2):
        regions += [_region("figure", "", label=f"Fig. {number}"),
                    _region("caption", f"Fig. {number}. Original image.", label=f"Fig. {number}")]
    aligned = _align(path, regions)
    figures = {r["label"]: r for r in aligned if r["kind"] == "figure"}
    assert all(item["crop_available"] for item in figures.values())
    assert figures["Fig. 1"]["bbox"][2] < figures["Fig. 2"]["bbox"][0]
    for label, color in (("Fig. 1", (255, 0, 0)), ("Fig. 2", (0, 0, 255))):
        crop = layout.crop_page(path, 0, figures[label]["bbox"], max_pixels=200)
        image = pymupdf.Pixmap(base64.b64decode(crop["image"].split(",", 1)[1]))
        assert image.pixel(image.width // 2, image.height // 2) == color


def test_adjacent_figures_with_independent_captions_stay_separate(tmp_path):
    path = tmp_path / "separate-figures.pdf"
    figures = [[.05, .12, .47, .32], [.53, .12, .95, .32]]
    captions = [[.05, .34, .47, .37], [.53, .34, .95, .37]]
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=400, height=500)
        page.insert_text((20, 182), "Fig. 1. Independent control")
        page.insert_text((212, 182), "Fig. 2. Separate experiment.")
        pdf.save(path)
    structure = [{"kind": "figure", "bbox": bbox} for bbox in figures] + [
        {"kind": "caption", "label": "figure_caption", "bbox": bbox} for bbox in captions]
    regions = [_region("figure", "", label="Fig. 1"), _region("figure", "", label="Fig. 2"),
               _region("caption", "Fig. 1. Independent control", label="Fig. 1"),
               _region("caption", "Fig. 2. Separate experiment.", label="Fig. 2")]
    aligned = _align(path, regions, structure)
    found = {region["label"]: region["bbox"] for region in aligned if region["kind"] == "figure"}
    assert found == {"Fig. 1": figures[0], "Fig. 2": figures[1]}


def test_stacked_figures_keep_each_printed_caption_when_both_are_close(tmp_path):
    path = tmp_path / "stacked-figures.pdf"
    figures = [[.06, .06, .64, .37], [.06, .448, .64, .82]]
    captions = [[.06, .379, .64, .431], [.06, .83, .64, .94]]
    texts = ["Fig. 1. Photographs of the apparatus.\nThe second line describes the top panels.",
             "Fig. 2. Experimental results for the two shelters."]
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=600, height=750)
        for figure, caption, text in zip(figures, captions, texts, strict=True):
            page.draw_rect(pymupdf.Rect([n * (600 if i % 2 == 0 else 750) for i, n in enumerate(figure)]), fill=(1, 0, 0))
            page.insert_text((36, caption[1] * 750 + 10), text, fontsize=10)
        pdf.save(path)
    structure = [{"kind": "figure", "bbox": box} for box in figures] + [
        {"kind": "caption", "label": "figure_caption", "bbox": box} for box in captions]
    regions = [region for index, text in enumerate(texts, start=1) for region in
               (_region("figure", "", label=f"Fig. {index}"), _region("caption", text, label=f"Fig. {index}"))]
    aligned = _align(path, regions, structure)
    assert {item["label"]: item["bbox"] for item in aligned if item["kind"] == "figure"} == {
        "Fig. 1": figures[0], "Fig. 2": figures[1]}


def test_full_width_flowchart_and_next_column_figure_have_independent_captions():
    from open_webui.utils.library.geometry import _figure_match

    wide = {"kind": "figure", "bbox": [.09, .07, .90, .125]}
    narrow = {"kind": "figure", "bbox": [.56, .150, .86, .237]}
    captions = [{"kind": "caption", "label": "figure_caption", "bbox_source": "text_layer", "bbox": box}
                for box in ([.08, .133, .92, .144], [.51, .242, .92, .279])]
    structural = [wide, narrow, *captions]
    for caption, expected in zip(captions, (wide, narrow)):
        assert _figure_match(None, expected, caption, structural, [], []) == expected


def test_legacy_tex_footnote_marker_matches_native_note_without_merging_another_marker(monkeypatch):
    from types import SimpleNamespace
    from open_webui.utils.library import reader_notes

    note = {"id": "native-1", "marker": "1", "page_index": 5, "kind": "footnote", "text": "Source text."}
    monkeypatch.setattr(reader_notes, "get_document_path", lambda document: "fixture")
    monkeypatch.setattr(reader_notes, "_native_page_notes", lambda *args: (note, {**note, "marker": "2", "id": "native-2"}))
    block = SimpleNamespace(id="editable", kind="footnote", text="$^{1}$Source text.", bbox=None, meta={})
    body, notes = reader_notes.partition_page(SimpleNamespace(sha256="a", parse_version="v"), 5, [block], {})
    assert not body and [(n["id"], n["marker"]) for n in notes] == [("editable", "1"), ("native-2", "2")]


def test_reader_uses_saved_regions_and_preserves_numbered_scientific_notes(monkeypatch):
    from types import SimpleNamespace
    from open_webui.utils.library import reader_notes

    def note(id, text, marker):
        return dict(id=id, page_index=0, kind="footnote", text=text, marker=marker)

    a, b = "Two numbered scientific results.", "A second scientific measurement."
    ref = "[1] A. Author. The shape of a field. Journal (2026)."
    meta = [{"region_id": "address", "metadata_type": "affiliations", "text": "¹X. ²Centre de recherche, Lyon."},
            {"region_id": "email", "metadata_type": "correspondence", "text": "*Contact: x@example.org"}]
    native = (note("joined", "Centre de recherche, Lyon. *Contact: x@example.org", "2"),
              note("bibliography", ref[:37], "[1]"), note("pdf-a", a, "2"), note("pdf-b", b, "4"))
    monkeypatch.setattr(reader_notes, "get_document_path", lambda _: "fixture")
    monkeypatch.setattr(reader_notes, "_native_page_notes", lambda *args: native)
    rows = [SimpleNamespace(id=id, kind=kind, text=text, bbox=None, meta={})
            for id, kind, text in [("ref", "reference", ref), ("a", "footnote", "$^2$" + a),
                                   ("b", "footnote", "^4 " + b)]]
    body, notes = reader_notes.partition_page(SimpleNamespace(sha256="a", parse_version="v"), 0,
                                             iter(rows), {"metadata_regions": meta})
    assert [r.id for r in body] == ["ref"]
    assert [(n["id"], n["kind"]) for n in notes] == [
        ("address", "metadata"), ("email", "metadata"), ("a", "footnote"), ("b", "footnote")]


def test_native_vector_panels_follow_a_side_caption_without_taking_the_prose(tmp_path):
    path = tmp_path / "side-caption.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=400, height=500)
        page.draw_rect(pymupdf.Rect(28, 90, 125, 217), fill=(1, 0, 0))
        page.draw_rect(pymupdf.Rect(145, 90, 244, 217), fill=(0, 0, 1))
        page.insert_text((256, 110), "Fig. 1. Trend by group.\n(a) Group A.\n(b) Group B.", fontsize=9)
        page.insert_text((35, 244), "Body text begins beneath the figure and runs across the width of the page.")
        pdf.save(path)
    regions = [_region("figure", "", label="Fig. 1"), _region("caption", "Fig. 1. Trend by group. (a) Group A. (b) Group B.", label="Fig. 1")]
    figure, = [item for item in _align(path, regions) if item["kind"] == "figure"]
    assert figure["crop_available"]
    assert figure["bbox"] == [.07, .18, .61, .434]


def test_equation_numbers_select_source_formulas_even_when_model_order_is_wrong(tmp_path):
    path = tmp_path / "formulas.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=400, height=500)
        page.insert_text((310, 130), "(1)")
        page.insert_text((310, 270), "(2)")
        pdf.save(path)
    regions = [_region("formula", r"\\sum x_i \\tag{2}", label="(2)"),
               _region("formula", r"\\int f(x) \\tag{1}", label="(1)")]
    source = [{"kind": "formula", "bbox": [.2, .22, .7, .28], "confidence": .99},
              {"kind": "formula", "bbox": [.2, .50, .7, .56], "confidence": .99}]
    aligned = _align(path, regions, source)
    assert [r["label"] for r in aligned] == ["(1)", "(2)"]
    assert aligned[0]["bbox"][1] == .22 and aligned[1]["bbox"][1] == .50
    assert all(r["crop_available"] and r["bbox"][2] > .8 for r in aligned)


def test_printed_equation_numbers_recover_wide_and_shared_formula_crops(tmp_path):
    path = tmp_path / "numbered-formulas.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=400, height=500)
        page.insert_text((364, 150), "(1)")
        page.insert_text((364, 270), "(2)")
        page.insert_text((364, 283), "(3)")
        page.insert_text((60, 410), "For details see (1).")
        pdf.save(path)
    structure = [
        {"kind": "formula", "bbox": [.12, .27, .39, .305]},
        {"kind": "formula", "bbox": [.12, .51, .43, .572]},
        {"kind": "caption", "label": "formula_caption", "bbox": [.9, .27, .96, .31]},
        {"kind": "caption", "label": "formula_caption", "bbox": [.9, .516, .96, .543]},
        {"kind": "caption", "label": "formula_caption", "bbox": [.9, .545, .96, .573]},
    ]
    regions = [_region("formula", r"\frac{a}{b} \tag{1}", label="(1)"),
               _region("formula", r"\begin{aligned} x=y\\a=b \end{aligned}", label="(2), (3)")]
    for item in _align(path, regions, structure):
        assert item["crop_available"]
        assert item["bbox"][0] == .12 and item["bbox"][2] > .93
    saved = [{**item, "page_index": 0, "bbox_source": "page"} for item in regions]
    assert repair_material_crops(path, [{"page_index": 0, "structure_regions": structure}], saved)
    assert all(item["geometry_status"] == "verified" for item in saved)
    assert not repair_material_crops(path, [{"page_index": 0, "structure_regions": structure}], saved)


def test_equation_number_cannot_take_another_columns_formula(tmp_path):
    path = tmp_path / "two-column-formulas.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=400, height=500)
        page.insert_text((178, 150), "(1)")
        page.insert_text((364, 150), "(2)")
        pdf.save(path)
    structure = [
        {"kind": "formula", "bbox": [.08, .27, .32, .305]},
        {"kind": "caption", "label": "formula_caption", "bbox": [.44, .27, .5, .31]},
        {"kind": "caption", "label": "formula_caption", "bbox": [.9, .27, .96, .31]},
    ]
    regions = [_region("formula", r"x=z \tag{1}", label="(1)"), _region("formula", r"a=b \tag{2}", label="(2)")]
    found = {item["label"]: item for item in _align(path, regions, structure)}
    assert found["(1)"]["crop_available"]
    assert found["(2)"]["geometry_status"] == "page_only"


@pytest.mark.parametrize("printed", ["(11)", "See (11)"])
def test_saved_formula_requires_a_standalone_number_in_an_unlabelled_caption(tmp_path, printed):
    path = tmp_path / "legacy-formula-layout.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=400, height=500)
        page.insert_text((350, 150), printed, fontsize=8)
        pdf.save(path)
    layout = [{"kind": "formula", "bbox": [.12, .27, .4, .305]},
              {"kind": "caption", "bbox": [.87, .285, .96, .309]}]
    saved = {**_region("formula", r"x = y \tag{11}", label="(11)"), "page_index": 0,
             "bbox": [0, 0, 1, 1], "bbox_source": "page", "geometry_status": "page_only",
             "crop_available": False, "crop_repair": "formula-crops-v1"}
    pages = [{"page_index": 0, "structure_regions": layout}]
    assert repair_material_crops(path, pages, [saved])
    if printed == "(11)":
        assert saved["geometry_status"] == "verified"
        assert saved["bbox"][:2] == [.12, .27]
        with pymupdf.open(path) as pdf:
            number, = pdf[0].search_for(printed)
        assert saved["bbox"][2] == round(number.x1 / 400, 6)
    else:
        assert saved["geometry_status"] == "page_only"
        assert not saved["crop_available"]
    assert not repair_material_crops(path, pages, [saved])


def test_disordered_native_caption_blocks_recover_the_labelled_figure(tmp_path):
    path = tmp_path / "split-figure-caption.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=400, height=500)
        page.draw_rect(pymupdf.Rect(40, 70, 175, 195), fill=(1, 0, 0))
        page.draw_rect(pymupdf.Rect(218, 70, 373, 195), fill=(0, 0, 1))
        page.insert_text((252, 211), "Comparison of two paths.", fontsize=8)
        page.insert_text((218, 212), "Fig. 8.", fontsize=9)
        pdf.save(path)
    structure = [
        {"kind": "figure", "bbox": [.1, .14, .438, .39]},
        {"kind": "figure", "bbox": [.545, .14, .933, .39]},
        {"kind": "caption", "label": "figure_caption", "bbox": [.542, .4, .88, .43]},
    ]
    figure = {**_region("figure", "", label="Fig. 8"), "page_index": 0, "bbox_source": "page", "crop_repair": "figure-crops-v4",
              "caption": "Fig. 8. Comparison of two paths.", "caption_page_index": 0, "caption_bbox": [0, 0, 1, 1]}
    assert repair_material_crops(path, [{"page_index": 0, "structure_regions": structure}], [figure])
    assert figure["bbox"] == structure[1]["bbox"]


def test_saved_algorithm_crop_includes_a_wrapped_native_heading(tmp_path):
    path = tmp_path / "algorithm-heading.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=400, height=500)
        for y in [48, 86, 132]:
            page.draw_line((55, y), (280, y))
        page.insert_text((60, 57), "Algorithm 1: A heading that wraps", fontsize=8)
        page.insert_text((60, 69), "over two lines", fontsize=8)
        page.insert_text((67, 96), "1: Initialise x", fontsize=8)
        page.insert_text((67, 111), "2: Compute y", fontsize=8)
        page.insert_text((67, 130), "3: Return x + y", fontsize=8)
        pdf.save(path)
    algorithm = {**_region("algorithm", "", label="Algorithm 1"), "page_index": 0,
                 "bbox_source": "page", "crop_repair": "algorithm-crops-v1"}
    assert repair_material_crops(path, [{"page_index": 0}], [algorithm])
    assert algorithm["geometry_status"] == "verified"
    assert algorithm["bbox"] == [.1375, .096, .7, .264]


@pytest.mark.parametrize("setup", ["Initial:", "Input:", "Require:", "Unrelated prose"])
def test_ruled_algorithm_preserves_numbered_body_and_unnumbered_setup(tmp_path, setup):
    path = tmp_path / "algorithm-with-setup.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=400, height=500)
        for y in (48, 64, 172):
            page.draw_line((55, y), (280, y))
        page.insert_text((60, 57), "Algorithm 1: Select the path", fontsize=8)
        page.insert_text((60, 74), f"{setup} read the configuration", fontsize=8)
        page.insert_text((75, 86), "and the initial measurements", fontsize=8)
        page.insert_text((60, 98), "Output: selected path", fontsize=8)
        for number, y in enumerate((110, 122, 134, 146, 158, 170), 1):
            page.insert_text((57, y), f"{number}: Evaluate the path", fontsize=8)
        page.insert_text((60, 185), "The next paragraph begins here.", fontsize=8)
        pdf.save(path)

    page_info = {"page_index": 0}
    regions = _align(path, [_region("algorithm", "", label="Algorithm 1")])
    saved = [{**regions[0], "bbox": [0, 0, 1, 1], "bbox_source": "page", "crop_available": False,
              "geometry_status": "page_only", "crop_repair": "algorithm-crops-v2"}]
    restored, = guide.prepare_page_materials(path, page_info, saved)
    assert restored["region_id"] == regions[0]["region_id"]
    if setup == "Unrelated prose":
        assert regions[0]["geometry_status"] == restored["geometry_status"] == "page_only"
    else:
        assert regions[0]["bbox"] == restored["bbox"] == [.1375, .096, .7, .344]
        assert regions[0]["geometry_status"] == restored["geometry_status"] == "verified"
    assert guide.prepare_page_materials(path, page_info, [restored]) == [restored]


def test_unmatched_or_ambiguous_materials_use_page_links_without_unverified_crops(tmp_path):
    path = tmp_path / "scan.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=400, height=500)
        image = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 25), False)
        image.clear_with(255)
        page.insert_image(page.rect, stream=image.tobytes("png"))
        pdf.save(path)
    regions = [_region("figure", "", label="Fig. 1"), _region("algorithm", "Unmatched algorithm")]
    aligned = _align(path, regions)
    assert all(r["bbox"] == [0, 0, 1, 1] and r["bbox_source"] == "page" for r in aligned)
    assert all(not r["crop_available"] for r in aligned)
    assert all(not m["crop_available"] for m in guide.materials({0: {"regions": aligned}}))
    ambiguous = _align(path, [_region("figure", "", label="Fig. 1"), _region("figure", "", label="Fig. 2")],
                       [{"kind": "figure", "bbox": [.1, .1, .4, .3], "confidence": .99},
                        {"kind": "figure", "bbox": [.6, .5, .9, .8], "confidence": .99}])
    assert all(not r["crop_available"] for r in ambiguous)


@pytest.mark.parametrize("hint, competing, verified", [
    ([.18, .2, .72, .415], False, True),
    ([.18, .2, .72, .415], True, False),
    ([0, 0, 1, 1], False, False),
    (None, False, False),
])
def test_uncaptioned_figure_uses_single_native_image_with_matching_recognition_box(tmp_path, hint, competing, verified):
    path = tmp_path / "uncaptioned-artwork.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=400, height=500)
        diagram = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 20), False)
        diagram.clear_with(80)
        page.insert_image((80, 100, 280, 200), pixmap=diagram)
        page.insert_image((320, 410, 380, 440), pixmap=diagram)
        if competing:
            page.insert_image((210, 126, 260, 151), pixmap=diagram)
        pdf.save(path)
    layout = [{"kind": "figure", "bbox": [.5, .12, .58, .14]}]
    fresh = _align(path, [_region("figure", "", bbox=hint or [0, 0, 1, 1])], layout)
    assert fresh[0]["crop_available"] is verified
    saved = {**fresh[0], "bbox": [0, 0, 1, 1], "bbox_source": "page", "geometry_status": "page_only",
             "crop_available": False, "crop_repair": "figure-crops-v5"}
    if hint is None:
        saved.pop("model_bbox")
    restored, = guide.prepare_page_materials(path, {"page_index": 0, "structure_regions": layout}, [saved])
    assert restored["region_id"] == saved["region_id"]
    assert restored["crop_available"] is verified
    assert restored["bbox"] == ([.2, .2, .7, .4] if verified else [0, 0, 1, 1])


@pytest.mark.parametrize("hint, verified", [([.18, .18, .75, .37], True), ([0, 0, 1, 1], False)])
def test_graphical_abstract_is_not_confused_with_disjoint_journal_thumbnail(tmp_path, hint, verified):
    path = tmp_path / "graphical-abstract.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=400, height=500)
        image = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 20), False)
        image.clear_with(80)
        page.insert_image((80, 100, 280, 200), pixmap=image)
        page.insert_image((320, 410, 380, 440), pixmap=image)
        pdf.save(path)
    layout = [{"kind": "figure", "bbox": [.2, .2, .7, .4], "confidence": .85},
              {"kind": "figure", "bbox": [.8, .82, .95, .88], "confidence": .7}]
    fresh = _align(path, [_region("figure", "", bbox=hint)], layout)
    assert fresh[0]["crop_available"] is verified
    saved = {**fresh[0], "bbox": [0, 0, 1, 1], "bbox_source": "page", "geometry_status": "page_only",
             "crop_available": False, "crop_repair": "figure-crops-v6"}
    restored, = guide.prepare_page_materials(path, {"page_index": 0, "structure_regions": layout}, [saved])
    assert restored["region_id"] == saved["region_id"] and restored["crop_available"] is verified
    assert restored["bbox"] == ([.2, .2, .7, .4] if verified else [0, 0, 1, 1])


def test_saved_material_uses_next_page_caption_without_changing_crop_or_item_order():
    pages = [{"page_index": 0, "regions": guide._anchor_regions([
        {**_region("figure", "", bbox=[.1, .1, .9, .8]), "material": True, "geometry_status": "verified"},
        _region("caption", "(caption on next page)", bbox=[.7, .82, .95, .86]),
    ], 0)}, {"page_index": 1, "regions": guide._anchor_regions([
        _region("caption", "Fig. 1. Scientific results.", label="Fig. 1", bbox=[.1, .1, .9, .2]),
    ], 1)}]
    current, = guide.materials({page["page_index"]: page for page in pages})
    saved = {**current, "label": "", "caption": "(caption on next page)", "caption_page_index": 0,
             "caption_region_id": pages[0]["regions"][1]["region_id"], "crop_repair": "figure-crops-v6"}
    assert repair_material_crops("unused.pdf", pages, [saved])
    assert saved["region_id"] == current["region_id"] and saved["bbox"] == current["bbox"]
    assert saved["label"] == "Fig. 1" and saved["caption"] == "Fig. 1. Scientific results."
    assert saved["caption_page_index"] == 1 and saved["caption_region_id"] == current["caption_region_id"]
    assert not repair_material_crops("unused.pdf", pages, [saved])


def test_text_alignment_uses_unrotated_cropbox_coordinates(tmp_path):
    path = tmp_path / "rotated.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=400, height=500)
        page.insert_text((100, 150), "CropBox original evidence.")
        page.set_cropbox(pymupdf.Rect(50, 75, 350, 475))
        page.set_rotation(90)
        pdf.save(path)
    item = _align(path, [_region("paragraph", "CropBox original evidence.")])[0]
    assert item["bbox_source"] == "text_layer"
    assert item["bbox"][0] == pytest.approx(1 / 6, abs=1e-6)
    assert .15 < item["bbox"][1] < .19
    with pymupdf.open(path) as pdf:
        assert pdf[0].rotation == 90


def test_one_paragraph_matches_across_bold_lead_in_and_native_greek_math(tmp_path):
    path = tmp_path / "fragmented.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=400, height=500)
        page.insert_text((30, 70), "Example 1. A bold lead-in.", fontname="hebo")
        page.insert_text((30, 86), "The method continues with normal text.")
        page.insert_text((30, 110), "The parameter is ", fontname="helv")
        page.insert_text((115, 110), "l", fontname="symb")
        page.insert_text((122, 110), ".", fontname="helv")
        pdf.save(path)
    source = [{"kind": "paragraph", "bbox": [.05, .11, .9, .19], "confidence": .99}]
    item = _align(path, [_region("paragraph", "Example 1. A bold lead-in. The method continues with normal text.")], source)[0]
    assert item["geometry_status"] == "verified" and len(item["source_lines"]) == 2
    from open_webui.utils.library.geometry import _key
    assert _key(r"The parameter is $\lambda$.") == _key("The parameter is λ.")


def test_graph_axes_are_not_published_as_a_sparse_table(tmp_path):
    from open_webui.utils.library.parse import page_tables

    path = tmp_path / "graph.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=400, height=500)
        for y in (100, 140, 180):
            page.draw_line((30, y), (250, y))
        for x in (30, 140, 250):
            page.draw_line((x, 100), (x, 180))
        page.insert_text((35, 120), "x axis")
        pdf.save(path)
    with pymupdf.open(path) as pdf:
        tables, _ = page_tables(pdf[0], [], 400, 500)
        assert tables == []


def test_formula_detail_builder_increases_resolution_with_no_extra_model_request(tmp_path):
    import asyncio
    import json

    path = tmp_path / "tiny-equation.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=400, height=500)
        page.insert_text((100, 200), "x2 = x1 squared", fontsize=8)
        pdf.save(path)
    page = {"page_index": 0, "width": 400, "height": 500,
            "structure_regions": [{"kind": "formula", "bbox": [.24, .38, .6, .41], "confidence": .99}]}
    calls = []

    async def complete(_model, _system, payload, *, images):
        calls.append((json.loads(payload), images))
        return {"text": json.dumps({"regions": [{"kind": "formula", "bbox": [240, 380, 600, 410],
                                                 "text": "x_2 = x_1^2", "translation": "x_2 = x_1^2"}]}), "usage": {}}

    asyncio.run(guide._read(path, page, [[0, 0, 1, 1]], model_id="test", system="test", complete=complete, receipts=[]))
    assert len(calls) == 1 and len(calls[0][1]) == 2
    assert calls[0][0]["formula_details"][0]["native_glyphs"] == "x2 = x1 squared"
    detail = pymupdf.Pixmap(base64.b64decode(calls[0][1][1].split(",", 1)[1]))
    assert detail.width > 1000


def test_formula_details_select_small_glyphs_and_bound_supplemental_input(tmp_path):
    path = tmp_path / "several-equations.pdf"
    regions = []
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=400, height=500)
        for index, size in enumerate((6, 7, 8, 18)):
            baseline = 100 + index * 80
            page.insert_text((100, baseline), f"x = {index}", fontsize=size)
            regions.append({"kind": "formula", "bbox": [.24, (baseline - 20) / 500, .6, (baseline + 5) / 500],
                            "confidence": .99})
        pdf.save(path)
    details = guide.page_formula_details(path, {"page_index": 0, "structure_regions": regions}, [0, 0, 1, 1])
    assert len(details) == 2
    assert [detail["native_glyphs"] for detail in details] == ["x = 0", "x = 1"]
    assert sum(detail["pixels"] for detail in details) <= 1_000_000
    assert sum(detail["bytes"] for detail in details) <= 1024 * 1024
    assert all(detail["encoding"] == "png" and detail["pixel_exact"] for detail in details)
