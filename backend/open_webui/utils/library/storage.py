"""Durable Library originals outside temporary attachments and Executors."""

import errno
import hashlib
import os
import re
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from fastapi import HTTPException

from open_webui.env import DATA_DIR
from open_webui.utils.upload_limits import MAX_UPLOAD_BYTES, UPLOAD_TOO_LARGE


@dataclass(frozen=True)
class StoredPDF:
    storage_key: str
    filename: str
    sha256: str
    size: int


def library_root() -> Path:
    return Path(DATA_DIR) / "library"


def document_path(storage_key: str) -> Path:
    # Only server-generated object keys are accepted, never user workspace paths.
    if not re.fullmatch(r"objects/[0-9a-f]{32}\.pdf", storage_key):
        raise ValueError("Invalid Library storage key")
    return library_root() / storage_key


def get_document_path(document) -> Path:
    return document_path(document.storage_key)


def artifact_path(storage_key: str) -> Path:
    if not re.fullmatch(r"artifacts/[0-9a-f]{32}-(?:mono|dual)\.pdf", storage_key):
        raise ValueError("Invalid Library artifact key")
    return library_root() / storage_key


def store_pdf(source: BinaryIO, filename: str, *, max_bytes: int = MAX_UPLOAD_BYTES) -> StoredPDF:
    filename = Path((filename or "").replace("\\", "/")).name
    if not filename or "\x00" in filename or len(filename) > 512 or Path(filename).suffix.lower() != ".pdf":
        raise HTTPException(415, "Choose a PDF file")
    storage_key = f"objects/{uuid.uuid4().hex}.pdf"
    destination = document_path(storage_key)
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    available = shutil.disk_usage(destination.parent).free
    digest = hashlib.sha256()
    size = 0
    header = b""
    try:
        descriptor = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(descriptor, "wb") as output:
            while chunk := source.read(1024 * 1024):
                if not header:
                    header = chunk[:1024]
                    if b"%PDF-" not in header:
                        raise HTTPException(415, "The file is not a PDF")
                size += len(chunk)
                if size > max_bytes:
                    raise HTTPException(413, UPLOAD_TOO_LARGE)
                if size > available:
                    raise HTTPException(507, "Insufficient storage space")
                output.write(chunk)
                digest.update(chunk)
            if size == 0:
                raise HTTPException(400, "The PDF file is empty")
            output.flush()
            os.fsync(output.fileno())
        return StoredPDF(storage_key, filename, digest.hexdigest(), size)
    except BaseException as error:
        destination.unlink(missing_ok=True)
        if isinstance(error, OSError) and error.errno in {errno.ENOSPC, errno.EDQUOT}:
            raise HTTPException(507, "Insufficient storage space") from error
        raise


def discard_staged_pdf(stored: StoredPDF) -> None:
    """Only remove a just-created object which has not become a retained document."""
    document_path(stored.storage_key).unlink(missing_ok=True)
