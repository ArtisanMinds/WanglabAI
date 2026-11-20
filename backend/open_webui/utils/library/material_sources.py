"""Read verified material regions using the original PDF objects and native text."""

from bisect import bisect_right
from functools import lru_cache
from statistics import median
from unicodedata import normalize

import pymupdf


def page_rect(page, bbox):
    width, height = page.rect.width, page.rect.height
    return pymupdf.Rect(bbox[0] * width, bbox[1] * height, bbox[2] * width, bbox[3] * height) & page.rect


def original_figure(path, page_index, bbox):
    with pymupdf.open(path) as doc:
        page = doc[page_index]
        page.set_rotation(0)
        clip = page_rect(page, bbox)
        if clip.is_empty:
            raise ValueError("empty_material_region")
        # PDF artwork may combine raster panels, vector marks and font outlines.
        # The SVG device preserves those together and their PDF clipping/transforms.
        page.clip_to_rect(clip)
        page.set_cropbox(clip + (page.cropbox.x0, page.cropbox.y0, page.cropbox.x0, page.cropbox.y0))
        # The SVG device can embed a four-channel JPEG verbatim. Browsers can
        # invert its inks, so let the PDF renderer interpret its color space first.
        if any(image["colorspace"] == 4 for image in page.get_image_info()):
            page.recolor(components=3)
        return page.get_svg_image(text_as_path=True).encode()


@lru_cache(maxsize=96)
def native_table(path, page_index, bbox):
    """Recover a publisher's aligned cells only when the header rule and rows agree."""
    with pymupdf.open(path) as doc:
        page = doc[page_index]
        page.set_rotation(0)
        rect = page_rect(page, bbox)
        # Layout engines often place a boundary through a glyph at the table edge.
        rect = (rect + (-2, -2, 2, 2)) & page.rect
        spans = [(pymupdf.Rect(line["bbox"]), normalize("NFKC", "".join(s["text"] for s in line["spans"])).strip())
                 for block in page.get_text("dict", clip=rect, flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)["blocks"]
                 for line in block.get("lines", [])]
        spans = [(box, value) for box, value in spans if value]
        if len(spans) < 4:
            return ""
        height = median(box.height for box, _ in spans)
        rules = sorted({round(path["rect"].y0, 1) for path in page.get_drawings()
                        if path["rect"].height < 2 and rect.y0 < path["rect"].y0 < rect.y1
                        and min(path["rect"].x1, rect.x1) - max(path["rect"].x0, rect.x0) > .8 * rect.width})
        for y in rules:
            head = [(box, value) for box, value in spans if box.y1 <= y + 1]
            body = sorted(((box, value) for box, value in spans if box.y0 >= y - 1), key=lambda item: item[0].y0)
            if not head or len(head) + len(body) != len(spans):
                continue
            rows = []
            for box, value in body:
                if not rows or box.y0 - rows[-1][0][0].y0 > height * .45:
                    rows.append([])
                rows[-1].append((box, value))
            if len(rows) < 2:
                continue
            rows = [sorted(row, key=lambda item: item[0].x0) for row in rows]
            count = len(rows[0])
            if count < 2 or any(len(row) != count for row in rows):
                continue
            # A cut between adjacent columns must clear the actual text on every row.
            cuts = []
            for col in range(1, count):
                left = max(row[col - 1][0].x1 for row in rows)
                right = min(row[col][0].x0 for row in rows)
                if right <= left:
                    break
                cuts.append(right - min(1, (right - left) / 2))
            if len(cuts) != count - 1:
                continue
            labels = [[] for _ in range(count)]
            for box, value in sorted(head, key=lambda item: (round(item[0].y0), item[0].x0)):
                if bisect_right(cuts, box.x0 + .1) != bisect_right(cuts, box.x1 - .1):
                    break
                labels[bisect_right(cuts, box.x0 + .1)].append(value)
            else:
                if sum(bool(cell) for cell in labels) < 2:
                    continue
                grid = [[" ".join(cell) for cell in labels], ["---"] * count,
                        *[[value for _, value in row] for row in rows]]
                return "\n".join("| " + " | ".join(value.replace("|", "\\|") for value in row) + " |" for row in grid)
    return ""
