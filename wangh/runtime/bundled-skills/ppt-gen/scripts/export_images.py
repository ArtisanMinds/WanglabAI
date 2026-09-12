#!/usr/bin/env python3
"""Render a local PowerPoint file and preserve every generated review image."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from PIL import Image, ImageOps

from render_check import export_soffice


def export_images(source: Path, output: Path, *, dpi: int = 110) -> dict:
    source = source.expanduser().resolve()
    output = output.expanduser().resolve()
    if source.suffix.lower() != ".pptx" or not source.is_file():
        raise ValueError("Pass an existing PowerPoint file")
    output.mkdir(parents=True, exist_ok=False)
    export_soffice(str(source), str(output), dpi=dpi)
    pages = sorted(output.glob("page-*.jpg"))
    if not pages:
        raise ValueError("The renderer produced no page images")
    columns = min(3, len(pages))
    tile_width, tile_height = 480, 300
    rows = (len(pages) + columns - 1) // columns
    overview = Image.new("RGB", (columns * tile_width, rows * tile_height), "#e5e7eb")
    for index, path in enumerate(pages):
        with Image.open(path) as page:
            tile = ImageOps.contain(page.convert("RGB"), (tile_width - 16, tile_height - 16))
            x = (index % columns) * tile_width + (tile_width - tile.width) // 2
            y = (index // columns) * tile_height + (tile_height - tile.height) // 2
            overview.paste(tile, (x, y))
    overview_path = output / "overview.png"
    overview.save(overview_path)
    overview.close()
    return {"pages": [str(page) for page in pages], "overview": str(overview_path)}


def main() -> int:
    parser = argparse.ArgumentParser(description="PPT_Gen local slide rendering")
    parser.add_argument("source", type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--dpi", type=int, choices=range(72, 201), default=110)
    args = parser.parse_args()
    try:
        result = export_images(args.source, args.output_dir, dpi=args.dpi)
    except Exception as error:
        print(f"PPT_Gen rendering failed: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
