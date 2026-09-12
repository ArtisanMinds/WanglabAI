from pathlib import Path

from docx import Document
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls
import pytest


@pytest.fixture
def extract_docx(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1]))
    from open_terminal.utils.documents import extract_docx

    return extract_docx


def test_word_paragraphs_and_tables_keep_document_order(extract_docx, tmp_path):
    document = Document()
    document.add_paragraph("Before table")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Item"
    table.cell(0, 1).text = "Value"
    document.add_paragraph("After table")
    path = tmp_path / "ordered.docx"
    document.save(path)
    original = path.read_bytes()

    assert extract_docx(str(path)) == "Before table\nItem\tValue\nAfter table"
    assert path.read_bytes() == original


def test_word_reads_current_revisions_without_changing_file(extract_docx, tmp_path):
    document = Document()
    body = document.element.body
    body.insert(0, parse_xml(f"""
        <w:p {nsdecls('w')}>
            <w:pPr><w:pPrChange><w:pPr><w:rPr><w:del/></w:rPr></w:pPr></w:pPrChange></w:pPr>
            <w:r><w:t>Current:</w:t></w:r>
            <w:del><w:r><w:delText>old</w:delText></w:r></w:del>
            <w:ins><w:r><w:t>new</w:t></w:r></w:ins>
            <w:moveFrom><w:r><w:t>previous-location</w:t></w:r></w:moveFrom>
            <w:moveTo><w:r><w:t>-moved</w:t></w:r></w:moveTo>
        </w:p>
    """))
    body.insert(1, parse_xml(f"""
        <w:p {nsdecls('w')}>
            <w:pPr><w:rPr><w:del/></w:rPr></w:pPr>
            <w:r><w:t>Joined</w:t></w:r>
        </w:p>
    """))
    document.add_paragraph("-paragraph")
    path = tmp_path / "revisions.docx"
    document.save(path)
    original = path.read_bytes()

    assert extract_docx(str(path)) == "Current:new-moved\nJoined-paragraph"
    assert path.read_bytes() == original


def test_word_excludes_deleted_rows_and_cells(extract_docx, tmp_path):
    document = Document()
    table = document.add_table(rows=3, cols=1)
    table.cell(0, 0).text = "Current row"
    table.cell(1, 0).text = "Deleted row"
    table.cell(2, 0).text = "Deleted cell"
    table.rows[1]._tr.get_or_add_trPr().append(
        parse_xml(f'<w:del {nsdecls("w")}/>')
    )
    table.cell(2, 0)._tc.get_or_add_tcPr().append(
        parse_xml(f'<w:cellDel {nsdecls("w")}/>')
    )
    path = tmp_path / "table-revisions.docx"
    document.save(path)

    assert extract_docx(str(path)).strip() == "Current row"
