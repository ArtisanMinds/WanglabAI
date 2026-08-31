---
name: pdf
description: Read, inspect, extract, OCR, and create PDF documents in the workspace.
whenToUse: Use for PDF reading, page-aware extraction, scanned-document OCR, or PDF generation.
---

Work only with files inside the current workspace.

- Inspect text PDFs with `pdftotext -layout` and preserve page boundaries in the result.
- For scanned pages, render only the needed pages with `pdftoppm`, then run Tesseract on those images.
- Cite the source filename and page number when summarizing or quoting document content.
- Use the existing workspace tools to write extracted text or generated files, and verify every output before reporting it.
- Do not claim that unreadable or missing pages were inspected.
