"""ONLYOFFICE Docs adapter over the existing chat-scoped workspace files.

The document service receives a capability for one opened file, never a user
login token or an Executor credential. Saves reuse conditional workspace upload.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import mimetypes
import os
import tempfile
import time
import uuid
from pathlib import PurePosixPath
from typing import Literal
from urllib.parse import unquote, urlencode, urlsplit, urlunsplit

import aiohttp
import jwt
from aiohttp.helpers import content_disposition_header
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from open_webui.env import REDIS_KEY_PREFIX
from open_webui.models.users import Users
from open_webui.utils.auth import get_verified_user
from open_webui.utils.dsh_workspace_wire import file_metadata
from open_webui.utils.upload_limits import MAX_UPLOAD_BYTES
from open_webui.routers.onlyoffice_proxy import editor_origin

router = APIRouter(prefix="/chats/{chat_id}/_wangh/workspace/office", tags=["dsh-office"])
SESSION_SECONDS = 24 * 60 * 60


def _dsh():
    from open_webui.routers import dsh_web
    return dsh_web


def _settings() -> dict:
    settings = {name: os.environ.get("ONLYOFFICE_" + name, "")
                for name in ("DOCUMENT_SERVER_URL", "PUBLIC_URL", "CALLBACK_BASE_URL", "JWT_SECRET")}
    if not all(settings.values()):
        raise HTTPException(503, "ONLYOFFICE Docs is not configured")
    for name in ("DOCUMENT_SERVER_URL", "PUBLIC_URL", "CALLBACK_BASE_URL"):
        settings[name] = settings[name].rstrip("/")
    for name in ("DOCUMENT_SERVER_URL", "CALLBACK_BASE_URL"):
        parsed = urlsplit(settings[name])
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname
            or parsed.username or parsed.password or parsed.query or parsed.fragment):
            raise HTTPException(503, "ONLYOFFICE Docs configuration is invalid")
    public = urlsplit(settings["PUBLIC_URL"])
    if (public.query or public.fragment or public.username or public.password
        or (public.scheme and (public.scheme not in {"http", "https"} or not public.hostname))
        or (not public.scheme and (not public.path.startswith("/") or public.netloc))):
        raise HTTPException(503, "ONLYOFFICE Docs public URL is invalid")
    return settings


def _capability(settings: dict, key: str, chat_id: str, purpose: str) -> str:
    secret = hmac.new(settings["JWT_SECRET"].encode(), b"wangh-onlyoffice-file-capability", hashlib.sha256).digest()
    return jwt.encode({"key": key, "chat": chat_id, "aud": purpose, "exp": int(time.time()) + SESSION_SECONDS},
                      secret, algorithm="HS256")


def _check_capability(settings: dict, request: Request, key: str, chat_id: str, purpose: str) -> None:
    secret = hmac.new(settings["JWT_SECRET"].encode(), b"wangh-onlyoffice-file-capability", hashlib.sha256).digest()
    try:
        claims = jwt.decode(request.query_params.get("token", ""), secret, algorithms=["HS256"], audience=purpose,
                            options={"require": ["exp", "aud"]})
    except jwt.PyJWTError as error:
        raise HTTPException(403, "Office file capability is invalid or expired") from error
    if claims.get("key") != key or claims.get("chat") != chat_id:
        raise HTTPException(403, "Office file capability does not match this conversation")


def _redis(request: Request):
    redis = getattr(request.app.state, "redis", None)
    if redis is None:
        raise HTTPException(503, "Office editing session storage is unavailable")
    return redis


def _state_key(key: str) -> str:
    return f"{REDIS_KEY_PREFIX}:onlyoffice:session:{key}"


async def _load(request: Request, key: str, chat_id: str) -> dict:
    if len(key) != 32 or any(c not in "0123456789abcdef" for c in key):
        raise HTTPException(404, "Office editing session not found")
    raw = await _redis(request).get(_state_key(key))
    if raw is None:
        raise HTTPException(404, "Office editing session expired; reopen the file")
    state = json.loads(raw)
    if state["chat_id"] != chat_id:
        raise HTTPException(404, "Office editing session not found")
    return state


async def _store(request: Request, state: dict) -> None:
    await _redis(request).set(_state_key(state["key"]), json.dumps(state), ex=SESSION_SECONDS)


async def _resource(request: Request, user, chat_id: str, path: str, session_id: str | None = None):
    dsh = _dsh()
    context = await dsh._resolve_scoped_surface_context(request, user, chat_id)
    context = await dsh._current_draft_workspace_context(user, context)
    if session_id is not None and not dsh._scoped_session_allowed(context, session_id):
        raise HTTPException(403, "The Office file session is not bound to this conversation")
    scope = await dsh._current_folder_file_scope(user, context)
    resource = await dsh._resolved_folder_resource_path(request, context, user, scope, path)
    if (resource is None or resource.relative == "."
        or any(part in dsh.PRIVATE_WORKSPACE_DIRECTORIES for part in resource.relative.split("/"))):
        raise HTTPException(404, "Workspace Office file not found")
    return context, resource


async def _bound_resource(request: Request, state: dict, user):
    context, resource = await _resource(request, user, state["chat_id"], state["path"], state["session_id"])
    if (resource.path != state["path"] or resource.scope.root != state["root"]
        or context.harness_session_id != state["harness_session_id"]):
        raise HTTPException(409, "The file workspace changed; reopen the Office file")
    return context, resource


async def _metadata(request: Request, user, context, resource) -> dict:
    upstream = await _dsh()._open_scoped_workspace_download(request, user, context, resource.path,
        method="HEAD", workspace_root=resource.scope.root, max_bytes=MAX_UPLOAD_BYTES)
    try:
        if upstream.status != 200:
            raise HTTPException(upstream.status if upstream.status in {403, 404, 413} else 502,
                                "Workspace Office file could not be opened")
        return file_metadata(resource.path, upstream.headers)
    finally:
        upstream.release()


async def _service_user(state: dict):
    user = await asyncio.to_thread(Users.get_user_by_id, state["user_id"])
    if user is None or user.role not in {"user", "admin"}:
        raise HTTPException(403, "Office file owner is unavailable")
    return user


class OfficeConfigForm(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1, max_length=8192)
    mode: str = "edit"
    language: Literal["zh", "en"] = "en"
    sessionId: str | None = Field(default=None, min_length=1, max_length=512)


@router.post("/config")
async def office_config(request: Request, chat_id: str, form: OfficeConfigForm,
                        user=Depends(get_verified_user)) -> dict:
    settings = _settings()
    _redis(request)
    if form.mode not in {"edit", "view"}:
        raise HTTPException(400, "Office mode must be edit or view")
    context, resource = await _resource(request, user, chat_id, form.path, form.sessionId)
    suffix = PurePosixPath(resource.path).suffix.lower().lstrip(".")
    if suffix not in {"doc", "docx", "ppt", "pptx"}:
        raise HTTPException(415, "This Office editor supports DOC, DOCX, PPT and PPTX files")
    metadata = await _metadata(request, user, context, resource)
    editable = (form.mode == "edit" and not resource.history
                and resource.scope.project_id is None
                and await _dsh()._terminal_sandbox_mode(request, user, context) != "read-only")
    key = uuid.uuid4().hex
    state = {"key": key, "chat_id": chat_id, "user_id": str(user.id), "path": resource.path,
             "root": resource.scope.root, "session_id": form.sessionId or context.harness_session_id,
             "harness_session_id": context.harness_session_id, "version": metadata["version"],
             "initial_version": metadata["version"], "editable": editable, "status": "editing",
             "callbacks": [], "public_base": settings["PUBLIC_URL"] if urlsplit(settings["PUBLIC_URL"]).scheme
             else f"{editor_origin(request)}{settings['PUBLIC_URL']}"}
    await _store(request, state)
    prefix = request.url.path.rsplit("/config", 1)[0]
    service_base = settings["CALLBACK_BASE_URL"] + prefix
    config = {
        "documentType": "word" if suffix in {"doc", "docx"} else "slide", "type": "desktop",
        "width": "100%", "height": "100%",
        "document": {
            "fileType": suffix, "key": key, "title": PurePosixPath(resource.path).name,
            "url": f"{service_base}/file/{key}?" + urlencode({"token": _capability(settings, key, chat_id, "onlyoffice-file")}),
            "permissions": {"edit": editable, "download": True, "print": False,
                            "comment": False, "review": False, "chat": False},
        },
        "editorConfig": {"mode": "edit" if editable else "view", "lang": form.language,
            "callbackUrl": f"{service_base}/callback/{key}?" + urlencode({"token": _capability(settings, key, chat_id, "onlyoffice-callback")}),
            "user": {"id": str(user.id), "name": str(getattr(user, "name", "") or "")},
            "coEditing": {"mode": "fast", "change": False},
            "customization": {"autosave": True, "forcesave": True,
                "plugins": False, "macros": False, "comments": False,
                "help": False, "feedback": False,
                "zoom": -2 if suffix in {"doc", "docx"} else -1,
                "layout": {"toolbar": {"collaboration": False}}}},
    }
    config["token"] = jwt.encode({**config, "exp": int(time.time()) + SESSION_SECONDS}, settings["JWT_SECRET"], algorithm="HS256")
    return {"documentServerUrl": settings["PUBLIC_URL"], "config": config,
            "version": metadata["version"], "statusUrl": f"{prefix}/status/{key}"}


@router.api_route("/file/{key}", methods=["GET", "HEAD"])
async def office_file(request: Request, chat_id: str, key: str) -> Response:
    _check_capability(_settings(), request, key, chat_id, "onlyoffice-file")
    state = await _load(request, key, chat_id)
    user = await _service_user(state)
    context, resource = await _bound_resource(request, state, user)
    upstream = await _dsh()._open_scoped_workspace_download(request, user, context, resource.path,
        method=request.method, workspace_root=resource.scope.root, max_bytes=MAX_UPLOAD_BYTES,
        office_editor=resource.path.lower().endswith(".pptx"))
    if upstream.status != 200 or upstream.headers.get("etag") != state["initial_version"]:
        upstream.release()
        raise HTTPException(409, "The Office source file changed; reopen the file")
    if request.method == "HEAD":
        headers = {name: value for name, value in upstream.headers.items()
                   if name.lower() in {"etag", "content-length", "content-type"}}
        upstream.release()
        return Response(headers=headers)
    return _dsh()._WorkspaceDownloadResponse(upstream, PurePosixPath(resource.path).name)


def _callback_payload(request: Request, body: dict, settings: dict) -> dict:
    scheme, _, header_token = request.headers.get("authorization", "").partition(" ")
    token = header_token if scheme.lower() == "bearer" else body.get("token")
    try:
        decoded = jwt.decode(token or "", settings["JWT_SECRET"], algorithms=["HS256"])
    except jwt.PyJWTError as error:
        raise HTTPException(403, "Office callback signature is invalid") from error
    signed = decoded.get("payload", decoded)
    if not isinstance(signed, dict):
        raise HTTPException(403, "Office callback payload is invalid")
    payload = {k: v for k, v in body.items() if k != "token"}
    if any(k not in signed or signed[k] != v for k, v in payload.items()):
        raise HTTPException(403, "Office callback payload does not match its signature")
    return payload


def _save_url(value: object, settings: dict, public_base: str) -> str:
    if not isinstance(value, str):
        raise HTTPException(400, "Office save URL is missing")
    parsed, server, public = urlsplit(value), urlsplit(settings["DOCUMENT_SERVER_URL"]), urlsplit(public_base)
    if (parsed.username or parsed.password or parsed.fragment
        or any(part in {".", ".."} for part in unquote(parsed.path).split("/"))):
        raise HTTPException(400, "Office save URL is outside the document service")
    for base in (server, public):
        prefix = base.path.rstrip("/")
        if (parsed.scheme == base.scheme and parsed.netloc == base.netloc
            and parsed.path.startswith(prefix + "/cache/files/")):
            # Public proxy output URLs are fetched directly from the configured
            # service. Never follow a callback URL onto the public network.
            path = server.path.rstrip("/") + parsed.path[len(prefix):]
            return urlunsplit((server.scheme, server.netloc, path, parsed.query, ""))
    raise HTTPException(400, "Office save URL is outside the document service")


async def _download_save(url: str):
    """Spool the service output before taking the existing workspace save lock."""
    output = tempfile.TemporaryFile()
    size = 0
    try:
        session = await _dsh()._get_proxy_session()
        async with session.get(url, allow_redirects=False, timeout=aiohttp.ClientTimeout(total=60)) as response:
            if response.status != 200:
                raise HTTPException(502, "Office saved document could not be downloaded")
            async for chunk in response.content.iter_chunked(64 * 1024):
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(413, "Office saved document exceeds the file limit")
                output.write(chunk)
        if size == 0:
            raise HTTPException(502, "Office saved document is empty")
        output.seek(0)
        return output, size
    except BaseException:
        output.close()
        raise


def _upload_request(request: Request, state: dict, stream, size: int) -> Request:
    """Use the original multipart upload and its If-Match replacement boundary."""
    boundary = "office-" + uuid.uuid4().hex
    filename = PurePosixPath(state["path"]).name
    if "\r" in filename or "\n" in filename:
        raise HTTPException(400, "Invalid filename")
    # Multipart uses a plain filename parameter. Quoted pairs preserve literal quotes in the path.
    disposition = content_disposition_header("form-data", quote_fields=False, name="file", filename=filename)
    head = (f"--{boundary}\r\nContent-Disposition: {disposition}\r\n"
            f"Content-Type: {mimetypes.guess_type(filename)[0] or 'application/octet-stream'}\r\n\r\n").encode()
    tail = f"\r\n--{boundary}--\r\n".encode()

    async def chunks():
        yield head
        while chunk := stream.read(64 * 1024):
            yield chunk
        yield tail

    iterator = chunks().__aiter__()

    async def receive():
        try:
            return {"type": "http.request", "body": await anext(iterator), "more_body": True}
        except StopAsyncIteration:
            return {"type": "http.request", "body": b"", "more_body": False}

    headers = [(b"content-type", f"multipart/form-data; boundary={boundary}".encode()),
               (b"content-length", str(len(head) + size + len(tail)).encode()),
               (b"if-match", state["version"].encode())]
    endpoint = "/office/upload" if filename.lower().endswith((".doc", ".ppt")) else "/upload"
    return Request({**request.scope, "method": "POST", "path": request.url.path.rsplit("/office/", 1)[0] + endpoint,
                    "raw_path": None, "query_string": urlencode({"directory": str(PurePosixPath(state["path"]).parent)}).encode(),
                    "headers": headers}, receive)


async def _conflict(request: Request, state: dict, message: str):
    state.update(status="conflict", message=message)
    await _store(request, state)


@router.post("/callback/{key}")
async def office_callback(request: Request, chat_id: str, key: str) -> dict:
    settings = _settings()
    _check_capability(settings, request, key, chat_id, "onlyoffice-callback")
    try:
        body = await request.json()
    except ValueError as error:
        raise HTTPException(400, "Office callback must be JSON") from error
    if not isinstance(body, dict):
        raise HTTPException(400, "Office callback must be an object")
    payload = _callback_payload(request, body, settings)
    status = payload.get("status")
    if payload.get("key") != key or type(status) is not int or status not in {1, 2, 3, 4, 6, 7}:
        raise HTTPException(400, "Office callback does not match this editing session")
    state = await _load(request, key, chat_id)
    if status in {1, 4}:
        # Save outcomes remain authoritative when late presence callbacks arrive.
        if status == 4:
            async with _dsh()._terminal_distributed_lock(_redis(request), "onlyoffice:" + key):
                state = await _load(request, key, chat_id)
                if state["status"] in {"editing", "saved"}:
                    state["status"] = "closed"
                    await _store(request, state)
        return {"error": 0}
    if status in {3, 7}:
        async with _dsh()._terminal_distributed_lock(_redis(request), "onlyoffice:" + key):
            state = await _load(request, key, chat_id)
            if state["status"] != "conflict":
                state.update(status="error", message="The document service could not save the file")
                await _store(request, state)
        return {"error": 0}
    if not state["editable"]:
        raise HTTPException(403, "This Office file is read-only")
    if state["status"] == "conflict":
        return {"error": 1}
    suffix = PurePosixPath(state["path"]).suffix.lower().lstrip(".")
    # Docs assembles edited Word 97 and PowerPoint 97 files as OOXML.
    saved_type = payload.get("filetype", suffix)
    if saved_type != suffix and not (suffix in {"doc", "ppt"} and saved_type == suffix + "x"):
        raise HTTPException(400, "Office save must keep the original file type")
    url = _save_url(payload.get("url"), settings, state["public_base"])
    receipt = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    if receipt in state["callbacks"]:
        return {"error": 0}
    try:
        output, size = await _download_save(url)
    except (aiohttp.ClientError, asyncio.TimeoutError, HTTPException):
        async with _dsh()._terminal_distributed_lock(_redis(request), "onlyoffice:" + key):
            state = await _load(request, key, chat_id)
            if state["status"] != "conflict":
                state.update(status="error", message="The saved document could not be received from the document service")
                await _store(request, state)
        return {"error": 1}
    try:
        async with _dsh()._terminal_distributed_lock(_redis(request), "onlyoffice:" + key):
            state = await _load(request, key, chat_id)
            if receipt in state["callbacks"]:
                return {"error": 0}
            if state["status"] == "conflict":
                return {"error": 1}
            user = await _service_user(state)
            context, resource = await _bound_resource(request, state, user)
            if (resource.history or resource.scope.project_id is not None
                or await _dsh()._terminal_sandbox_mode(request, user, context) == "read-only"):
                raise HTTPException(403, "This Office file is now read-only")
            try:
                uploaded = await _dsh()._upload_dsh_workspace_file(_upload_request(request, state, output, size), user, context)
                if not isinstance(uploaded.get("etag"), str) or not uploaded["etag"]:
                    raise HTTPException(502, "Workspace did not confirm the saved file version")
            except HTTPException as error:
                if error.status_code == 412:
                    await _conflict(request, state, "The file changed outside this editor. Your edits did not overwrite it. Reopen the file to continue.")
                else:
                    state.update(status="error", message=str(error.detail))
                    await _store(request, state)
                return {"error": 1}
            state.pop("message", None)
            state.update(version=uploaded["etag"], status="saved" if status == 6 else "closed", savedAt=int(time.time()))
            state["callbacks"].append(receipt)
            await _store(request, state)
            return {"error": 0}
    finally:
        output.close()


@router.get("/status/{key}")
async def office_status(request: Request, chat_id: str, key: str, user=Depends(get_verified_user)) -> dict:
    async with _dsh()._terminal_distributed_lock(_redis(request), "onlyoffice:" + key):
        state = await _load(request, key, chat_id)
        if state["user_id"] != str(user.id):
            raise HTTPException(404, "Office editing session not found")
        context, resource = await _bound_resource(request, state, user)
        metadata = await _metadata(request, user, context, resource)
        if metadata["version"] != state["version"] and state["status"] != "conflict":
            await _conflict(request, state, "The file changed outside this editor. Your edits did not overwrite it. Reopen the file to continue.")
        return {name: state[name] for name in ("status", "version", "message", "savedAt") if name in state} | {
            "currentVersion": metadata["version"]}
