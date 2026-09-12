"""Build editable slides from the documented local subset of PPTD v2."""

from __future__ import annotations

from functools import lru_cache
from io import BytesIO
import math
from pathlib import Path
import subprocess

from lxml import html
from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_AUTO_SHAPE_TYPE, MSO_CONNECTOR_TYPE
from pptx.enum.text import MSO_AUTO_SIZE, MSO_VERTICAL_ANCHOR, PP_ALIGN
from pptx.util import Pt
import yaml

from pptd_animations import add_animations, element


TEXT_STYLE = {"color", "fontSize", "fontFamily", "bold", "italic", "backgroundColor", "lineHeight", "lineHeightPx", "letterSpacing", "marginTop"}
TEXT_LAYOUT = {"align", "textDirection", "wrap"}
ELEMENT_BASE = {"elementId", "elementType", "bounds", "rotation", "opacity", "flip"}
ALIGNMENT = {"left": PP_ALIGN.LEFT, "center": PP_ALIGN.CENTER, "right": PP_ALIGN.RIGHT, "justify": PP_ALIGN.JUSTIFY, "distributed": PP_ALIGN.DISTRIBUTE}
VERTICAL_ALIGNMENT = {"top": MSO_VERTICAL_ANCHOR.TOP, "middle": MSO_VERTICAL_ANCHOR.MIDDLE, "bottom": MSO_VERTICAL_ANCHOR.BOTTOM}


def check_fields(value, fields, label):
    extra = set(value) - fields
    if extra:
        raise ValueError(f"Unsupported {label}: {', '.join(sorted(extra))}; see reference/local-export.md")


def css_style(source):
    result = {}
    properties = {
        "color": "color", "background-color": "backgroundColor", "font-family": "fontFamily",
        "font-size": "fontSize", "letter-spacing": "letterSpacing", "margin-top": "marginTop",
        "margin-left": "marginLeft", "margin-right": "marginRight", "text-align": "horizontalAlign",
    }
    for declaration in source.split(";"):
        if not declaration.strip():
            continue
        name, separator, value = declaration.partition(":")
        name, value = name.strip().lower(), value.strip()
        if not separator:
            raise ValueError(f"Invalid inline style: {declaration}")
        if name in properties:
            key = properties[name]
            result[key] = float(value.removesuffix("px").removesuffix("pt")) if key in {"fontSize", "letterSpacing", "marginTop", "marginLeft", "marginRight"} else value.strip("\"'")
        elif name == "font-weight":
            result["bold"] = value == "bold" or (value.isdigit() and int(value) >= 600)
        elif name == "font-style" and value in ("italic", "normal"):
            result["italic"] = value == "italic"
        elif name == "line-height":
            result["lineHeightPx" if value.endswith(("px", "pt")) else "lineHeight"] = float(value.removesuffix("px").removesuffix("pt"))
        else:
            raise ValueError(f"Unsupported inline style: {name}")
    return result


@lru_cache(maxsize=1)
def installed_fonts():
    result = subprocess.run(["fc-list", "--format", "%{family}\n"], check=True, capture_output=True, text=True)
    return {family.strip().casefold() for line in result.stdout.splitlines() for family in line.split(",")}


class PptdProject:
    def __init__(self, source: Path):
        self.source = source
        self.root = source.parent
        self.files = {source}
        self.warnings = set()
        self.manifest = yaml.safe_load(source.read_text(encoding="utf-8"))
        check_fields(self.manifest, {"version", "title", "size", "theme", "pages"}, "presentation fields")
        if self.manifest.get("version") != "v2":
            raise ValueError("The local exporter requires PPTD version v2")
        self.theme = self.manifest.get("theme", {})
        check_fields(self.theme, {"colors", "textStyles", "tableStyles"}, "theme fields")
        self.width, self.height = map(float, self.manifest["size"])
        if not all(math.isfinite(value) and value > 0 for value in (self.width, self.height)):
            raise ValueError("PPTD page dimensions must be positive finite numbers")

    def resource(self, name):
        if not isinstance(name, str) or ":" in name or Path(name).is_absolute():
            raise ValueError(f"Use a project-relative file path; download media first: {name!r}")
        path = (self.root / name).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError(f"Project reference is outside the PPTD directory: {name}")
        if not path.is_file():
            raise FileNotFoundError(f"Project file not found: {name}")
        self.files.add(path)
        return path

    def color(self, value, opacity=1):
        seen = set()
        while value.startswith("$"):
            if value in seen:
                raise ValueError(f"Cyclic theme color: {value}")
            seen.add(value)
            value = self.theme.get("colors", {})[value[1:]]
        value = value.removeprefix("#")
        if len(value) == 3:
            value = "".join(character * 2 for character in value)
        if len(value) not in (6, 8):
            raise ValueError(f"Invalid HEX color: {value}")
        rgb = RGBColor.from_string(value[:6].upper())
        alpha = int(value[6:], 16) / 255 if len(value) == 8 else 1
        if not 0 <= opacity <= 1:
            raise ValueError("Opacity must be between 0 and 1")
        return rgb, alpha * opacity

    def color_xml(self, parent, value, opacity=1):
        rgb, alpha = self.color(value, opacity)
        color = element(parent, "a:srgbClr", val=rgb)
        if alpha < 1:
            element(color, "a:alpha", val=round(alpha * 100000))

    def fill(self, fill_format, spec, opacity=1):
        if spec is None:
            fill_format.background()
            return
        kind = spec.get("type")
        if kind == "solid":
            check_fields(spec, {"type", "color"}, "solid fill fields")
            fill_format.solid()
            color, alpha = self.color(spec["color"], opacity)
            fill_format.fore_color.rgb = color
            if alpha < 1:
                element(fill_format._xPr.solidFill.srgbClr, "a:alpha", val=round(alpha * 100000))
        elif kind == "gradient":
            check_fields(spec, {"type", "gradientType", "angle", "stops"}, "gradient fields")
            if spec.get("gradientType", "linear") != "linear":
                raise ValueError("Only linear gradient fills are supported locally")
            fill_format.gradient()
            gradient = fill_format._xPr.gradFill
            gradient.clear()
            stops = element(gradient, "a:gsLst")
            if len(spec["stops"]) < 2:
                raise ValueError("A gradient requires at least two stops")
            for stop in spec["stops"]:
                position = float(stop["position"])
                if not 0 <= position <= 1:
                    raise ValueError("Gradient positions must be between 0 and 1")
                self.color_xml(element(stops, "a:gs", pos=round(position * 100000)), stop["color"], opacity)
            element(gradient, "a:lin", ang=round(float(spec.get("angle", 0)) % 360 * 60000), scaled=1)
        else:
            raise ValueError(f"Unsupported fill: {kind}; use a solid, linear gradient, or image element")

    def border(self, node, spec, opacity=1):
        for child in list(node):
            node.remove(child)
        if not spec:
            element(node, "a:noFill")
            return
        check_fields(spec, {"width", "color", "style"}, "border fields")
        node.set("w", str(Pt(float(spec.get("width", 1)))))
        self.color_xml(element(node, "a:solidFill"), spec.get("color", "#000000"), opacity)
        style = spec.get("style", "solid")
        if style not in ("solid", "dash", "dot"):
            raise ValueError(f"Unsupported line style: {style}")
        element(node, "a:prstDash", val=style)

    def font_family(self, name):
        if name.casefold() in installed_fonts():
            return name
        substitute = "Noto Sans CJK SC"
        if substitute.casefold() not in installed_fonts():
            substitute = "DejaVu Sans"
        self.warnings.add(f"Font {name!r} is not installed; using {substitute!r}")
        return substitute

    def text_style(self, content):
        reference = content.get("style", "")
        inherited = self.theme.get("textStyles", {})[reference.removeprefix("$")] if reference else {}
        check_fields(inherited, TEXT_STYLE, "theme text fields")
        return {"fontSize": 18, "fontFamily": "Noto Sans CJK SC", "color": "#000000", "lineHeight": 1, **inherited, **content}

    def run(self, paragraph, text, style, opacity):
        run = paragraph.add_run()
        run.text = text
        run.font.size = Pt(float(style["fontSize"]))
        run.font.bold = bool(style.get("bold", False))
        run.font.italic = bool(style.get("italic", False))
        run.font.underline = bool(style.get("underline", False))
        family = style["fontFamily"]
        families = family if isinstance(family, dict) else {"latin": family, "ea": family}
        check_fields(families, {"latin", "ea"}, "font family fields")
        run.font.name = self.font_family(families.get("latin", "Noto Sans CJK SC"))
        properties = run._r.get_or_add_rPr()
        element(properties, "a:ea", typeface=self.font_family(families.get("ea", run.font.name)))
        color, alpha = self.color(style["color"], opacity)
        run.font.color.rgb = color
        if alpha < 1:
            element(properties.solidFill.srgbClr, "a:alpha", val=round(alpha * 100000))
        if "backgroundColor" in style:
            highlight = element(properties, "a:highlight")
            self.color_xml(highlight, style["backgroundColor"], opacity)
            properties.insert_element_before(highlight, "a:latin", "a:ea", "a:cs", "a:sym", "a:hlinkClick", "a:hlinkMouseOver", "a:extLst")
        if "letterSpacing" in style:
            properties.set("spc", str(round(float(style["letterSpacing"]) * 100)))
        if style.get("strike"):
            properties.set("strike", "sngStrike")
        if "baseline" in style:
            properties.set("baseline", str(style["baseline"]))
        if style.get("href"):
            if not style["href"].startswith(("http://", "https://", "mailto:")):
                raise ValueError("Text hyperlinks must use http, https, or mailto")
            run.hyperlink.address = style["href"]

    def inline(self, paragraph, node, style, opacity):
        allowed = {"div", "p", "li", "span", "strong", "b", "em", "i", "u", "s", "sup", "sub", "a", "br"}
        if node.tag not in allowed:
            raise ValueError(f"Unsupported rich-text tag: {node.tag}")
        if node.tag == "br":
            paragraph.add_line_break()
            return
        style = {**style, **css_style(node.get("style", ""))}
        if node.tag in ("b", "strong"):
            style["bold"] = True
        if node.tag in ("i", "em"):
            style["italic"] = True
        if node.tag == "u":
            style["underline"] = True
        if node.tag == "s":
            style["strike"] = True
        if node.tag in ("sup", "sub"):
            style["baseline"] = 30000 if node.tag == "sup" else -25000
        if node.tag == "a":
            style.update(href=node.get("href"), underline=True, color="#0563C1")
        if node.text:
            self.run(paragraph, node.text, style, opacity)
        for child in node:
            self.inline(paragraph, child, style, opacity)
            if child.tail:
                self.run(paragraph, child.tail, style, opacity)

    def text(self, frame, content, opacity=1):
        check_fields(content, TEXT_STYLE | TEXT_LAYOUT | {"text", "style"}, "text fields")
        style = self.text_style(content)
        frame.clear()
        frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = Pt(0)
        frame.word_wrap = bool(style.get("wrap", True))
        frame.auto_size = MSO_AUTO_SIZE.NONE
        alignment = style.get("align", ["left", "top"])
        frame.vertical_anchor = VERTICAL_ALIGNMENT[alignment[1]]
        direction = style.get("textDirection", "horizontal")
        if direction not in ("horizontal", "vertical"):
            raise ValueError(f"Unsupported text direction: {direction}")
        frame._txBody.bodyPr.set("vert", "vert" if direction == "vertical" else "horz")
        source = str(style.get("text", "")).strip()
        if "\\(" in source or "\\[" in source:
            raise ValueError("LaTeX formulas must be rendered to project images for local PPTD export")
        blocks = []
        if "<" not in source:
            for line in source.split("\n"):
                block = html.Element("p")
                block.text = line
                blocks.append((block, None))
        else:
            body = html.fragment_fromstring(source, create_parent="div")
            if not any(child.tag in ("p", "ul", "ol") for child in body):
                blocks = [(body, None)]
            else:
                if body.text and body.text.strip():
                    raise ValueError("Wrap text between rich-text blocks in <p> elements")
                for child in body:
                    if child.tail and child.tail.strip():
                        raise ValueError("Wrap text between rich-text blocks in <p> elements")
                    if child.tag in ("ul", "ol"):
                        for index, item in enumerate(child, 1):
                            if item.tag != "li":
                                raise ValueError("Lists must contain li elements")
                            blocks.append((item, str(index) + "." if child.tag == "ol" else "\u2022"))
                    else:
                        blocks.append((child, None))
        for index, (block, bullet) in enumerate(blocks):
            paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
            paragraph_style = {**style, **css_style(block.get("style", ""))}
            paragraph.alignment = ALIGNMENT[paragraph_style.get("horizontalAlign", alignment[0])]
            paragraph.line_spacing = Pt(float(paragraph_style["lineHeightPx"])) if "lineHeightPx" in paragraph_style else float(paragraph_style["lineHeight"])
            paragraph.space_before = Pt(float(paragraph_style.get("marginTop", 0)))
            paragraph.space_after = Pt(0)
            paragraph.font.size = Pt(float(paragraph_style["fontSize"]))
            properties = paragraph._p.get_or_add_pPr()
            for name, xml_name in (("marginLeft", "marL"), ("marginRight", "marR")):
                if name in paragraph_style:
                    properties.set(xml_name, str(Pt(float(paragraph_style[name]))))
            if bullet:
                self.run(paragraph, bullet + " ", paragraph_style, opacity)
            self.inline(paragraph, block, paragraph_style, opacity)

    def picture(self, slide, spec, bounds):
        check_fields(spec, {"src", "fit", "crop", "opacity", "cropShape"}, "image fields")
        path = self.resource(spec["src"])
        with Image.open(path) as image:
            width, height = image.size
            data = str(path)
            if image.format not in ("JPEG", "PNG", "GIF", "BMP", "TIFF"):
                data = BytesIO()
                image.save(data, "PNG")
                data.seek(0)
        crop = spec.get("crop", {})
        check_fields(crop, {"left", "top", "right", "bottom"}, "image crop fields")
        left, top, right, bottom = (float(crop.get(key, 0)) for key in ("left", "top", "right", "bottom"))
        if left + right >= 1 or top + bottom >= 1:
            raise ValueError("Image crop removes the complete image")
        available_width, available_height = width * (1 - left - right), height * (1 - top - bottom)
        x, y, w, h = bounds
        fit = spec.get("fit", {"mode": "cover"})
        check_fields(fit, {"mode"}, "image fit fields")
        mode = fit.get("mode", "cover")
        if mode == "contain":
            scale = min(w / available_width, h / available_height)
            display_w, display_h = available_width * scale, available_height * scale
            x, y, w, h = x + (w - display_w) / 2, y + (h - display_h) / 2, display_w, display_h
        elif mode == "cover":
            scale = max(w / available_width, h / available_height)
            horizontal = (available_width - w / scale) / width / 2
            vertical = (available_height - h / scale) / height / 2
            left, right, top, bottom = left + horizontal, right + horizontal, top + vertical, bottom + vertical
        elif mode != "fill":
            raise ValueError(f"Unsupported image fit: {mode}")
        shape = slide.shapes.add_picture(data, Pt(x), Pt(y), Pt(w), Pt(h))
        shape.crop_left, shape.crop_top, shape.crop_right, shape.crop_bottom = left, top, right, bottom
        opacity = float(spec.get("opacity", 1))
        if not 0 <= opacity <= 1:
            raise ValueError("Image opacity must be between 0 and 1")
        if opacity < 1:
            element(shape._pic.blipFill.blip, "a:alphaModFix", amt=round(opacity * 100000))
        if spec.get("cropShape"):
            geometry = spec["cropShape"]
            check_fields(geometry, {"shapeName", "adjustments"}, "image crop shape fields")
            shape.auto_shape_type = MSO_AUTO_SHAPE_TYPE.from_xml(geometry["shapeName"])
            for index, value in enumerate(geometry.get("adjustments", [])):
                shape.adjustments[index] = float(value) / 100000
        return shape

    def table(self, slide, item, bounds):
        check_fields(item, {"elementId", "elementType", "bounds", "columnWidths", "rowHeights", "rows", "style", "fill"}, "table fields")
        columns, heights = item["columnWidths"], item["rowHeights"]
        for ratios in (columns, heights):
            if not ratios or any(float(value) <= 0 for value in ratios) or not math.isclose(sum(ratios), 1, abs_tol=0.0001):
                raise ValueError("Table widths and heights must be positive ratios summing to 1")
        if len(item["rows"]) != len(heights):
            raise ValueError("Table rowHeights must match rows")
        shape = slide.shapes.add_table(len(heights), len(columns), *(Pt(value) for value in bounds))
        table = shape.table
        table.first_row = table.first_col = table.last_row = table.last_col = table.horz_banding = table.vert_banding = False
        for index, ratio in enumerate(columns):
            table.columns[index].width = Pt(bounds[2] * ratio)
        for index, ratio in enumerate(heights):
            table.rows[index].height = Pt(bounds[3] * ratio)
        reference = item.get("style", {})
        style = self.theme.get("tableStyles", {})[reference.removeprefix("$")] if isinstance(reference, str) else reference
        check_fields(style, {"cellStyle", "firstRowStyle", "lastRowStyle", "firstColumnStyle", "lastColumnStyle", "bodyStyles", "rowOverColumn"}, "table style fields")
        occupied = set()
        for row_index, row in enumerate(item["rows"]):
            col_index = 0
            for data in row:
                while (row_index, col_index) in occupied:
                    col_index += 1
                row_span, col_span = data.get("rowSpan", 1), data.get("colSpan", 1)
                if row_span < 1 or col_span < 1 or row_index + row_span > len(heights) or col_index + col_span > len(columns):
                    raise ValueError("Table cells exceed the declared row or column dimensions")
                covered = {(r, c) for r in range(row_index, row_index + row_span) for c in range(col_index, col_index + col_span)}
                if covered & occupied:
                    raise ValueError("Table merges overlap")
                occupied.update(covered)
                cell = table.cell(row_index, col_index)
                if row_span > 1 or col_span > 1:
                    cell.merge(table.cell(row_index + row_span - 1, col_index + col_span - 1))
                row_style = style.get("firstRowStyle", {}) if row_index == 0 else style.get("lastRowStyle", {}) if row_index == len(heights) - 1 else {}
                col_style = style.get("firstColumnStyle", {}) if col_index == 0 else style.get("lastColumnStyle", {}) if col_index == len(columns) - 1 else {}
                body_styles = style.get("bodyStyles", [])
                alternating = body_styles[(row_index - 1) % len(body_styles)] if body_styles and 0 < row_index < len(heights) - 1 else {}
                precedence = (col_style, row_style) if style.get("rowOverColumn", True) else (row_style, col_style)
                text_reference = data.get("textStyle")
                text_style = self.theme.get("textStyles", {})[text_reference.removeprefix("$")] if text_reference else {}
                resolved = {"fill": item.get("fill"), **style.get("cellStyle", {}), **alternating, **precedence[0], **precedence[1], **text_style, **data}
                check_fields(resolved, TEXT_STYLE | {"text", "textStyle", "rowSpan", "colSpan", "fill", "border", "align"}, "table cell fields")
                self.fill(cell.fill, resolved.get("fill"))
                borders = resolved.get("border")
                if not isinstance(borders, list):
                    borders = [borders] * 4
                elif len(borders) == 2:
                    borders *= 2
                if len(borders) != 4:
                    raise ValueError("Cell borders require 2 or 4 sides")
                for tag, border in zip(("lnT", "lnR", "lnB", "lnL"), borders):
                    properties = cell._tc.get_or_add_tcPr()
                    line = element(properties, f"a:{tag}")
                    self.border(line, border)
                    properties.insert_element_before(line, "a:noFill", "a:solidFill", "a:gradFill", "a:blipFill", "a:pattFill", "a:grpFill", "a:cell3D", "a:extLst")
                self.text(cell.text_frame, {key: value for key, value in resolved.items() if key in TEXT_STYLE | {"text", "align"}})
                col_index += col_span
        if len(occupied) != len(columns) * len(heights):
            raise ValueError("Table rows do not fill the declared column dimensions")
        return shape

    def add_element(self, slide, item):
        kind, opacity = item["elementType"], float(item.get("opacity", 1))
        bounds = list(map(float, item["bounds"]))
        if len(bounds) != 4 or not all(math.isfinite(value) for value in bounds) or min(bounds[2:]) < 0:
            raise ValueError("Element bounds require finite x, y, width and height")
        if kind != "line" and min(bounds[2:]) == 0:
            raise ValueError("Element width and height must be positive")
        if kind == "text":
            check_fields(item, ELEMENT_BASE | {"content"}, "text element fields")
            shape = slide.shapes.add_textbox(*(Pt(value) for value in bounds))
            self.text(shape.text_frame, item["content"], opacity)
        elif kind == "shape":
            check_fields(item, ELEMENT_BASE | {"shapeName", "adjustments", "fill", "border"}, "shape fields")
            shape_type = MSO_AUTO_SHAPE_TYPE.from_xml(item["shapeName"])
            fill = item.get("fill")
            if fill and fill.get("type") == "image":
                spec = {key: value for key, value in fill.items() if key != "type"}
                spec["opacity"] = float(spec.get("opacity", 1)) * opacity
                spec["cropShape"] = {"shapeName": item["shapeName"], "adjustments": item.get("adjustments", [])}
                shape = self.picture(slide, spec, bounds)
            else:
                shape = slide.shapes.add_shape(shape_type, *(Pt(value) for value in bounds))
                self.fill(shape.fill, fill, opacity)
                for index, value in enumerate(item.get("adjustments", [])):
                    shape.adjustments[index] = float(value) / 100000
        elif kind == "image":
            check_fields(item, ELEMENT_BASE | {"src", "fit", "crop", "cropShape", "border"}, "image element fields")
            shape = self.picture(slide, {key: value for key, value in item.items() if key in {"src", "fit", "crop", "cropShape", "opacity"}}, bounds)
        elif kind == "line":
            check_fields(item, ELEMENT_BASE | {"viewBox", "points", "curve", "arrow", "border"}, "line fields")
            points = [tuple(map(float, point.split(","))) for point in item["points"].split()]
            if len(points) != 2 or any(len(point) != 2 for point in points):
                raise ValueError("Local PPTD lines require two endpoints; use Draw.io for curved diagrams")
            width, height = map(float, item["viewBox"])
            if width <= 0 or height <= 0:
                raise ValueError("Line viewBox dimensions must be positive")
            coordinates = [(bounds[0] + x / width * bounds[2], bounds[1] + y / height * bounds[3]) for x, y in points]
            shape = slide.shapes.add_connector(MSO_CONNECTOR_TYPE.STRAIGHT, *(Pt(value) for point in coordinates for value in point))
        elif kind == "table":
            shape = self.table(slide, item, bounds)
        else:
            raise ValueError(f"Unsupported element type {kind!r}; render charts/icons to local media, or use python-pptx for native chart objects")
        shape.name = item["elementId"]
        if kind != "table":
            self.border(shape.line._get_or_add_ln(), item.get("border"), opacity)
            shape.rotation = float(item.get("rotation", 0))
            if item.get("flip"):
                horizontal, vertical = item["flip"]
                transform = shape._element.spPr.get_or_add_xfrm()
                transform.set("flipH", "1" if horizontal else "0")
                transform.set("flipV", "1" if vertical else "0")
            if kind == "line":
                for tag, arrow in zip(("headEnd", "tailEnd"), item.get("arrow", [None, None])):
                    if arrow not in (None, "arrow", "stealth", "diamond", "oval"):
                        raise ValueError(f"Unsupported line arrow: {arrow}")
                    element(shape.line._get_or_add_ln(), f"a:{tag}", type=arrow or "none")
        return shape

    def build(self):
        presentation = Presentation()
        presentation.slide_width, presentation.slide_height = Pt(self.width), Pt(self.height)
        presentation.core_properties.title = self.manifest.get("title", "")
        pages = self.manifest["pages"]
        if not pages:
            raise ValueError("The PPTD project contains no pages")
        animation_count = 0
        for page_name in pages:
            page = yaml.safe_load(self.resource(page_name).read_text(encoding="utf-8"))
            check_fields(page, {"pageType", "background", "notes", "elements", "animations"}, f"page fields in {page_name}")
            slide = presentation.slides.add_slide(presentation.slide_layouts[6])
            background = page.get("background", {"type": "solid", "color": "#FFFFFF"})
            if background.get("type") == "image":
                image = self.picture(slide, {key: value for key, value in background.items() if key != "type"}, [0, 0, self.width, self.height])
                image.name = "PPTD background"
            else:
                self.fill(slide.background.fill, background)
            shapes = {}
            for item in page["elements"]:
                identifier = item["elementId"]
                if not identifier or identifier in shapes:
                    raise ValueError(f"Duplicate or empty elementId in {page_name}: {identifier!r}")
                try:
                    shapes[identifier] = self.add_element(slide, item)
                except (ValueError, KeyError, TypeError, OSError) as error:
                    raise ValueError(f"{page_name}, element {identifier}: {error}") from error
            if page.get("notes"):
                slide.notes_slide.notes_text_frame.text = str(page["notes"])
            animation_count += add_animations(slide, page.get("animations", []), shapes)
        return presentation, {
            "source_format": "pptd",
            "project": str(self.root),
            "editable_text_boxes": sum(shape.has_text_frame for slide in presentation.slides for shape in slide.shapes),
            "animations": animation_count,
            "warnings": sorted(self.warnings),
        }
