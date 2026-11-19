"""Render the same Markdown report for workspace reading and optional PDF delivery."""

import argparse
import shutil
import subprocess
import tempfile
from html import escape
from pathlib import Path

from markdown_it import MarkdownIt


def render(source, lang, pdf):
    markdown = source.read_text(encoding="utf-8")
    parser = MarkdownIt("commonmark", {"html": False}).enable("table").disable("image")
    content = parser.render(markdown)
    heading = next((line[2:].strip() for line in markdown.splitlines() if line.startswith("# ")), source.stem)
    style = Path(__file__).with_name("report.css").read_text(encoding="utf-8")
    html = source.with_suffix(".html")
    html.write_text(
        f'<!doctype html><html lang="{escape(lang, quote=True)}"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>{escape(heading)}</title><style>{style}</style><main>{content}</main></html>',
        encoding="utf-8",
    )
    if pdf:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            # Use the same rendered body for the print edition. ODT carries tables and hyperlinks to Writer.
            odt = work / "report.odt"
            subprocess.run(["pandoc", "--from=html", "--to=odt", str(html), "-o", str(odt)], check=True)
            subprocess.run(["soffice", f"-env:UserInstallation={(work / 'profile').as_uri()}",
                            "--headless", "--convert-to", "pdf", "--outdir", tmp, str(odt)], check=True, timeout=90)
            output = odt.with_suffix(".pdf")
            with output.open("rb") as stream:
                if stream.read(5) != b"%PDF-":
                    raise ValueError("PDF export did not produce a PDF")
            shutil.copyfile(output, source.with_suffix(".pdf"))


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("markdown", type=Path)
    args.add_argument("--lang", default="zh-CN")
    args.add_argument("--pdf", action="store_true")
    options = args.parse_args()
    render(options.markdown, options.lang, options.pdf)
