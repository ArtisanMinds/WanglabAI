#!/usr/bin/env python3
"""Generate editable PowerPoint files locally from PPTD or Draw.io projects."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import zipfile

from drawio2pptx.config import ConversionConfig
from drawio2pptx.io.drawio_loader import DrawIOLoader
from drawio2pptx.io.pptx_writer import PPTXWriter
from drawio2pptx.logger import ConversionLogger
from pptx.oxml.xmlchemy import OxmlElement

from postprocess_pptx import apply_notes, fix_wrap, parse_notes
from pptd import PptdProject


def export_pptx(source: Path, output: Path, *, notes: Path | None = None, overwrite: bool = False, project_archive: Path | None = None) -> dict:
    source = source.expanduser().resolve()
    output = output.expanduser().resolve()
    if source.suffix.lower() not in (".drawio", ".pptd") or not source.is_file():
        raise ValueError("Pass an existing .pptd or .drawio presentation project")
    if output.suffix.lower() != ".pptx":
        raise ValueError("The output filename must end in .pptx")
    if output.exists() and not overwrite:
        raise FileExistsError(f"Output exists; use a new filename or --overwrite: {output}")
    if notes is not None and not notes.is_file():
        raise FileNotFoundError(f"Speaker notes not found: {notes}")
    if project_archive is not None:
        project_archive = project_archive.expanduser().resolve()
        if project_archive.suffix.lower() != ".zip":
            raise ValueError("The project archive filename must end in .zip")
        if project_archive.exists() and not overwrite:
            raise FileExistsError(f"Project archive exists; use a new filename or --overwrite: {project_archive}")

    files = {source}
    if source.suffix.lower() == ".pptd":
        project = PptdProject(source)
        presentation, details = project.build()
        files = project.files
    else:
        config = ConversionConfig()
        logger = ConversionLogger(config=config)
        loader = DrawIOLoader(logger=logger, config=config)
        diagrams = loader.load_file(source)
        if not diagrams:
            raise ValueError("The project contains no slides")
        page_size = loader.extract_page_size(diagrams[0])
        writer = PPTXWriter(logger=logger, config=config)
        presentation, layout = writer.create_presentation(page_size)
        for diagram in diagrams:
            if loader.extract_page_size(diagram) != page_size:
                raise ValueError("All slides must use the same canvas size")
            writer.add_slide(presentation, layout, loader.extract_elements(diagram))
        details = {
            "source_format": "drawio",
            "editable_text_boxes": fix_wrap(presentation),
            "warnings": [item.message for item in logger.get_warnings()],
        }

    if notes is not None:
        apply_notes(presentation, parse_notes(notes))
    for slide in presentation.slides:
        transition = OxmlElement("p:transition")
        transition.set("spd", "fast")
        transition.set("advClick", "1")
        transition.append(OxmlElement("p:fade"))
        slide._element.insert_element_before(transition, "p:timing", "p:extLst")

    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".ppt-gen-", dir=output.parent) as temporary:
        candidate = Path(temporary) / "presentation.pptx"
        presentation.save(candidate)
        if overwrite:
            os.replace(candidate, output)
        else:
            os.link(candidate, output)
    if project_archive is not None:
        project_archive.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".ppt-gen-", dir=project_archive.parent) as temporary:
            candidate = Path(temporary) / "project.zip"
            with zipfile.ZipFile(candidate, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                for path in sorted(files):
                    archive.write(path, path.relative_to(source.parent))
                if notes is not None and notes.resolve() not in files:
                    archive.write(notes, "speaker-notes/" + notes.name)
            if overwrite:
                os.replace(candidate, project_archive)
            else:
                os.link(candidate, project_archive)
        details["project_archive"] = str(project_archive)
    return {
        "output": str(output),
        "slides": len(presentation.slides),
        **details,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="PPT_Gen local PowerPoint export")
    parser.add_argument("source", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--notes", type=Path)
    parser.add_argument("--project-archive", type=Path, help="Package the source and referenced pages/media as a downloadable ZIP")
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()
    try:
        result = export_pptx(args.source, args.output, notes=args.notes, overwrite=args.overwrite, project_archive=args.project_archive)
    except Exception as error:
        print(f"PPT_Gen export failed: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
