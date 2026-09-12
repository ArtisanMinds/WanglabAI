import importlib.util
from pathlib import Path
import tempfile
import unittest

from docx import Document

SKILL_ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("gongwen_render", SKILL_ROOT / "scripts/render_docx.py")
renderer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(renderer)


class OfficialDocumentRenderingTests(unittest.TestCase):
    def test_example_preserves_content_tables_metadata_and_existing_files(self):
        source = SKILL_ROOT / "examples/meeting-notice.md"
        source_before = source.read_bytes()
        with tempfile.TemporaryDirectory(prefix="gongwen-render-") as directory:
            output = Path(directory) / "notice.docx"
            renderer.render(source, output, None)
            document = Document(output)
            paragraphs = [paragraph.text for paragraph in document.paragraphs]
            self.assertEqual(paragraphs[0], "Notice of the Laboratory Safety Review")
            self.assertIn("Research teams\u3001Laboratory operations\uff1a", paragraphs)
            self.assertIn("Research Office", paragraphs)
            self.assertIn("September 15, 2026", paragraphs)
            self.assertEqual(document.core_properties.author, "Research Office")
            self.assertEqual(len(document.tables), 1)
            self.assertEqual(document.tables[0].cell(1, 0).text, "Equipment checklist")
            self.assertAlmostEqual(document.sections[0].page_width.mm, 210, places=1)
            before = output.read_bytes()
            with self.assertRaises(FileExistsError):
                renderer.render(source, output, None)
            self.assertEqual(output.read_bytes(), before)
        self.assertEqual(source.read_bytes(), source_before)

    def test_chinese_reference_notice_is_not_deleted_and_type_overrides_front_matter(self):
        with tempfile.TemporaryDirectory(prefix="gongwen-chinese-") as directory:
            source = Path(directory) / "notice.md"
            output = Path(directory) / "notice.docx"
            source.write_text(
                "---\ndoc_type: invalid\n---\n# \u5173\u4e8e\u5b9e\u9a8c\u5b89\u5168\u7684\u901a\u77e5\n\n"
                "\u672c\u6587\u4ec5\u4f9b\u53c2\u8003\uff0c\u5177\u4f53\u5b89\u6392\u5f85\u786e\u8ba4\u3002\n",
                encoding="utf-8",
            )
            renderer.render(source, output, "notice")
            text = "\n".join(paragraph.text for paragraph in Document(output).paragraphs)
            self.assertIn("\u672c\u6587\u4ec5\u4f9b\u53c2\u8003\uff0c\u5177\u4f53\u5b89\u6392\u5f85\u786e\u8ba4\u3002", text)
            self.assertNotIn("GongWen-skill-AI", text)


if __name__ == "__main__":
    unittest.main()
