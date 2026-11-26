# Local Library structure runtime

This isolated service runs DocLayout-YOLO on GPU 0 and returns page regions.
It reuses a CUDA child process across pages, then terminates the child after
60 idle seconds. The ONNX allocator has a 3 GiB budget. The application
sends only locally rendered page images, authenticated using its Library token.
The service accepts no PDF paths and never downloads on an HTTP request.

Install `requirements.txt` into a private copy of the Library CUDA runtime.
Set `LIBRARY_STRUCTURE_PYTHON` to that environment's Python executable.
Explicitly install the pinned, checksummed model before starting the service:

```bash
"$LIBRARY_STRUCTURE_PYTHON" \
  backend/open_webui/utils/library/structure_runtime.py download \
  --models-root /home/SATA/WanglabAI/library-development/data/library/models/doclayout-yolo
bash wangh/runtime/library-structure/start.sh
```

The canonical WebUI configuration passes
`LIBRARY_STRUCTURE_URL=http://host.docker.internal:5177` and the existing
Library semantic bearer token. `/health` reports the installed ONNX Runtime GPU
version and whether the CUDA worker is loaded. `/layout` reports the version
imported by the CUDA worker. A CUDA provider load failure returns an error.
The document parser falls back to native extraction once per document if the
service is unavailable and records `structure_status` in the result metadata.

The WebUI parser uses PyMuPDF 2.2 for native glyph coordinates, cell rectangles
and original page numbering. Visual regions guide paragraph boundaries and
locate borderless tables. Production WebUI builds PyMuPDF against Tesseract
5.5.4 for text and word coordinates on scanned pages. Reading an existing
translation artifact continues to use its stored source version.

Preprocessing is adapted from the authorized PDFMathTranslate `doclayout.py`;
see `backend/open_webui/utils/library/PDFMATHTRANSLATE_NOTICES.txt` and the retained
AGPL-3.0 license. The pinned model cards declare Apache-2.0.
