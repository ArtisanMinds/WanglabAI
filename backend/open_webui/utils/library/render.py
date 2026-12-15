"""Typeset saved translations with original anchors and bounded continuation pages.

Formula crops and paired-page assembly follow PDFMathTranslate; OCR overlays
reuse its protected-region approach. MuPDF's Story provides the existing table
layout and pagination engine rather than a second PDF typesetting implementation.
"""
from __future__ import annotations

import asyncio
import html
import json
from pathlib import Path
import statistics
import sys

from open_webui.utils.library.geometry import distinct_regions
from open_webui.utils.library.text_spacing import add_cjk_latin_spacing
from open_webui.utils.library.translation_source import saved_source

RENDER_VERSION = "saved-blocks-mupdf-v3"


def _rect(box, width, height):
    import pymupdf
    if not isinstance(box, list) or len(box) != 4 or not all(isinstance(v, (int, float)) and 0 <= v <= 1 for v in box):
        raise ValueError("invalid_translation_anchor")
    rect = pymupdf.Rect(box[0] * width, box[1] * height, box[2] * width, box[3] * height)
    if rect.is_empty:
        raise ValueError("invalid_translation_anchor")
    return rect


def _paragraph_html(translation, block, page, archive):
    import pymupdf
    from open_webui.utils.library.model_gateway import table_rows
    text = translation["translation"]
    images = {}
    for index, formula in enumerate((block.get("meta") or {}).get("formulas", [])):
        value = formula.get("text", "")
        if not value or value not in text or not formula.get("bbox"):
            continue
        rect = _rect(formula["bbox"], page.cropbox.width, page.cropbox.height)
        pixmap = page.get_pixmap(matrix=pymupdf.Matrix(3, 3), clip=rect, alpha=False, annots=False)
        name = f"formula-{block['id']}-{index}.png"
        archive.add((pixmap.tobytes("png"), name))
        placeholder = f"WANGHLIBFORMULA{index}TOKEN"
        if placeholder in text:
            raise ValueError("formula_placeholder_collision")
        text = text.replace(value, placeholder)
        images[placeholder] = f'<img src="{name}" width="{rect.width:.3f}" height="{rect.height:.3f}" style="vertical-align:middle">'
    def escaped(value):
        output = html.escape(add_cjk_latin_spacing(value)).replace("\n", " ")
        for placeholder, image in images.items():
            output = output.replace(placeholder, image)
        return output
    if block.get("kind") == "table":
        rows = table_rows(text)
        return "<table>" + "".join("<tr>" + "".join(
            f"<td>{escaped(cell)}</td>" for cell in row) + "</tr>" for row in rows) + "</table>"
    return f"<div>{escaped(text)}</div>"


def _available_rect(block, blocks, page, protected):
    """Use whitespace below this paragraph without crossing a column or figure."""
    import pymupdf
    rect = _rect(block["bbox"], page.cropbox.width, page.cropbox.height)
    bottom = page.cropbox.height - 20
    for other in blocks:
        if other["id"] == block["id"]:
            continue
        area = _rect(other["bbox"], page.cropbox.width, page.cropbox.height)
        overlap = min(rect.x1, area.x1) - max(rect.x0, area.x0)
        if overlap > min(rect.width, area.width) * 0.1 and area.y0 >= rect.y1 - 1:
            bottom = min(bottom, area.y0 - 2)
    for area in protected:
        if min(rect.x1, area.x1) > max(rect.x0, area.x0) and area.y0 >= rect.y1 - 1:
            bottom = min(bottom, area.y0 - 2)
    return pymupdf.Rect(rect.x0, rect.y0, rect.x1, max(rect.y1, bottom))


def _scan_anchor(page, rect, protected):
    """Use a complete local ink crop, or keep the original and paginate below.

    This reuses MuPDF raster clipping and Pillow's bounding-box operation. It
    does not attempt another OCR or guess text outside the recognized region.
    """
    import pymupdf
    from PIL import Image, ImageOps
    clip = (rect + (-12, -12, 12, 12)) & pymupdf.Rect(0, 0, page.cropbox.width, page.cropbox.height)
    if any((clip & area).get_area() > 1 for area in protected):
        return None
    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(2, 2), clip=clip,
                             colorspace=pymupdf.csRGB, alpha=False, annots=False)
    image = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
    ink = ImageOps.grayscale(image).point(lambda value: 255 if value < 210 else 0)
    bounds = ink.getbbox()
    # Ink touching the search boundary may be truncated text, or an adjacent
    # region. Leave it intact rather than whitewashing an estimated rectangle.
    if not bounds or min(bounds[0], bounds[1], image.width - bounds[2], image.height - bounds[3]) < 3:
        return None
    return pymupdf.Rect(clip.x0 + bounds[0] / 2 - 1, clip.y0 + bounds[1] / 2 - 1,
                        clip.x0 + bounds[2] / 2 + 1, clip.y0 + bounds[3] / 2 + 1)


def _continuation(body, archive, *, width, height, source_page, target_language):
    import pymupdf
    width, height = max(400, width), max(500, height)
    label = (f"第 {source_page} 页 · 译文续页" if target_language.lower().startswith("zh")
             else f"Source page {source_page} · Translation continued")
    story = pymupdf.Story(html=f"<header>{label}</header>" + body, user_css=(
        "body {font-family:sans-serif;font-size:11pt;line-height:1.3;} "
        "header {font-size:9pt;color:#666;margin:0 0 16pt;} "
        "table {border-collapse:collapse;width:100%;} td {border:0.5pt solid #888;padding:4pt;} "
        "div {margin:0 0 8pt;overflow-wrap:break-word;}"), archive=archive)
    def rectangle(number, filled):
        if number >= 200:
            raise ValueError("translation_continuation_too_large")
        media = pymupdf.Rect(0, 0, width, height)
        return media, media + (36, 36, -36, -36), None
    return story.write_with_links(rectangle)


def render_saved_translations(source_path: Path, blocks: list[dict], translations: list[dict],
                              mono_path: Path, dual_path: Path, layout: dict | None = None) -> dict:
    import pymupdf
    by_id = {block["id"]: block for block in blocks}
    if not translations:
        raise ValueError("no_saved_translations")
    selected = {}
    for translation in translations:
        bid = translation.get("block_id")
        block = by_id.get(bid)
        if not block or saved_source(translation) != block["text"] or bid in selected:
            raise ValueError("translation_source_mismatch")
        selected[bid] = translation
    by_id = {block["id"]: block for block in distinct_regions(blocks)}
    selected = {bid: value for bid, value in selected.items() if bid in by_id}
    regions = {page["page_index"]: page.get("regions", []) for page in (layout or {}).get("pages", [])}
    rendered, continued, continuation_details, unrendered, page_map = [], [], [], [], []
    continuations = {}
    with pymupdf.open(source_path) as original, pymupdf.open(source_path) as translated:
        plans, graphics_cache, page_archives, continuation_bodies = {}, {}, {}, {}
        try:
            for bid, translation in sorted(selected.items(), key=lambda item: (
                    by_id[item[0]]["page_index"], by_id[item[0]].get("kind") == "footnote",
                    by_id[item[0]].get("block_index", 0))):
                block = by_id[bid]
                index = block["page_index"]
                source_page = original[index]
                rotation = source_page.rotation
                source_page.set_rotation(0)
                try:
                    source_rect = _rect(block["bbox"], source_page.cropbox.width, source_page.cropbox.height)
                    # Equations are already preserved by the translation gateway;
                    # retaining original pixels avoids font or LaTeX substitution.
                    if block.get("kind") == "formula" and translation["translation"] == block["text"]:
                        rendered.append(bid)
                        continue
                    scan_overlay = (block.get("meta") or {}).get("extraction") == "vision"
                    graphics_key = (index, scan_overlay)
                    if graphics_key not in graphics_cache:
                        graphics = []
                        for item in source_page.get_image_info():
                            area = pymupdf.Rect(item["bbox"])
                            # An OCR page's full-page raster is the background,
                            # not a protected figure covering every paragraph.
                            if not scan_overlay or area.get_area() < source_page.cropbox.get_area() * 0.75:
                                graphics.append(area)
                        graphics.extend(item["rect"] for item in source_page.get_drawings() if item.get("fill") is not None)
                        graphics_cache[graphics_key] = graphics
                    protected = list(graphics_cache[graphics_key])
                    for region in regions.get(index, []):
                        if region.get("kind") in {"figure", "formula", "isolate_formula"}:
                            protected.append(_rect(region["bbox"], source_page.cropbox.width, source_page.cropbox.height))
                    blocked = any((source_rect & area).get_area() > 1 for area in protected)
                    continuation_reason = "protected_layout_region" if blocked else "translation_does_not_fit"
                    if scan_overlay and not blocked:
                        aligned = _scan_anchor(source_page, source_rect, protected)
                        if aligned is None:
                            blocked = True
                            continuation_reason = "recognition_anchor_uncertain"
                        else:
                            source_rect = aligned
                    sizes = [span["size"] for span in (block.get("meta") or {}).get("spans", []) if span.get("size", 0) > 0]
                    size = max(8, min(24, statistics.median(sizes) if sizes else 11))
                    archive = page_archives.setdefault(index, pymupdf.Archive())
                    body = _paragraph_html(translation, block, source_page, archive)
                    css = (f"body {{margin:0;padding:0;font-family:sans-serif;font-size:{size}pt;line-height:1.15}} "
                           "div {margin:0;padding:0;overflow-wrap:break-word;} table {border-collapse:collapse;width:100%;} "
                           "td {border:0.4pt solid #888;padding:2pt;}")
                    rect = source_rect
                    spare, scale = -1, 1
                    if not blocked:
                        with pymupdf.open() as scratch:
                            target = scratch.new_page(width=source_page.cropbox.width, height=source_page.cropbox.height)
                            spare, scale = target.insert_htmlbox(rect, body, css=css, archive=archive, scale_low=max(0.8, 8 / size))
                            if spare < 0:
                                same_page = [item for item in blocks if item["page_index"] == index]
                                rect = _available_rect(block, same_page, source_page, protected)
                                spare, scale = target.insert_htmlbox(rect, body, css=css, archive=archive, scale_low=max(0.8, 8 / size))
                    existing = plans.setdefault(index, [])
                    if spare < 0 or any((rect & plan[2]).get_area() > 1 for plan in existing):
                        # The original region stays intact. Saved translated text
                        # is fully paginated immediately after this source page.
                        continuation_bodies.setdefault(index, []).append((body, translation.get("target_language", "en")))
                        continued.append(bid)
                        continuation_details.append({"block_id": bid, "page_index": index, "reason": continuation_reason})
                    else:
                        existing.append((bid, source_rect, rect, body, css, archive, scale))
                finally:
                    source_page.set_rotation(rotation)
            for index, bodies in continuation_bodies.items():
                source_page = original[index]
                extra = _continuation("".join(body for body, _ in bodies), page_archives[index],
                    width=source_page.cropbox.width, height=source_page.cropbox.height,
                    source_page=index + 1, target_language=bodies[0][1])
                continuations[index] = [extra]
            for index, page_plans in plans.items():
                page = translated[index]
                rotation = page.rotation
                page.set_rotation(0)
                try:
                    for _, source_rect, rect, *_ in page_plans:
                        # White rectangles mask recognized scan text while leaving
                        # surrounding scan pixels and diagrams untouched.
                        page.add_redact_annot(source_rect, fill=(1, 1, 1))
                    page.apply_redactions(images=0, graphics=0, text=0)
                    for bid, _, rect, body, css, archive, scale in page_plans:
                        spare, _ = page.insert_htmlbox(rect, body, css=css, archive=archive, scale_low=max(0, scale - 0.001))
                        if spare < 0:
                            raise ValueError("translation_layout_changed")
                        rendered.append(bid)
                finally:
                    page.set_rotation(rotation)
            missing = sorted(set(by_id) - set(selected))
            unrendered.extend({"block_id": bid, "reason": "translation_not_available"} for bid in missing)
            mono_path.parent.mkdir(parents=True, exist_ok=True)
            with pymupdf.open() as mono, pymupdf.open() as dual:
                for index in range(len(original)):
                    mapping = {"source_page_index": index, "mono_page_index": len(mono),
                               "dual_original_page_index": len(dual), "dual_translation_page_index": len(dual) + 1,
                               "mono_continuation_page_indices": [], "dual_continuation_page_indices": []}
                    mono.insert_pdf(translated, from_page=index, to_page=index)
                    dual.insert_pdf(original, from_page=index, to_page=index)
                    dual.insert_pdf(translated, from_page=index, to_page=index)
                    for extra in continuations.get(index, []):
                        mapping["mono_continuation_page_indices"].extend(range(len(mono), len(mono) + len(extra)))
                        mapping["dual_continuation_page_indices"].extend(range(len(dual), len(dual) + len(extra)))
                        mono.insert_pdf(extra)
                        dual.insert_pdf(extra)
                    # Keep the existing compact map for ordinary pages.
                    if not mapping["mono_continuation_page_indices"]:
                        mapping.pop("mono_continuation_page_indices")
                        mapping.pop("dual_continuation_page_indices")
                    page_map.append(mapping)
                mono.subset_fonts(); dual.subset_fonts()
                mono.save(mono_path, deflate=True, garbage=3)
                dual.save(dual_path, deflate=True, garbage=3)
        except BaseException:
            mono_path.unlink(missing_ok=True)
            dual_path.unlink(missing_ok=True)
            raise
        finally:
            for extra_pages in continuations.values():
                for extra in extra_pages:
                    extra.close()
    return {"version": RENDER_VERSION, "status": "ready" if not unrendered else "partial",
            "rendered_block_ids": rendered, "continued_block_ids": continued,
            "continuations": continuation_details,
            "unrendered": unrendered, "page_map": page_map}


async def render_isolated(source_path, blocks, translations, mono_path, dual_path, layout=None):
    process = await asyncio.create_subprocess_exec(sys.executable, "-m", __name__, str(source_path), str(mono_path), str(dual_path),
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        payload = json.dumps({"blocks": blocks, "translations": translations, "layout": layout}).encode()
        output, _ = await asyncio.wait_for(process.communicate(payload), 300)
        if process.returncode:
            raise ValueError("pdf_render_failed")
        return json.loads(output)
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


if __name__ == "__main__":
    data = json.load(sys.stdin)
    print(json.dumps(render_saved_translations(Path(sys.argv[1]), data["blocks"], data["translations"],
        Path(sys.argv[2]), Path(sys.argv[3]), data.get("layout"))))
