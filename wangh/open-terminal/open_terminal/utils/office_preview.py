"""LibreOffice preview conversion, adapted from DSH office-to-pdf and Open Terminal.

Each user Executor owns a bounded cache. Callers supply an already authorized
open file; conversion never reopens a workspace path or changes the original.
"""

import asyncio
import atexit
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import zipfile
from collections import OrderedDict
from contextlib import contextmanager, suppress
from typing import BinaryIO

from fastapi import HTTPException

OFFICE_EXTENSIONS = frozenset({".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx"})
MAX_PREVIEW_BYTES = 50 * 1024 * 1024
MAX_PDF_BYTES = 100 * 1024 * 1024
_CACHE_BYTES = 128 * 1024 * 1024
_cache: OrderedDict[str, tuple[Path, int]] = OrderedDict()
_versions: OrderedDict[tuple, str] = OrderedDict()
_directory: tempfile.TemporaryDirectory | None = None
_lock = threading.Lock()
_cache_lock = threading.Lock()
_readers = threading.BoundedSemaphore(8)


@contextmanager
def _conversion_slot():
    if not _lock.acquire(timeout=10):
        raise HTTPException(429, "Office preview is busy")
    try:
        yield
    finally:
        _lock.release()


def _open_version(version: tuple) -> BinaryIO | None:
    with _cache_lock:
        key = _versions.get(version)
        if key is None or key not in _cache:
            return None
        _versions.move_to_end(version)
        _cache.move_to_end(key)
        return _cache[key][0].open("rb")


def cached_office_preview(cache_key: str) -> BinaryIO | None:
    """Open an authorized draft revision without waiting behind unrelated conversions."""
    return _open_version(("draft", cache_key))


def editor_presentation(source: BinaryIO) -> BinaryIO | None:
    """Add a blank PowerPoint master only to slide-only packages for the editor."""
    try:
        with zipfile.ZipFile(source) as archive:
            parts = {entry.filename for entry in archive.infolist() if not entry.is_dir()}
            if 'ppt/slideMasters/slideMaster1.xml' in parts:
                return None
            slides = parts - {'[Content_Types].xml', '_rels/.rels', 'ppt/presentation.xml',
                              'ppt/_rels/presentation.xml.rels'}
            if not slides or not all(re.fullmatch(r'ppt/slides/slide[0-9]+\.xml', name) for name in slides):
                return None
            if sum(entry.file_size for entry in archive.infolist()) > MAX_PREVIEW_BYTES:
                return None
        from pptx import Presentation

        source.seek(0)
        original = Presentation(source)
        if len(original.slides) != len(slides) or len(original.slide_masters):
            return None
        # Use the same blank layout as ppt-gen. Keep each slide's XML, size and order.
        output = Presentation()
        output.slide_width, output.slide_height = original.slide_width, original.slide_height
        for slide in original.slides:
            target = output.slides.add_slide(output.slide_layouts[6]).element
            target.attrib.update(slide.element.attrib)
            target[:] = list(slide.element)
        with tempfile.TemporaryFile() as rendered:
            output.save(rendered)
            rendered.seek(0)
            return os.fdopen(os.dup(rendered.fileno()), 'rb')
    except (zipfile.BadZipFile, OSError, ValueError, TypeError, KeyError, AttributeError, SyntaxError, ImportError):
        return None
    finally:
        source.seek(0)


def _convert(source: BinaryIO, filename: str, cache_key: str | None = None, legacy: bool = False) -> BinaryIO:
    global _directory
    extension = Path(filename).suffix.lower()
    if legacy:
        if extension not in {".doc", ".ppt"}:
            raise HTTPException(415, "Expected DOC or PPT")
        extension += "x"
    if extension not in OFFICE_EXTENSIONS:
        raise HTTPException(415, "Unsupported Office document")
    metadata = os.fstat(source.fileno())
    if metadata.st_size > MAX_PREVIEW_BYTES:
        raise HTTPException(413, "File is too large to preview")
    version = ("draft", cache_key) if cache_key is not None else (
        extension, metadata.st_dev, metadata.st_ino, metadata.st_size,
        metadata.st_mtime_ns, metadata.st_ctime_ns,
    )
    cached = None if legacy else _open_version(version)
    if cached is not None:
        return cached
    executable = shutil.which("soffice") or shutil.which("libreoffice")
    if executable is None:
        raise HTTPException(503, "Office preview is unavailable")
    if not _readers.acquire(blocking=False):
        raise HTTPException(429, "Office preview is busy")
    try:
        # One conversion per Executor bounds CPU use and coalesces cache misses.
        with _conversion_slot():
            if _directory is None:
                _directory = tempfile.TemporaryDirectory(prefix="wanglab-office-preview-")
                atexit.register(_directory.cleanup)
            cache_root = Path(_directory.name)
            cached = None if legacy else _open_version(version)
            if cached is not None:
                return cached
            with tempfile.TemporaryDirectory(dir=cache_root) as scratch:
                directory = Path(scratch)
                original = directory / ("source" + extension)
                digest = None if legacy else hashlib.sha256(extension.encode())
                size = 0
                source.seek(0)
                before = os.fstat(source.fileno())
                with original.open("xb") as output:
                    while chunk := source.read(1024 * 1024):
                        size += len(chunk)
                        if size > MAX_PREVIEW_BYTES:
                            raise HTTPException(413, "File is too large to preview")
                        output.write(chunk)
                        if digest is not None:
                            digest.update(chunk)
                after = os.fstat(source.fileno())
                if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                    raise HTTPException(409, "The document changed; reopen its preview")
                if digest is not None:
                    key = digest.hexdigest()
                    with _cache_lock:
                        _versions[version] = key
                        while len(_versions) > 64:
                            _versions.popitem(last=False)
                        cached = _cache.get(key)
                        if cached is not None:
                            _cache.move_to_end(key)
                            return cached[0].open("rb")
                if extension.endswith("x"):
                    try:
                        with zipfile.ZipFile(original) as archive:
                            if legacy and ("word/document.xml" if extension == ".docx" else "ppt/presentation.xml") not in archive.namelist():
                                raise HTTPException(422, "Office document type does not match the original")
                            entries = archive.infolist()
                            if len(entries) > 10_000 or sum(e.file_size for e in entries) > 250 * 1024 * 1024:
                                raise HTTPException(413, "Document contents are too large to preview")
                    except zipfile.BadZipFile as error:
                        raise HTTPException(422, "Invalid Office document") from error
                profile = directory / "profile"
                (profile / "user").mkdir(parents=True)
                (profile / "user" / "registrymodifications.xcu").write_text(
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    '<oor:items xmlns:oor="http://openoffice.org/2001/registry">'
                    '<item oor:path="/org.openoffice.Office.Common/Security/Scripting">'
                    '<prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop>'
                    '</item></oor:items>', encoding="utf-8",
                )
                if legacy:
                    target = "doc:MS Word 97" if extension == ".docx" else "ppt:MS PowerPoint 97"
                else:
                    export_filter = ('impress_pdf_Export' if extension.startswith('.ppt')
                                     else 'calc_pdf_Export' if extension.startswith('.xls') else 'writer_pdf_Export')
                    options = json.dumps({"ReduceImageResolution": {"type": "boolean", "value": "true"},
                                          "MaxImageResolution": {"type": "long", "value": "192"}})
                    target = f"pdf:{export_filter}:{options}"
                command = [executable, "-env:UserInstallation=" + profile.as_uri(),
                           "--headless", "--nologo", "--nofirststartwizard", "--nodefault",
                           "--nolockcheck", "--convert-to", target, "--outdir", str(directory), str(original)]
                environment = {name: value for name, value in os.environ.items()
                               if not any(secret in name.upper() for secret in ("KEY", "SECRET", "TOKEN", "PASSWORD"))}
                with subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                      env=environment, start_new_session=True) as process:
                    try:
                        result = process.wait(timeout=60)
                    except subprocess.TimeoutExpired as error:
                        with suppress(ProcessLookupError):
                            os.killpg(process.pid, signal.SIGKILL)
                        process.wait()
                        raise HTTPException(504, "Office preview timed out") from error
                rendered = directory / ("source." + target.split(":", 1)[0])
                if result != 0 or not rendered.is_file():
                    raise HTTPException(422, "Office document could not be previewed")
                if legacy:
                    if rendered.stat().st_size > MAX_PREVIEW_BYTES:
                        raise HTTPException(413, "Saved document is too large")
                    with rendered.open("rb") as check:
                        if check.read(8) != bytes.fromhex("d0cf11e0a1b11ae1"):
                            raise HTTPException(422, "Invalid Office output")
                    return rendered.open("rb")
                pdf_size = rendered.stat().st_size
                if pdf_size > MAX_PDF_BYTES:
                    raise HTTPException(413, "Rendered document is too large to preview")
                with rendered.open("rb") as check:
                    if check.read(5) != b"%PDF-":
                        raise HTTPException(422, "Office preview returned an invalid PDF")
                with _cache_lock:
                    while _cache and (len(_cache) >= 8 or sum(item[1] for item in _cache.values()) + pdf_size > _CACHE_BYTES):
                        _, (old_path, _) = _cache.popitem(last=False)
                        old_path.unlink(missing_ok=True)
                    cached_path = cache_root / (key + ".pdf")
                    rendered.replace(cached_path)
                    _cache[key] = (cached_path, pdf_size)
                    return cached_path.open("rb")
    finally:
        _readers.release()


async def render_office_preview(source: BinaryIO, filename: str, cache_key: str | None = None, *, legacy: bool = False) -> BinaryIO:
    """Convert off the event loop, keeping input and output descriptors valid on cancellation."""
    task = asyncio.create_task(asyncio.to_thread(_convert, source, filename, cache_key, legacy))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        try:
            output = await task
        except Exception:
            pass  # A cancelled caller no longer observes a conversion failure.
        else:
            output.close()
        raise
