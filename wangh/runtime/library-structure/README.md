# Local Library structure runtime

This isolated service runs DocLayout-YOLO on GPU 0 and returns page regions.
It reuses a CUDA child process across pages, then terminates the child after
60 idle seconds. The ONNX allocator has an 8 GiB budget. The preview application
sends only locally rendered page images, authenticated using its Library token.
The service accepts no PDF paths and never downloads on an HTTP request.

Install `requirements.txt` into the existing Library CUDA runtime. Explicitly
install the pinned, checksummed model before starting the service:

```bash
/home/SATA/WanglabAI/library-development/runtime/bin/python \
  backend/open_webui/utils/library/structure_runtime.py download \
  --models-root /home/SATA/WanglabAI/library-development/data/library/models/doclayout-yolo
bash wangh/runtime/library-structure/start.sh
```

The canonical `library-webui` preview configuration passes
`LIBRARY_STRUCTURE_URL=http://host.docker.internal:5177` and the existing
Library semantic bearer token. `/health` reports whether the CUDA worker is
loaded. GPU inference requires `CUDAExecutionProvider`; provider load failure
returns an error instead of silently switching this service to CPU inference.
The document parser falls back to native extraction once per document if the
service is unavailable and records `structure_status` in the result metadata.

The parser keeps PyMuPDF 1.26.7, native glyph coordinates, cell rectangles and
original page numbering. Visual regions guide paragraph boundaries and locate
borderless tables. Scan-only pages still require OCR for text. Existing saved
translation artifacts are unaffected until a separate document reparse is run.

Preprocessing is adapted from the authorized PDFMathTranslate `doclayout.py`;
see `backend/open_webui/utils/library/PDFMATHTRANSLATE_NOTICES.txt` and the retained
AGPL-3.0 license. The pinned model cards declare Apache-2.0.
