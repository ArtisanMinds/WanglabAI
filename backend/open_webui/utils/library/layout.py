"""Page segmentation and source anchors shared by extraction, OCR and export.

Reading order uses recursive whitespace cuts. Crops keep the original page
coordinates, as PDFMathTranslate's OCR paragraph reconstruction does. This
module never downloads a model or creates a CUDA session; configured structure
recognition runs in the isolated local GPU service.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys

LAYOUT_VERSION = "doclayout-regions-v3"


def reading_order(items: list[dict], *, key="bbox", separate_footers=True) -> list[dict]:
    """Recursive XY cut: separate headings, then read each column top to bottom."""
    if len(items) <= 1:
        return items
    footer = [item for item in items if item[key][1] > 0.88 and item[key][3] - item[key][1] < 0.06]
    body = [item for item in items if item not in footer]
    if separate_footers and footer and body and any(item[key][3] < 0.8 for item in body):
        return reading_order(body, key=key, separate_footers=separate_footers) + sorted(footer, key=lambda item: (item[key][1], item[key][0]))
    def gaps(axis, members=items):
        intervals = sorted((item[key][axis], item[key][axis + 2]) for item in members)
        if not intervals:
            return []
        end, found = intervals[0][1], []
        for start, finish in intervals[1:]:
            if start > end:
                found.append((start - end, (start + end) / 2))
            end = max(end, finish)
        return found
    horizontal, vertical = gaps(1), gaps(0)
    xgap = max(vertical, default=(0, 0))
    ygap = max(horizontal, default=(0, 0))
    # Column gutters take priority over paragraph line gaps once no heading
    # spans across the columns. Both axes are already normalized to the page.
    if xgap[0] >= 0.018:
        axis, cut = 0, xgap[1]
    elif ygap[0] > 0.004:
        # A heading can span both columns. Prefer the gap that exposes the
        # largest column group, rather than a larger gap between body rows.
        def column_group(gap):
            before = [item for item in items if item[key][3] <= gap[1]]
            after = [item for item in items if item[key][1] >= gap[1]]
            score = max((len(group) for group in (before, after)
                         if max(gaps(0, group), default=(0, 0))[0] >= 0.018), default=0)
            return score, gap[0]
        axis, cut = 1, max(horizontal, key=column_group)[1]
    else:
        return sorted(items, key=lambda item: (round(item[key][1], 3), item[key][0]))
    first = [item for item in items if item[key][axis + 2] <= cut]
    second = [item for item in items if item[key][axis] >= cut]
    if not first or not second or len(first) + len(second) != len(items):
        return sorted(items, key=lambda item: (item[key][1], item[key][0]))
    return (reading_order(first, key=key, separate_footers=separate_footers)
            + reading_order(second, key=key, separate_footers=separate_footers))


def overlap_fraction(a, b):
    width = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    height = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    return width * height / max(1e-12, (a[2] - a[0]) * (a[3] - a[1]))


def merge_crop_regions(regions: list[dict], *, ordered=True) -> list[dict]:
    """Merge the same evidence seen in adjacent overlapping OCR crops."""
    import re
    merged = []
    for region in regions:
        normalized = re.sub(r"\s+", "", region.get("text", "")).casefold()
        duplicate = next((old for old in merged
            if old.get("kind") == region.get("kind")
            and old.get("label") == region.get("label")
            and re.sub(r"\s+", "", old.get("text", "")).casefold() == normalized
            and max(overlap_fraction(old["bbox"], region["bbox"]),
                    overlap_fraction(region["bbox"], old["bbox"])) > 0.45), None)
        if duplicate:
            # Keep the union without changing the coordinates in either crop receipt.
            box, other = duplicate["bbox"], region["bbox"]
            duplicate["bbox"] = [min(box[0], other[0]), min(box[1], other[1]),
                                 max(box[2], other[2]), max(box[3], other[3])]
        else:
            # A large paragraph may straddle two crop windows. Join only an
            # overlapping verbatim suffix/prefix, never two merely similar claims.
            joined = False
            if region.get("kind") in {"paragraph", "caption", "footnote", "table"}:
                for old in merged:
                    if old.get("kind") != region.get("kind") or overlap_fraction(old["bbox"], region["bbox"]) <= 0:
                        continue
                    left, right = old.get("text", ""), region.get("text", "")
                    overlap = next((size for size in range(min(len(left), len(right)), 11, -1)
                                    if left[-size:] == right[:size]), 0)
                    if not overlap:
                        continue
                    translation = None
                    if "translation" in old or "translation" in region:
                        first, last = old.get("translation", ""), region.get("translation", "")
                        translated_overlap = next((size for size in range(min(len(first), len(last)), 3, -1)
                                                   if first[-size:] == last[:size]), 0)
                        # A joined source must still have its complete matching translation.
                        # If independently translated halves have no verbatim overlap, keep
                        # both anchored pairs rather than silently losing the second half.
                        if (first or last) and not translated_overlap:
                            continue
                        translation = first + last[translated_overlap:] if translated_overlap else ""
                    old["text"] = left + right[overlap:]
                    if translation is not None:
                        old["translation"] = translation
                    old["bbox"] = [min(old["bbox"][0], region["bbox"][0]), min(old["bbox"][1], region["bbox"][1]),
                                   max(old["bbox"][2], region["bbox"][2]), max(old["bbox"][3], region["bbox"][3])]
                    old["formulas"] = [*old.get("formulas", []), *region.get("formulas", [])]
                    joined = True
                    break
            if not joined:
                merged.append(dict(region))
    return reading_order(merged) if ordered else merged


def crop_page(path, page_index: int, bbox=None, *, max_pixels=2200, max_scale=3.0, max_area=None) -> dict:
    """Render an unrotated original-page region; nothing is written to disk."""
    import base64
    import pymupdf
    with (pymupdf.open(stream=path, filetype="pdf") if isinstance(path, bytes) else pymupdf.open(path)) as pdf:
        page = pdf[page_index]
        page.set_rotation(0)
        width, height = page.cropbox.width, page.cropbox.height
        bbox = bbox or [0.0, 0.0, 1.0, 1.0]
        rect = pymupdf.Rect(bbox[0] * width, bbox[1] * height, bbox[2] * width, bbox[3] * height)
        if rect.is_empty or not all(0 <= x <= 1 for x in bbox):
            raise ValueError("invalid_recognition_crop")
        scale = min(max_scale, max_pixels / max(rect.width, rect.height))
        if max_area:
            scale = min(scale, (max_area / (rect.width * rect.height)) ** .5 * .999)
        pixmap = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), clip=rect,
                                 colorspace=pymupdf.csRGB, alpha=False, annots=False)
        return {"bbox": bbox, "width": pixmap.width, "height": pixmap.height,
                "blank": pixmap.is_unicolor and pixmap.pixel(0, 0) == (255, 255, 255),
                "image": "data:image/png;base64," + base64.b64encode(pixmap.tobytes("png")).decode()}


def encode_vision_image(crop: dict, *, max_bytes=4 * 1024 * 1024, allow_jpeg=True) -> dict:
    """Compress a request copy, preserving resolution and lossless pixels when practical.

    Scientific line art often compresses better as PNG. JPEG is considered only
    at high quality with full chroma resolution, and must save at least 15%.
    A byte ceiling reduces dimensions only after both encoders have been tried;
    it never repeatedly lowers JPEG quality. Source evidence remains untouched.
    """
    import base64
    from io import BytesIO
    from PIL import Image, ImageChops

    raw = base64.b64decode(crop["image"].split(",", 1)[1])
    with Image.open(BytesIO(raw)) as opened:
        original_format, original_mode = opened.format, opened.mode
        transparent = "A" in opened.getbands() or "transparency" in opened.info
        if transparent:
            rgba = opened.convert("RGBA")
            picture = Image.new("RGB", rgba.size, "white")
            picture.paste(rgba, mask=rgba.getchannel("A"))
        else:
            picture = opened.convert("RGB")
    original_size = picture.size
    for attempt in range(5):
        candidates = []
        if attempt == 0 and original_format == "PNG" and original_mode in {"RGB", "L"} and not transparent:
            candidates.append((raw, "png"))
        # Exact grayscale conversion only: colored figure channels must survive.
        red, green, blue = picture.split()
        if ImageChops.difference(red, green).getbbox() is None and ImageChops.difference(red, blue).getbbox() is None:
            png_picture = red
        else:
            png_picture = picture
        for codec in ("png", "jpeg") if allow_jpeg else ("png",):
            try:
                buffer = BytesIO()
                if codec == "png":
                    png_picture.save(buffer, format="PNG", optimize=True, compress_level=9)
                else:
                    picture.save(buffer, format="JPEG", quality=94, subsampling=0)
                candidates.append((buffer.getvalue(), codec))
            except (OSError, ValueError):
                # One unavailable encoder must not discard a usable PNG.
                continue
        if not candidates:
            raise ValueError("vision_image_encoding_failed")
        lossless = min((candidate for candidate in candidates if candidate[1] == "png"),
                       key=lambda candidate: len(candidate[0]), default=None)
        smallest = min(candidates, key=lambda candidate: len(candidate[0]))
        selected = (lossless if lossless and len(lossless[0]) <= max_bytes
                    and len(smallest[0]) >= .85 * len(lossless[0]) else smallest)
        if len(selected[0]) <= max_bytes:
            encoded, codec = selected
            return {**crop, "width": picture.width, "height": picture.height,
                    "bytes": len(encoded), "pixels": picture.width * picture.height,
                    "encoding": codec, "pixel_exact": codec == "png" and picture.size == original_size,
                    "image": "data:image/" + codec + ";base64," + base64.b64encode(encoded).decode()}
        # Keep high codec quality; cap oversized photographic/scan inputs by area.
        scale = min(.9, (max_bytes / len(smallest[0])) ** .5 * .95)
        picture = picture.resize((max(1, int(picture.width * scale)), max(1, int(picture.height * scale))),
                                 Image.Resampling.LANCZOS)
    raise ValueError("vision_image_byte_limit")


def vision_crop(path, page_index: int, bbox=None, *, max_pixels=2200, max_scale=3.0,
                max_area=4_000_000, max_bytes=4 * 1024 * 1024, allow_jpeg=True) -> dict:
    """Bound model inputs independently from the original lossless source crops."""
    crop = crop_page(path, page_index, bbox, max_pixels=max_pixels, max_scale=max_scale, max_area=max_area)
    return encode_vision_image(crop, max_bytes=max_bytes, allow_jpeg=allow_jpeg)


def page_crops(page: dict, *, max_width=850, max_height=1150) -> list[list[float]]:
    # Normal research pages fit one 2200px image. Oversized sheets are split
    # into overlapping crops, avoiding an unreadably downscaled full-page scan.
    width, height = page["width"], page["height"]
    cols = max(1, min(4, __import__("math").ceil(width / max_width)))
    rows = max(1, min(4, __import__("math").ceil(height / max_height)))
    return [[max(0, col / cols - 0.012), max(0, row / rows - 0.012),
             min(1, (col + 1) / cols + 0.012), min(1, (row + 1) / rows + 0.012)]
            for row in range(rows) for col in range(cols)]


def extract_layout(path: Path, models_root=None, page_indices=None) -> dict:
    from open_webui.utils.library.parse import parse_pdf
    parsed = parse_pdf(path, document_id="layout", user_id="layout")
    selected = set(page_indices) if page_indices is not None else set(range(parsed["page_count"]))
    if not selected or any(index < 0 or index >= parsed["page_count"] for index in selected):
        raise ValueError("invalid_layout_page_selection")
    gpu = any((page.get("structure") or {}).get("device") == "cuda:0" for page in parsed["pages"])
    return {"version": LAYOUT_VERSION, "device": "cuda:0" if gpu else "cpu",
            "structure_status": parsed["metadata"].get("structure_status"), "pages": [
        {"page_index": page["page_index"], "regions": page.get("structure_regions", page.get("regions", [])),
         **({"structure": page["structure"]} if page.get("structure") else {})}
        for page in parsed["pages"] if page["page_index"] in selected]}


async def extract_layout_isolated(path, models_root=None, page_indices=None):
    process = await asyncio.create_subprocess_exec(sys.executable, "-m", __name__, str(path),
        json.dumps(page_indices), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        output, _ = await asyncio.wait_for(process.communicate(), 300)
        if process.returncode:
            raise ValueError("layout_processing_failed")
        return json.loads(output)
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


if __name__ == "__main__":
    from contextlib import redirect_stdout

    with redirect_stdout(sys.stderr):
        result = extract_layout(Path(sys.argv[1]), page_indices=json.loads(sys.argv[2]))
    print(json.dumps(result))
