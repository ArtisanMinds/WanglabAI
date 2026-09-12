"""Exercise the local converter with real editable slide output."""

from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

from pptx import Presentation

SKILL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL_ROOT / "scripts"))

from export_pptx import export_pptx
from textmetrics import find_font_path
import yaml


class LocalExportTest(unittest.TestCase):
    def test_pptd_project_images_table_links_and_entrance_effects(self):
        source = SKILL_ROOT / "examples/product-brief/product-brief.pptd"
        with tempfile.TemporaryDirectory(prefix="ppt-gen-project-test-") as directory:
            root = Path(directory)
            output, archive = root / "brief.pptx", root / "brief-project.zip"
            result = export_pptx(source, output, project_archive=archive)
            presentation = Presentation(output)
            self.assertEqual(result["slides"], 2)
            self.assertEqual(result["source_format"], "pptd")
            self.assertEqual(result["animations"], 4)
            self.assertEqual(result["warnings"], [])
            self.assertAlmostEqual(presentation.slide_width.pt, 960)
            self.assertAlmostEqual(presentation.slide_height.pt, 540)
            first, second = presentation.slides
            self.assertEqual(first.shapes[0].image.ext, "jpg")
            self.assertGreater(len(first.shapes[0].image.blob), 1000)
            self.assertEqual(first.shapes[2].text, "Xiaomi YU7")
            self.assertIn("Introduce the product", first.notes_slide.notes_text_frame.text)
            table = next(shape.table for shape in second.shapes if shape.has_table)
            self.assertEqual(table.cell(1, 1).text, "3.23 s")
            self.assertTrue(table.cell(1, 1).text_frame.paragraphs[0].runs[0].font.bold)
            self.assertEqual(len(second._element.xpath("./p:timing/p:bldLst/p:bldGraphic/p:bldAsOne")), 1)
            self.assertTrue(any(run.hyperlink.address for shape in second.shapes if shape.has_text_frame for paragraph in shape.text_frame.paragraphs for run in paragraph.runs))
            for slide in presentation.slides:
                shape_ids = {str(shape.shape_id) for shape in slide.shapes}
                targets = slide._element.xpath("./p:timing//p:spTgt/@spid")
                self.assertTrue(targets)
                self.assertTrue(set(targets) <= shape_ids)
                timing_ids = slide._element.xpath("./p:timing//p:cTn/@id")
                self.assertEqual(len(timing_ids), len(set(timing_ids)))
                self.assertEqual(len(slide._element.xpath("./p:timing//p:cTn[@presetClass='entr']")), 2)
            with zipfile.ZipFile(archive) as project:
                self.assertEqual(set(project.namelist()), {"product-brief.pptd", "pages/01-cover.page", "pages/02-specifications.page", "media/yu7-exterior.jpg"})
                restored = root / "restored"
                project.extractall(restored)
            rebuilt = export_pptx(restored / source.name, root / "rebuilt.pptx")
            self.assertEqual(rebuilt["slides"], 2)
            self.assertEqual(rebuilt["animations"], 4)

    def test_pptd_rejects_external_resources_and_unsupported_effects(self):
        with tempfile.TemporaryDirectory(prefix="ppt-gen-validation-") as directory:
            root = Path(directory)
            source = root / "presentation.pptd"
            page = root / "cover.page"
            output = root / "presentation.pptx"
            manifest = {"version": "v2", "size": [960, 540], "pages": ["../outside.page"]}
            source.write_text(yaml.safe_dump(manifest), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "outside the PPTD directory"):
                export_pptx(source, output)
            manifest["pages"] = ["cover.page"]
            source.write_text(yaml.safe_dump(manifest), encoding="utf-8")
            slide = {"elements": [{"elementId": "title", "elementType": "text", "bounds": [60, 60, 500, 60], "content": {"text": "Slide"}}], "animations": [{"elementId": "title", "effect": "spin"}]}
            page.write_text(yaml.safe_dump(slide), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Unsupported animation"):
                export_pptx(source, output)
            self.assertFalse(output.exists())

    def test_bilingual_slides_notes_and_existing_output(self):
        source = SKILL_ROOT / "tests/fixtures/local-slides.drawio"
        with tempfile.TemporaryDirectory(prefix="ppt-gen-test-") as directory:
            root = Path(directory)
            notes = root / "notes.md"
            notes.write_text("## Slide 1\nLocal editable slides.\n## \u7b2c 2 \u9875\n\u4e2d\u6587\u8bb2\u7a3f\n", encoding="utf-8")
            output = root / "slides.pptx"
            result = export_pptx(source, output, notes=notes)
            presentation = Presentation(output)
            self.assertEqual(result["slides"], 2)
            self.assertEqual(result["warnings"], [])
            self.assertAlmostEqual(presentation.slide_width.inches, 20)
            self.assertAlmostEqual(presentation.slide_height.inches, 11.25)
            self.assertEqual(len(presentation.slides), 2)
            self.assertEqual(presentation.slides[0].notes_slide.notes_text_frame.text, "Local editable slides.")
            self.assertEqual(presentation.slides[1].notes_slide.notes_text_frame.text, "\u4e2d\u6587\u8bb2\u7a3f")
            texts = []
            for slide in presentation.slides:
                self.assertEqual(len(slide._element.xpath("./p:transition/p:fade")), 1)
                for shape in slide.shapes:
                    if shape.has_text_frame:
                        self.assertTrue(shape.text_frame.word_wrap)
                        texts.append(shape.text)
            self.assertIn("PPT_Gen", texts)
            self.assertIn("\u672c\u5730\u751f\u6210\u4e0e\u53ef\u7f16\u8f91\u4ea4\u4ed8", texts)
            before = output.read_bytes()
            with self.assertRaises(FileExistsError):
                export_pptx(source, output)
            self.assertEqual(output.read_bytes(), before)
            self.assertIsNotNone(find_font_path("DejaVu Sans"))


if __name__ == "__main__":
    unittest.main()
