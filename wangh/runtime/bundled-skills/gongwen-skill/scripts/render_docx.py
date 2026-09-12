"""Render a new workspace document using gongwen-skill's local formatter."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

import yaml

SKILL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL_ROOT / "source"))

from engine.core.document.markdown_converter import convert_markdown
from engine.core.document.models import (
    DocumentMetadata,
    DocumentModel,
    PageSetup,
    Paragraph,
    ParagraphFormat,
    Run,
)
from gongwen.md2docx_render import render_model_to_docx


def read_draft(path: Path) -> tuple[dict, str]:
    """Read YAML metadata without interpreting text in the document body."""
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, "\n".join(lines)
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end is None:
        raise ValueError("Unclosed YAML front matter")
    metadata = yaml.safe_load("\n".join(lines[1:end])) or {}
    if not isinstance(metadata, dict):
        raise ValueError("Front matter must be a YAML mapping")
    return metadata, "\n".join(lines[end + 1:])


def merge_rules(base: dict, override: dict) -> dict:
    """Combine the common formatting with one document type's rules."""
    for key, value in override.items():
        if key == "title":
            key = "doc_title"
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            merge_rules(base[key], value)
        else:
            base[key] = value
    return base


def length_mm(value: str | float) -> float:
    value = str(value).strip()
    return float(value[:-2]) * 10 if value.endswith("cm") else float(value.removesuffix("mm"))


def render(source: Path, output: Path, doc_type: str | None, overwrite: bool = False) -> None:
    """Create a Word document while retaining the input and existing outputs."""
    metadata, text = read_draft(source)
    selected_type = doc_type or metadata.get("doc_type", "notice")
    rule_dir = SKILL_ROOT / "rules" / "official"
    available = {path.stem for path in rule_dir.glob("*.yaml") if not path.stem.startswith("_")}
    if selected_type not in available:
        raise ValueError(f"Unknown document type: {selected_type}")
    if source.resolve() == output.resolve():
        raise ValueError("The output must be different from the source")
    rules = merge_rules(
        yaml.safe_load((rule_dir / "_common.yaml").read_text(encoding="utf-8")),
        yaml.safe_load((rule_dir / f"{selected_type}.yaml").read_text(encoding="utf-8")),
    )
    page = rules["page_setup"]
    margins = page["margins"]
    model = DocumentModel(
        metadata=DocumentMetadata(author=str(metadata.get("author", ""))),
        page_setup=PageSetup(
            paper_width_mm=page["paper_width_mm"],
            paper_height_mm=page["paper_height_mm"],
            margin_top_mm=length_mm(margins["top"]),
            margin_bottom_mm=length_mm(margins["bottom"]),
            margin_left_mm=length_mm(margins["left"]),
            margin_right_mm=length_mm(margins["right"]),
            header_distance_cm=length_mm(page["header_distance"]) / 10,
            footer_distance_cm=length_mm(page["footer_distance"]) / 10,
        ),
        paragraphs=[
            Paragraph(index=i, text=line.strip(), role="body", runs=[Run(text=line.strip())])
            for i, line in enumerate(text.splitlines()) if line.strip()
        ],
    )
    convert_markdown(model)
    recipients = metadata.get("recipients", [])
    if isinstance(recipients, str):
        recipients = [recipients]
    if recipients:
        title = next((i for i, para in enumerate(model.paragraphs) if para.heading_level == 0), -1)
        position = title + 1
        model.paragraphs.insert(position, Paragraph(
            index=position, text="\u3001".join(recipients) + "\uff1a", role="recipient",
        ))
        for table in model.tables:
            if table.insert_after_index >= position:
                table.insert_after_index += 1
    for key, role in (("signer", "signature"), ("date", "date")):
        if metadata.get(key):
            model.paragraphs.append(Paragraph(
                index=len(model.paragraphs), text=str(metadata[key]), role=role,
                format=ParagraphFormat(alignment="right"),
            ))
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("wb" if overwrite else "xb") as stream:
        render_model_to_docx(model, stream, rules=rules, no_ai_declaration=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--type", dest="doc_type")
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()
    render(args.input, args.output, args.doc_type, args.overwrite)
    print(args.output)


if __name__ == "__main__":
    main()
