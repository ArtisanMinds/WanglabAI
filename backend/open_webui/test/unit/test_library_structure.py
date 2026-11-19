"""Source preservation when visual layout guides the native PDF engine."""

import httpx
import pymupdf

from open_webui.utils.library import structure
from open_webui.utils.library.parse import parse_pdf


def _borderless_pdf(path, *, rotated=False):
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=600, height=800)
        page.insert_text((40, 70), "A source heading", fontsize=18)
        for row, values in enumerate([
            ["Method", "Count", "Recall"], ["Hybrid", "1729", "0.91"], ["Control", "2843", "0.72"]
        ]):
            for column, text in enumerate(values):
                page.insert_text(([40, 235, 435][column], 220 + row * 30), text, fontsize=12)
        page.insert_text((40, 360), "Unrelated source evidence stays intact.", fontsize=12)
        if rotated:
            page.set_rotation(90)
        pdf.save(path)


def test_visual_table_restores_rows_without_changing_source_evidence(tmp_path, monkeypatch):
    path = tmp_path / "borderless.pdf"
    _borderless_pdf(path)
    monkeypatch.delenv("LIBRARY_STRUCTURE_URL", raising=False)
    native = parse_pdf(path, document_id="fixture", user_id="owner")
    assert not any(block["kind"] == "table" for block in native["blocks"])
    regions = [
        {"kind": "heading", "bbox": [0.06, 0.05, 0.7, 0.1], "confidence": .95},
        {"kind": "table", "bbox": [0.05, 0.25, 0.85, 0.36], "confidence": .96},
    ]
    monkeypatch.setenv("LIBRARY_STRUCTURE_URL", "http://local-layout")
    monkeypatch.setattr(structure, "page_regions", lambda page: regions)
    parsed = parse_pdf(path, document_id="fixture", user_id="owner")
    table = next(block for block in parsed["blocks"] if block["kind"] == "table")
    assert table["text"] == "| Method | Count | Recall |\n| --- | --- | --- |\n| Hybrid | 1729 | 0.91 |\n| Control | 2843 | 0.72 |"
    assert (table["meta"]["rows"], table["meta"]["columns"]) == (3, 3)
    assert len(table["meta"]["cells"]) == 9
    for text in ("A source heading", "Unrelated source evidence stays intact."):
        original = next(block for block in native["blocks"] if block["text"] == text)
        guided = next(block for block in parsed["blocks"] if block["text"] == text)
        assert guided["bbox"] == original["bbox"]
        assert guided["meta"]["spans"] == original["meta"]["spans"]
    assert parsed["blocks"][0]["kind"] == "heading"
    assert parsed["metadata"]["structure_status"] == "ready"
    rotated_path = tmp_path / "rotated.pdf"
    _borderless_pdf(rotated_path, rotated=True)
    rotated = parse_pdf(rotated_path, document_id="fixture", user_id="owner")
    assert rotated["pages"][0]["rotation"] == 90
    assert [(b["text"], b["bbox"]) for b in rotated["blocks"]] == [(b["text"], b["bbox"]) for b in parsed["blocks"]]


def test_structure_outage_falls_back_once_for_the_whole_native_document(tmp_path, monkeypatch):
    path = tmp_path / "three-pages.pdf"
    with pymupdf.open() as pdf:
        for index in range(3):
            pdf.new_page().insert_text((40, 80), f"Native evidence page {index}.")
        pdf.save(path)
    monkeypatch.setenv("LIBRARY_STRUCTURE_URL", "http://unavailable-layout")
    calls = []

    def unavailable(page):
        calls.append(page.number)
        raise httpx.ConnectError("unavailable")

    monkeypatch.setattr(structure, "page_regions", unavailable)
    parsed = parse_pdf(path, document_id="fallback", user_id="owner")
    assert calls == [0]
    assert [b["text"] for b in parsed["blocks"]] == [f"Native evidence page {i}." for i in range(3)]
    assert parsed["metadata"]["structure_status"] == "unavailable"
    assert parsed["metadata"]["structure_failure"] == "structure_unavailable"
    assert all(page["extraction"] == "text_layer" for page in parsed["pages"])
    assert ":native:" in parsed["parse_version"]
    assert all(block["parse_version"] == parsed["parse_version"] for block in parsed["blocks"])
    monkeypatch.setattr(structure, "page_regions", lambda page: [])
    recovered = parse_pdf(path, document_id="fallback", user_id="owner")
    assert ":cuda:" in recovered["parse_version"]
    assert [b["text"] for b in parsed["blocks"]] == [b["text"] for b in recovered["blocks"]]
    assert {b["id"] for b in parsed["blocks"]}.isdisjoint(b["id"] for b in recovered["blocks"])
    assert recovered["parse_version"] == parse_pdf(path, document_id="fallback", user_id="owner")["parse_version"]
