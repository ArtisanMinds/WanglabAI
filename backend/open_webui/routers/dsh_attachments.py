"""User-owned composer attachments, retained outside executable workspaces."""

import asyncio
import base64
import errno
import os
import shutil
import tempfile
import time
import uuid
from pathlib import Path
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy.exc import OperationalError
from starlette.background import BackgroundTask
from starlette.datastructures import UploadFile as StarletteUploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.formparsers import MultiPartException

from open_webui.config import UPLOAD_DIR
from open_webui.internal.db import get_db
from open_webui.models.files import File as FileRecord, FileForm, Files
from open_webui.utils.auth import get_verified_user
from open_webui.utils.upload_limits import (
    MAX_UPLOAD_BYTES, UPLOAD_TOO_LARGE, bounded_upload_request, validate_upload_headers,
)

router = APIRouter()
_DRAFT_MARKER = "wangh_draft_attachment"


async def _composer_upload(request: Request, user=Depends(get_verified_user)):
    declared = validate_upload_headers(request)
    directory = Path(UPLOAD_DIR)
    if declared is not None and declared > await asyncio.to_thread(
        lambda: min(shutil.disk_usage(directory).free, shutil.disk_usage(tempfile.gettempdir()).free)
    ):
        raise HTTPException(status_code=507, detail="Insufficient storage space")
    limited = bounded_upload_request(request)
    try:
        async with limited.form(max_files=1, max_fields=0) as form:
            file = form.get("file")
            if not isinstance(file, StarletteUploadFile):
                raise HTTPException(status_code=400, detail="A file is required")
            if file.size is not None and file.size > MAX_UPLOAD_BYTES:
                raise HTTPException(status_code=413, detail=UPLOAD_TOO_LARGE)
            yield file
    except (MultiPartException, StarletteHTTPException) as error:
        if getattr(error, "detail", None) == UPLOAD_TOO_LARGE or getattr(error, "message", None) == UPLOAD_TOO_LARGE:
            raise HTTPException(status_code=413, detail=UPLOAD_TOO_LARGE) from error
        raise
    except OSError as error:
        if error.errno in {errno.ENOSPC, errno.EDQUOT}:
            raise HTTPException(status_code=507, detail="Insufficient storage space") from error
        raise


def _owned_attachment(attachment_id: str, user):
    file = Files.get_file_by_id_and_user_id(attachment_id, str(user.id))
    if file is None or not (file.meta or {}).get("data", {}).get(_DRAFT_MARKER):
        raise HTTPException(status_code=404, detail="Attachment not found")
    return file


@router.post("/attachments")
async def stage_attachment(
    request: Request,
    file: UploadFile = Depends(_composer_upload),
    user=Depends(get_verified_user),
) -> dict:
    """Store a draft without creating a chat, session, or Executor."""
    filename = os.path.basename((file.filename or "").replace("\\", "/"))
    if filename in {"", ".", ".."} or "\x00" in filename:
        raise HTTPException(status_code=400, detail="Invalid filename")
    def store():
        attachment_id = str(uuid.uuid4())
        directory = Path(UPLOAD_DIR) / ".composer"
        directory.mkdir(mode=0o700, exist_ok=True)
        path = directory / attachment_id
        try:
            if file.size is not None and file.size > MAX_UPLOAD_BYTES:
                raise HTTPException(status_code=413, detail=UPLOAD_TOO_LARGE)
            available = shutil.disk_usage(directory).free
            if file.size is not None and file.size > available:
                raise HTTPException(status_code=507, detail="Insufficient storage space")
            descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(descriptor, "wb") as destination:
                size = 0
                while chunk := file.file.read(1024 * 1024):
                    size += len(chunk)
                    if size > MAX_UPLOAD_BYTES:
                        raise HTTPException(status_code=413, detail=UPLOAD_TOO_LARGE)
                    if size > available:
                        raise HTTPException(status_code=507, detail="Insufficient storage space")
                    destination.write(chunk)
            saved = Files.insert_new_file(str(user.id), FileForm(
                id=attachment_id,
                filename=filename,
                path=str(path),
                meta={"name": filename, "content_type": file.content_type, "size": size, "data": {_DRAFT_MARKER: True}},
            ))
            if saved is None:
                raise HTTPException(status_code=500, detail="Attachment could not be saved")
            return saved
        except BaseException as error:
            path.unlink(missing_ok=True)
            if isinstance(error, OSError) and error.errno in {errno.ENOSPC, errno.EDQUOT}:
                raise HTTPException(status_code=507, detail="Insufficient storage space") from error
            raise

    saved = await asyncio.to_thread(store)
    return {"id": saved.id, "name": saved.filename, "size": saved.meta["size"]}


@router.get("/attachments/{attachment_id}/content")
async def download_attachment(attachment_id: str, user=Depends(get_verified_user)):
    file = await asyncio.to_thread(_owned_attachment, attachment_id, user)
    try:
        source = await asyncio.to_thread(open, file.path, "rb")
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail="Attachment not found") from error

    async def stream():
        try:
            while chunk := await asyncio.to_thread(source.read, 1024 * 1024):
                yield chunk
        finally:
            source.close()

    # An opened download can finish even when the composer removes its cache.
    return StreamingResponse(
        stream(),
        media_type="application/octet-stream",
        background=BackgroundTask(source.close),
        headers={
            "Content-Length": str(os.fstat(source.fileno()).st_size),
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(file.filename, safe='')}",
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/attachments/{attachment_id}/preview")
async def preview_attachment(attachment_id: str, user=Depends(get_verified_user)) -> dict:
    from open_webui.routers.dsh_web import (
        _WORKSPACE_FILE_MAX_BYTES,
        _workspace_media_type,
        _workspace_media_type_is_text,
    )

    file = await asyncio.to_thread(_owned_attachment, attachment_id, user)

    def read():
        try:
            with open(file.path, "rb") as source:
                return source.read(_WORKSPACE_FILE_MAX_BYTES + 1)
        except FileNotFoundError as error:
            raise HTTPException(status_code=404, detail="Attachment not found") from error

    content = await asyncio.to_thread(read)
    if len(content) > _WORKSPACE_FILE_MAX_BYTES:
        raise HTTPException(status_code=413, detail="File is too large to preview")
    media_type = _workspace_media_type(file.filename)
    text = None
    if _workspace_media_type_is_text(media_type) or media_type == "application/octet-stream":
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError:
            if _workspace_media_type_is_text(media_type):
                raise HTTPException(status_code=400, detail="File is not valid UTF-8")
    return {
        "path": file.filename,
        "mediaType": "text/plain" if text is not None and media_type == "application/octet-stream" else media_type,
        "encoding": "utf8" if text is not None else "base64",
        "content": text if text is not None else base64.b64encode(content).decode("ascii"),
        "size": len(content),
    }


@router.delete("/attachments/{attachment_id}")
async def discard_attachment(attachment_id: str, user=Depends(get_verified_user)) -> dict:
    """Remove only the cache entry explicitly removed from the composer."""
    def discard():
        with get_db() as db:
            try:
                record = db.query(FileRecord).filter_by(id=attachment_id, user_id=str(user.id)).with_for_update(nowait=True).first()
            except OperationalError as error:
                raise HTTPException(status_code=409, detail="Attachment is being sent") from error
            if record is None or not (record.meta or {}).get("data", {}).get(_DRAFT_MARKER):
                raise HTTPException(status_code=404, detail="Attachment not found")
            Path(record.path).unlink(missing_ok=True)
            db.delete(record)
            db.commit()
        return {"removed": True}

    return await asyncio.to_thread(discard)


@router.post("/chats/{chat_id}/_wangh/attachments/{attachment_id}/commit")
async def commit_attachment(
    request: Request,
    chat_id: str,
    attachment_id: str,
    user=Depends(get_verified_user),
) -> dict:
    """Copy into the send target once; retries reuse the recorded destination."""
    from open_webui.routers.dsh_web import (
        _resolve_scoped_surface_context,
        _upload_dsh_workspace_file,
    )

    context = await _resolve_scoped_surface_context(request, user, chat_id)
    target_key = f"{context.chat_id}:{context.workspace_root}"
    with get_db() as db:
        try:
            record = db.query(FileRecord).filter_by(id=attachment_id, user_id=str(user.id)).with_for_update(nowait=True).first()
        except OperationalError as error:
            raise HTTPException(status_code=409, detail="Attachment is being sent") from error
        if record is None or not (record.meta or {}).get("data", {}).get(_DRAFT_MARKER):
            raise HTTPException(status_code=404, detail="Attachment not found")
        metadata = dict(record.meta)
        data = dict(metadata["data"])
        destinations = dict(data.get("destinations", {}))
        if target_key in destinations:
            return destinations[target_key]
        # Reuse the normal streamed upload and quota accounting. HTTPX only
        # encodes multipart here; no additional network client is opened.
        with open(record.path, "rb") as source:
            encoded = httpx.Request(
                "POST", "http://attachment.local/",
                files={"file": (record.filename, source, metadata.get("content_type") or "application/octet-stream")},
            )
            chunks = iter(encoded.stream)

            async def receive():
                chunk = await asyncio.to_thread(next, chunks, None)
                return {"type": "http.request", "body": chunk or b"", "more_body": chunk is not None}

            scope = dict(request.scope)
            scope["query_string"] = b""
            scope["headers"] = [
                (name, value) for name, value in scope.get("headers", [])
                if name.lower() not in {b"content-type", b"content-length"}
            ] + [
                (name.encode("ascii"), value.encode("ascii"))
                for name, value in encoded.headers.items()
                if name in {"content-type", "content-length"}
            ]
            result = await _upload_dsh_workspace_file(Request(scope, receive), user, context)
        destinations[target_key] = result
        data["destinations"] = destinations
        data["chat_id"] = context.chat_id
        metadata["data"] = data
        record.meta = metadata
        record.updated_at = int(time.time())
        db.commit()
        return result
