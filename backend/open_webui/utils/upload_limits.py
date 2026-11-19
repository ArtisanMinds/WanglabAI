"""Upload admission limits, including multipart framing overhead."""

from fastapi import HTTPException, Request
from starlette.formparsers import MultiPartException

MAX_UPLOAD_BYTES = 50 * 1024 * 1024
MAX_COMPOSER_FILES = 20
MAX_WORKSPACE_UPLOAD_BYTES = 512 * 1024 * 1024
MAX_MULTIPART_BYTES = MAX_UPLOAD_BYTES + 1024 * 1024
UPLOAD_TOO_LARGE = "File exceeds the 50 MiB upload limit"
# Library supplementary materials (videos, datasets) stream to disk; nginx admits 2048M.
MAX_SUPPLEMENT_BYTES = 1024 ** 3
SUPPLEMENT_TOO_LARGE = "Supplementary materials are limited to 1 GB per file"


def validate_upload_headers(request: Request, *, max_bytes: int = MAX_UPLOAD_BYTES) -> int | None:
    """Reject declared oversized uploads before reading the request body."""
    declared = None
    for name, maximum in (("x-file-size", max_bytes), ("content-length", max_bytes + 1024 * 1024)):
        raw = request.headers.get(name)
        if raw is None:
            continue
        try:
            value = int(raw)
        except ValueError as error:
            raise HTTPException(status_code=400, detail="Invalid upload size") from error
        if value < 0:
            raise HTTPException(status_code=400, detail="Invalid upload size")
        if value > maximum:
            raise HTTPException(status_code=413, detail=f"File exceeds the {max_bytes // (1024 * 1024)} MiB upload limit")
        if name == "x-file-size":
            declared = value
    return declared


def bounded_upload_request(request: Request) -> Request:
    """Count received bytes as well as headers; the multipart parser cleans up on rejection."""
    validate_upload_headers(request)
    received = 0

    async def receive():
        nonlocal received
        message = await request.receive()
        if message["type"] == "http.disconnect":
            raise MultiPartException("Upload cancelled")
        received += len(message.get("body", b""))
        if received > MAX_MULTIPART_BYTES:
            raise MultiPartException(UPLOAD_TOO_LARGE)
        return message

    return Request(request.scope, receive)
