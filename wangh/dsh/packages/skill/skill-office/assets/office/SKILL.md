---
name: office
description: Create, read, edit, and validate Word, PowerPoint, and Excel files; render Office files and PDFs; convert or recalculate. Load first to enable document_render, document_convert, document_recalculate.
---

# Office tasks

`document_render`, `document_convert`, and `document_recalculate` become available on the next step; if one is missing later, load `office` again. Bundled Python includes `pypdf` for existing PDFs.

- python-docx, python-pptx, and openpyxl cannot open legacy `.doc`, `.ppt`, or `.xls` files; convert them with `document_convert` first.
- Word: edit runs to preserve formatting. For CJK, set both `w:eastAsia` and `run.font.name`. Save edits to the requested workspace file and read it back. Use a copy when requested.
- PowerPoint: render changed slides to check text overflow and overlap.
- Excel: openpyxl writes formulas without calculated values; use `document_recalculate` when results must show. Writing a DataFrame over a workbook drops its other sheets, formulas and formatting.

Keep originals for conversions, exports and other formats unless replacement is requested.
