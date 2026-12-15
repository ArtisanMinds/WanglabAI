"""User-owned composer attachments, retained outside executable workspaces."""

import asyncio
import base64
import errno
import hashlib
import os
import shutil
import tempfile
import time
import uuid
from dataclasses import replace
from pathlib import Path, PurePosixPath
from urllib.parse import urlencode

import httpx
import aiohttp
from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile
from fastapi.responses import Response
from sqlalchemy.exc import OperationalError
from starlette.datastructures import UploadFile as StarletteUploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.formparsers import MultiPartException

from open_webui.config import UPLOAD_DIR
from open_webui.internal.db import get_db
from open_webui.models.files import File as FileRecord, FileForm, Files
from open_webui.utils.auth import get_verified_user
from open_webui.utils.agent_terminal import mint_executor_route_token
from open_webui.utils.dsh_file_attachments import (
    committed_attachment_path, native_file_reference, retained_attachment_reference, lookup_owned_native_attachment_refs,
)
from open_webui.utils.opened_file_response import OpenedFileResponse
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
    from open_webui.routers.agent_files import _relative_path

    relative_path = _relative_path(request.query_params.get("relative_path") or filename)
    if PurePosixPath(relative_path).name != filename:
        raise HTTPException(status_code=400, detail="Invalid attachment path")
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
                digest = hashlib.sha256()
                while chunk := file.file.read(1024 * 1024):
                    size += len(chunk)
                    if size > MAX_UPLOAD_BYTES:
                        raise HTTPException(status_code=413, detail=UPLOAD_TOO_LARGE)
                    if size > available:
                        raise HTTPException(status_code=507, detail="Insufficient storage space")
                    destination.write(chunk)
                    digest.update(chunk)
            saved = Files.insert_new_file(str(user.id), FileForm(
                id=attachment_id,
                filename=filename,
                path=str(path),
                meta={"name": filename, "content_type": file.content_type, "size": size,
                      "data": {_DRAFT_MARKER: True, "relative_path": relative_path,
                               "original_file_ref": {"attachmentId": "sha256:" + digest.hexdigest(),
                                                     "name": filename, "bytes": size}}},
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
    return {"id": saved.id, "name": saved.filename, "size": saved.meta["size"], "relative_path": relative_path}


async def _attachment_matches(request: Request, user):
    try:
        value = await request.json()
    except (TypeError, ValueError) as error:
        raise HTTPException(400, "Invalid attachment reference") from error
    reference = native_file_reference(value)
    if reference is None:
        raise HTTPException(400, "Invalid attachment reference")
    matches = await asyncio.to_thread(lookup_owned_native_attachment_refs, str(user.id), [reference])
    if not matches:
        raise HTTPException(404, "Attachment not found")
    return value, sorted(matches, key=lambda match: (match[0].created_at or 0, match[0].id), reverse=True)


@router.post("/attachments/resolve")
async def resolve_attachment(request: Request, user=Depends(get_verified_user)) -> dict:
    """Resolve a sent file card to its owned original, independent of workspace renames."""
    _, matches = await _attachment_matches(request, user)
    record, _ = matches[0]
    return {"id": record.id, "name": record.filename, "created_at": record.created_at}


@router.post("/chats/{chat_id}/_wangh/attachments/resolve")
async def resolve_workspace_attachment(request: Request, chat_id: str, user=Depends(get_verified_user)) -> dict:
    """Follow an owned upload's current workspace destination, retaining original-preview fallback."""
    from open_webui.routers.dsh_web import (
        _resolve_scoped_surface_context, _current_draft_workspace_context,
        _current_folder_file_scope, _resolved_folder_resource_path,
        _open_scoped_workspace_download,
    )

    context = await _resolve_scoped_surface_context(request, user, chat_id)
    value, matches = await _attachment_matches(request, user)
    if value.get("sessionId") != context.harness_session_id:
        raise HTTPException(409, "Session changed")
    context = await _current_draft_workspace_context(user, context)
    scope = await _current_folder_file_scope(user, context)
    matches.sort(key=lambda match: (match[0].meta or {}).get("data", {}).get("native_session_id")
                 == context.harness_session_id, reverse=True)
    seen = set()
    for record, _ in matches:
        destinations = (record.meta or {}).get("data", {}).get("destinations", {})
        for key, destination in destinations.items():
            path = committed_attachment_path(key, destination)
            if path is None or path in seen:
                continue
            seen.add(path)
            resource = await _resolved_folder_resource_path(request, context, user, scope, path)
            if resource is None:
                continue
            # The workspace copy may have been edited; identity comes from its
            # tracked destination, never its current bytes or displayed name.
            upstream = await _open_scoped_workspace_download(request, user, context, resource.path,
                method="HEAD", workspace_root=resource.scope.root)
            try:
                if upstream.status in {200, 206}:
                    return {"id": record.id, "path": resource.view_path}
                if upstream.status not in {403, 404}:
                    raise HTTPException(502, "Workspace file could not be read")
            finally:
                upstream.release()
    return {"id": matches[0][0].id, "path": None}


@router.api_route("/attachments/{attachment_id}/content", methods=["GET", "HEAD"])
async def download_attachment(attachment_id: str, user=Depends(get_verified_user)):
    file = await asyncio.to_thread(_owned_attachment, attachment_id, user)
    try:
        source = await asyncio.to_thread(open, file.path, "rb")
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail="Attachment not found") from error

    return OpenedFileResponse(
        source,
        media_type="application/octet-stream",
        filename=file.filename,
        content_disposition_type="attachment",
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.api_route("/attachments/{attachment_id}/office", methods=["GET", "HEAD"])
async def preview_office_attachment(request: Request, attachment_id: str, user=Depends(get_verified_user)):
    """Convert a draft in its owner's Executor; original bytes never enter chat history."""
    from open_webui.routers.dsh_web import (
        _get_proxy_session, _resolve_terminal_target, _terminal_target,
        _upstream_url, _WorkspaceDownloadResponse, _WORKSPACE_FILE_MAX_BYTES,
    )

    file = await asyncio.to_thread(_owned_attachment, attachment_id, user)
    if Path(file.filename).suffix.lower() not in {".doc", ".docx", ".ppt", ".pptx"}:
        raise HTTPException(415, "Unsupported Office document")
    try:
        source = await asyncio.to_thread(open, file.path, "rb")
    except FileNotFoundError as error:
        raise HTTPException(404, "Attachment not found") from error
    try:
        stat = os.fstat(source.fileno())
        size = stat.st_size
        if size > _WORKSPACE_FILE_MAX_BYTES:
            raise HTTPException(413, "File is too large to preview")
        target = _terminal_target(await _resolve_terminal_target(request, user))
        session = await _get_proxy_session()
        key = hashlib.sha256(repr((file.id, file.filename, stat.st_dev, stat.st_ino, size,
                                  stat.st_mtime_ns, stat.st_ctime_ns)).encode()).hexdigest()
        headers = {**target.headers,
                   **{key: value for key, value in request.headers.items() if key.lower() in {"range", "if-range"}}}
        timeout = aiohttp.ClientTimeout(total=None, connect=15, sock_read=90)
        upstream = await session.request(
            request.method, _upstream_url(target, "files/preview", urlencode({"key": key})),
            headers=headers, timeout=timeout,
        )

        async def original():
            while chunk := await asyncio.to_thread(source.read, 1024 * 1024):
                yield chunk

        if upstream.status == 404:
            upstream.release()
            upstream = await session.request(
                "POST", _upstream_url(target, "files/preview", urlencode({"filename": file.filename, "key": key})),
                data=original(),
                headers={**headers, "Content-Type": "application/octet-stream", "Content-Length": str(size)},
                timeout=timeout,
            )
    finally:
        source.close()
    if upstream.status not in {200, 206, 400, 416}:
        upstream.release()
        raise HTTPException(upstream.status if upstream.status in {413, 422, 429, 503, 504} else 502,
                            "Office document could not be previewed")
    response = _WorkspaceDownloadResponse(upstream, file.filename, inline_pdf=True)
    if request.method == "HEAD":
        upstream.release()
        return Response(status_code=upstream.status, headers=dict(response.headers))
    return response


@router.api_route("/attachments/{attachment_id}/pdf", methods=["GET", "HEAD"])
async def preview_pdf_attachment(attachment_id: str, user=Depends(get_verified_user)):
    """Let the native reader request PDF byte ranges without Base64 or an Executor."""
    from open_webui.routers.dsh_web import _WORKSPACE_FILE_MAX_BYTES

    file = await asyncio.to_thread(_owned_attachment, attachment_id, user)
    if Path(file.filename).suffix.lower() != ".pdf":
        raise HTTPException(status_code=415, detail="Only PDF files support inline preview")
    try:
        source = await asyncio.to_thread(open, file.path, "rb")
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail="Attachment not found") from error
    try:
        if os.fstat(source.fileno()).st_size > _WORKSPACE_FILE_MAX_BYTES:
            raise HTTPException(status_code=413, detail="File is too large to preview")
        return OpenedFileResponse(
            source,
            media_type="application/pdf",
            filename=file.filename,
            content_disposition_type="inline",
            headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
        )
    except BaseException:
        source.close()
        raise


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
            from open_webui.models.cleanup import enqueue_cleanup

            if record.path:
                enqueue_cleanup(db, "file", {"path": record.path})
            db.delete(record)
            db.commit()
        return {"removed": True}

    return await asyncio.to_thread(discard)


async def _verify_attachment_destination(request, user, context, destination_root, record, destination):
    """Reuse a receipt only after the current owned Executor verifies its bytes.

    An empty successful verification confirms a missing or changed copy. Route,
    authorization and protocol failures must never trigger a replacement upload.
    """
    from open_webui.routers.dsh_web import (
        _executor_workspace_read_with_route_retry, _resolve_terminal_target,
        _terminal_auth_token, _terminal_http, _terminal_json_object, _terminal_session_id,
    )

    reference = await asyncio.to_thread(retained_attachment_reference, record)
    if reference is None:
        raise HTTPException(404, "Attachment original is unavailable")
    absolute = committed_attachment_path(f"workspace:{destination_root}", destination)
    if absolute is None or not PurePosixPath(absolute).is_relative_to(destination_root):
        raise HTTPException(502, "Invalid attachment destination")
    target = await _resolve_terminal_target(request, user, context_id=context.terminal_context_id)
    if not target.direct:
        raise HTTPException(503, "A direct workspace route is required")
    terminal_id = _terminal_session_id(str(user.id), context.chat_id, destination_root)

    async def verify(current_target):
        if not current_target.direct:
            raise HTTPException(503, "A direct workspace route is required")
        capability = mint_executor_route_token(
            _terminal_auth_token(current_target), run_id=f"workspace:{context.chat_id}",
            session_id=context.harness_session_id, cwd=destination_root,
            expires_at=int(time.time()) + 60, sandbox_mode="read-only",
        )
        scoped = replace(current_target, headers={"Authorization": f"Bearer {capability}"})
        return await _terminal_http(
            scoped, "POST", "executor/v1/fs", terminal_id,
            payload={"action": "verifyAttachments", "files": [{**reference, "path": absolute}]},
            max_response_bytes=8192,
        )

    try:
        _, code, body = await _executor_workspace_read_with_route_retry(request, user, context, target, verify)
    except (aiohttp.ClientError, asyncio.TimeoutError) as error:
        raise HTTPException(503, "Attachment destination could not be verified") from error
    if code != 200:
        raise HTTPException(code if code in {401, 403, 429, 503, 504} else 502,
                            "Attachment destination could not be verified")
    payload = _terminal_json_object(body)
    paths = payload.get("attachment_paths") if payload is not None else None
    if paths == []:
        return None
    if not isinstance(paths, list) or len(paths) != 1 or not isinstance(paths[0], dict):
        raise HTTPException(502, "Invalid attachment verification response")
    verified = paths[0]
    canonical = committed_attachment_path("", {"absolute_path": verified.get("path")})
    if (
        native_file_reference(verified) != reference
        or verified.get("root") != destination_root
        or canonical is None or not PurePosixPath(canonical).is_relative_to(destination_root)
    ):
        raise HTTPException(502, "Invalid attachment verification response")
    return {**destination, "absolute_path": canonical}


@router.post("/chats/{chat_id}/_wangh/attachments/{attachment_id}/commit")
async def commit_attachment(
    request: Request,
    chat_id: str,
    attachment_id: str,
    user=Depends(get_verified_user),
) -> dict:
    """Copy into the send target; reuse only a checksum-verified destination."""
    from open_webui.routers.dsh_web import (
        _current_folder_file_scope,
        _resolve_scoped_surface_context,
        _terminal_execution_context,
        _upload_dsh_workspace_file,
    )

    context = await _resolve_scoped_surface_context(request, user, chat_id)
    folder = await _current_folder_file_scope(user, context)
    session = getattr(context, "session", None)
    state = session.get("context_state", {}) if isinstance(session, dict) else getattr(session, "context_state", {})
    if folder is None and (state or {}).get("workspace_folder_selected") is True:
        # Receipt keys describe the physical send destination, which can be
        # private even when the retained native header still points at a folder.
        context = await _terminal_execution_context(user, context)
    destination_root = folder.root if folder is not None else context.workspace_root
    target_key = f"workspace:{destination_root}"
    with get_db() as db:
        try:
            record = db.query(FileRecord).filter_by(id=attachment_id, user_id=str(user.id)).with_for_update(nowait=True).first()
        except OperationalError as error:
            raise HTTPException(status_code=409, detail="Attachment is being sent") from error
        data = (record.meta or {}).get("data", {}) if record is not None else {}
        shared_copy = data.get("shared_chat_copy") is True and data.get("chat_id") == context.chat_id
        if record is None or not (data.get(_DRAFT_MARKER) or shared_copy):
            raise HTTPException(status_code=404, detail="Attachment not found")
        metadata = dict(record.meta)
        data = dict(metadata["data"])
        destinations = dict(data.get("destinations", {}))
        if shared_copy and destinations:
            return next(iter(destinations.values()))
        candidate = destinations.get(target_key)
        # Older receipts used the chat id even when two branches shared a cwd.
        # Reuse only a receipt whose physical destination is the same workspace.
        for key, destination in destinations.items() if candidate is None else ():
            if not isinstance(destination, dict):
                continue
            absolute = committed_attachment_path(key, destination)
            if absolute is not None and PurePosixPath(absolute).is_relative_to(destination_root):
                candidate = {**destination, "absolute_path": absolute}
                break
        if candidate is not None:
            verified = await _verify_attachment_destination(
                request, user, context, destination_root, record, candidate,
            )
            if verified is not None:
                if destinations.get(target_key) == verified:
                    return verified
                destinations[target_key] = verified
                data["destinations"] = destinations
                metadata["data"] = data
                record.meta = metadata
                db.commit()
                return verified
        # Reuse the normal streamed upload and quota accounting. HTTPX only
        # encodes multipart here; no additional network client is opened.
        from open_webui.routers.agent_files import _relative_path

        relative = _relative_path(data.get("relative_path") or record.filename)
        destination_name = PurePosixPath(relative).name if shared_copy else record.filename
        try:
            source = open(record.path, "rb")
        except FileNotFoundError as error:
            raise HTTPException(404, "Attachment original is unavailable") from error
        with source:
            encoded = httpx.Request(
                "POST", "http://attachment.local/",
                files={"file": (destination_name, source, metadata.get("content_type") or "application/octet-stream")},
            )
            chunks = iter(encoded.stream)

            async def receive():
                chunk = await asyncio.to_thread(next, chunks, None)
                return {"type": "http.request", "body": chunk or b"", "more_body": chunk is not None}

            scope = dict(request.scope)
            directory = str(PurePosixPath(destination_root) / PurePosixPath(relative).parent)
            scope["query_string"] = urlencode({"directory": directory}).encode()
            scope["headers"] = [
                (name, value) for name, value in scope.get("headers", [])
                if name.lower() not in {b"content-type", b"content-length"}
            ] + [
                (name.encode("ascii"), value.encode("ascii"))
                for name, value in encoded.headers.items()
                if name in {"content-type", "content-length"}
            ]
            result = await _upload_dsh_workspace_file(Request(scope, receive), user, context)
        if "absolute_path" not in result:
            result = {**result, "absolute_path": str(PurePosixPath(destination_root) / result["path"])}
        destinations[target_key] = result
        data["destinations"] = destinations
        data["chat_id"] = context.chat_id
        metadata["data"] = data
        record.meta = metadata
        record.updated_at = int(time.time())
        db.commit()
        return result
