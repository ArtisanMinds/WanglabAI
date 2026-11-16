"""CPU page segmentation and anchors shared by text extraction, OCR and export.

Reading order uses recursive whitespace cuts. Crops keep the original page
coordinates, as PDFMathTranslate's OCR paragraph reconstruction does. This
module never downloads a model or creates a CUDA session.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys

LAYOUT_VERSION = "cpu-regions-v2"


def reading_order(items: list[dict], *, key="bbox") -> list[dict]:
    """Recursive XY cut: separate headings, then read each column top to bottom."""
    if len(items) <= 1:
        return items
    footer = [item for item in items if item[key][1] > 0.88 and item[key][3] - item[key][1] < 0.06]
    body = [item for item in items if item not in footer]
    if footer and body and any(item[key][3] < 0.8 for item in body):
        return reading_order(body, key=key) + sorted(footer, key=lambda item: (item[key][1], item[key][0]))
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
    return reading_order(first, key=key) + reading_order(second, key=key)


def overlap_fraction(a, b):
    width = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    height = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    return width * height / max(1e-12, (a[2] - a[0]) * (a[3] - a[1]))


def merge_crop_regions(regions: list[dict]) -> list[dict]:
    """Merge the same evidence seen in adjacent overlapping OCR crops."""
    import re
    merged = []
    for region in regions:
        normalized = re.sub(r"\s+", "", region.get("text", "")).casefold()
        duplicate = next((old for old in merged
            if old.get("kind") == region.get("kind")
            and re.sub(r"\s+", "", old.get("text", "")).casefold() == normalized
            and max(overlap_fraction(old["bbox"], region["bbox"]),
                    overlap_fraction(region["bbox"], old["bbox"])) > 0.45), None)
        if duplicate:
            # Keep the crop that saw more of the original region.
            for axis in (0, 1): duplicate["bbox"][axis] = min(duplicate["bbox"][axis], region["bbox"][axis])
            for axis in (2, 3): duplicate["bbox"][axis] = max(duplicate["bbox"][axis], region["bbox"][axis])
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
                    old["text"] = left + right[overlap:]
                    old["bbox"] = [min(old["bbox"][0], region["bbox"][0]), min(old["bbox"][1], region["bbox"][1]),
                                   max(old["bbox"][2], region["bbox"][2]), max(old["bbox"][3], region["bbox"][3])]
                    old["formulas"] = [*old.get("formulas", []), *region.get("formulas", [])]
                    joined = True
                    break
            if not joined:
                merged.append(dict(region))
    return reading_order(merged)


def crop_page(path, page_index: int, bbox=None, *, max_pixels=2200) -> dict:
    """Render an unrotated original-page region; nothing is written to disk."""
    import base64
    import pymupdf
    with pymupdf.open(path) as pdf:
        page = pdf[page_index]
        page.set_rotation(0)
        width, height = page.cropbox.width, page.cropbox.height
        bbox = bbox or [0.0, 0.0, 1.0, 1.0]
        rect = pymupdf.Rect(bbox[0] * width, bbox[1] * height, bbox[2] * width, bbox[3] * height)
        if rect.is_empty or not all(0 <= x <= 1 for x in bbox):
            raise ValueError("invalid_recognition_crop")
        scale = min(3.0, max_pixels / max(rect.width, rect.height))
        pixmap = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), clip=rect,
                                 colorspace=pymupdf.csRGB, alpha=False, annots=False)
        return {"bbox": bbox, "width": pixmap.width, "height": pixmap.height,
                "image": "data:image/png;base64," + base64.b64encode(pixmap.tobytes("png")).decode()}


def page_crops(page: dict) -> list[list[float]]:
    # Normal research pages fit one 2200px image. Oversized sheets are split
    # into overlapping crops, avoiding an unreadably downscaled full-page scan.
    width, height = page["width"], page["height"]
    cols = max(1, min(4, __import__("math").ceil(width / 850)))
    rows = max(1, min(4, __import__("math").ceil(height / 1150)))
    return [[max(0, col / cols - 0.012), max(0, row / rows - 0.012),
             min(1, (col + 1) / cols + 0.012), min(1, (row + 1) / rows + 0.012)]
            for row in range(rows) for col in range(cols)]


def extract_layout(path: Path, models_root=None, page_indices=None) -> dict:
    from open_webui.utils.library.parse import parse_pdf
    parsed = parse_pdf(path, document_id="layout", user_id="layout")
    selected = set(page_indices) if page_indices is not None else set(range(parsed["page_count"]))
    if not selected or any(index < 0 or index >= parsed["page_count"] for index in selected):
        raise ValueError("invalid_layout_page_selection")
    return {"version": LAYOUT_VERSION, "device": "cpu", "pages": [
        {"page_index": page["page_index"], "regions": page.get("regions", [])}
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
