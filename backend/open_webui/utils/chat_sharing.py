"""Build read-only native conversation snapshots with exact, revocable assets."""

import asyncio
import base64
import errno
import hashlib
import io
import json
import logging
import mimetypes
import os
import re
import tempfile
import uuid
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, quote, unquote, urlencode, urlsplit

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse
from markdown_it import MarkdownIt
from markdown_it.helpers import parseLinkDestination

from open_webui.config import UPLOAD_DIR
from open_webui.models.files import FileForm, Files
from open_webui.storage.provider import LocalStorageProvider, Storage
from open_webui.utils.agent_workspace import conversation_execution_root, unique_entry_name
from open_webui.utils.conversation_file_move import owned_private_root
from open_webui.utils.dsh_file_attachments import (
    lookup_owned_native_attachment_refs,
    native_file_reference,
)
from open_webui.utils.upload_limits import MAX_UPLOAD_BYTES

log = logging.getLogger(__name__)
MAX_SHARED_ASSET_BYTES = 512 * 1024 * 1024
MAX_SHARED_PAYLOAD_BYTES = 32 * 1024 * 1024
_IMAGE_TYPES = {"image/png", "image/jpeg", "image/webp", "image/gif"}
_INLINE_TYPES = _IMAGE_TYPES | {"application/pdf"}
_NATIVE_ID = re.compile(r"sha256:[0-9a-f]{64}\Z")
_OPENWEBUI_IMAGE = re.compile(r"openwebui:([^:]+):([A-Za-z0-9_-]+)\Z")
_INLINE_IMAGE = re.compile(r"data:(image/(?:png|jpeg|webp|gif));base64,([A-Za-z0-9+/]+={0,2})")
_FILE_PATH = re.compile(r"/api/v1/files/([A-Za-z0-9_-]+)/content(?:/[^/]+)?/?\Z")
_FILE_ID = re.compile(r"[A-Za-z0-9_-]+\Z")
_HISTORY_FILE = re.compile(
    r'(?m)^@"(/api/v1/files/[A-Za-z0-9_-]+/content/[^"/\r\n]+)"\n'
)
_WORKSPACE_DOWNLOAD = re.compile(r"/api/v1/(?:wanglab/)?dsh/chats/([^/]+)/_wangh/workspace/download\Z")
_MARKDOWN_DESTINATION = re.compile(
    r"(?:\]\([ \t\r\n]*|^[ \t]{0,3}\[[^\n]+?\]:[ \t]*)", re.MULTILINE
)
_MARKDOWN = MarkdownIt()
_URL = re.compile(
    r"""(?<![\w/:])(?:https?://[^\s<>"'()\[\]`]+|/api/v1/[^\s<>"'()\[\]`]+)"""
)
_WORKSPACE_CONTEXT = re.compile(
    r"(?:\n)?<wangh-workspace-file>[^\n]*</wangh-workspace-file>(?:\n)?"
)
# Another conversation's transcript attached by an `@` reference stays private to its owner.
_REFERENCED_CONVERSATION = re.compile(
    r"(?:\n)?<wangh-referenced-conversation>.*?</wangh-referenced-conversation>(?:\n)?", re.DOTALL
)


def legacy_workspace_projection(shared, source, session):
    """Require transcript references for legacy assets without a proven private origin."""
    snapshot = (shared.meta or {}).get("shared_snapshot") or {}
    if snapshot.get("version") != 1:
        return None
    if session is not None and source.updated_at < shared.updated_at and source.folder_id is None:
        state = session.context_state
        user_id, chat_id = source.user_id, source.id
        root = conversation_execution_root(source.project_id, user_id, chat_id, state)
        if root == owned_private_root(user_id, chat_id, state):
            return None
    prefix = f"/api/v1/chats/share/{quote(shared.id, safe='')}/assets/"
    return re.compile(re.escape(prefix) + r"([a-f0-9]{32})(?![a-zA-Z0-9_-])")


def legacy_workspace_assets(shared, projection):
    assets = shared.meta["shared_snapshot"]["assets"]
    history = shared.chat.get("history", {})
    referenced = set(projection.findall(json.dumps(history, ensure_ascii=False)))
    return {
        key for key, asset in assets.items()
        if asset.get("owned_copy") is True and asset.get("relative_path") and key not in referenced
    }


def visible_shared_payload(shared, hidden):
    if not hidden:
        return shared.chat
    return {
        **shared.chat,
        "files": [
            file for file in shared.chat.get("files", [])
            if urlsplit(file["url"]).path.rsplit("/", 1)[-1] not in hidden
        ],
    }


def legacy_shared_messages(payload):
    """Keep attachment cards when projecting the saved active branch."""
    from open_webui.routers.dsh_history import _active_messages, _content_parts, _part_image_url

    result = []
    for message in _active_messages(payload):
        if message.get("role") not in {"user", "assistant"}:
            continue
        text = []
        explanation = message.get("reasoning") or message.get("reasoning_content")
        reasoning = [explanation] if isinstance(explanation, str) and explanation else []
        files = list(message.get("files") or [])
        for part in _content_parts(message):
            kind = part.get("type")
            if kind in {"text", "input_text", "output_text"} and isinstance(part.get("text"), str):
                text.append(part["text"])
            elif kind in {"reasoning", "thinking"}:
                reasoning.append(str(part.get("text") or part.get("thinking") or ""))
            elif kind in {"image", "image_url", "input_image", "output_image"}:
                if url := _part_image_url(part):
                    files.append({"type": "image", "url": url})
        result.append({
            **message, "content": "\n\n".join(text),
            "reasoning": "\n\n".join(reasoning), "files": files,
        })
    return result


def _markdown_workspace_paths(text):
    """Locate rendered destinations while preserving the rest of the saved Markdown."""
    candidates, parts, offset = {}, [], 0
    marker = f"/__share_asset_{uuid.uuid4().hex}/"
    for match in _MARKDOWN_DESTINATION.finditer(text):
        start = match.end()
        if start < offset or start >= len(text):
            continue
        link = parseLinkDestination(text, start, len(text))
        if not link.ok:
            continue
        raw, end = link.str, link.pos
        if text[start] == "<":
            start += 1
            end -= 1
        destination, _, _ = raw.partition("#")
        if (
            not destination or destination.startswith(("//", "/api/", "/library/"))
            or "?" in destination or re.search(r"%(?![0-9a-fA-F]{2})", destination)
        ):
            continue
        if "#" not in raw:
            destination = re.sub(r":\d+(?::\d+|-\d+)?\Z", "", destination)
        try:
            path = unquote(destination, errors="strict")
        except UnicodeError:
            continue
        if (
            not path or path.startswith(("//", "/api/", "/library/"))
            or re.search(r"[\x00-\x1f\x7f\\]", path)
            or re.match(r"[a-zA-Z][a-zA-Z0-9+.-]*:", path)
        ):
            continue
        placeholder = marker + str(start)
        candidates[placeholder] = (start, end, path)
        parts.extend((text[offset:start], placeholder))
        offset = end
    if not candidates:
        return []
    parts.append(text[offset:])
    rendered = set()
    for block in _MARKDOWN.parse("".join(parts)):
        for token in block.children or []:
            if token.type in {"link_open", "image"}:
                rendered.add(token.attrGet("href" if token.type == "link_open" else "src"))
    return [candidate for placeholder, candidate in candidates.items() if placeholder in rendered]


def _file_details(record):
    metadata = record.meta if isinstance(record.meta, dict) else {}
    name = metadata.get("name") or record.filename
    media_type = metadata.get("content_type")
    if not isinstance(media_type, str) or not media_type:
        media_type = mimetypes.guess_type(name)[0] or "application/octet-stream"
    if not record.path:
        raise HTTPException(404, "A shared attachment is unavailable")
    try:
        path = Storage.get_file(record.path)
        if not os.path.isfile(path):
            raise OSError("Attachment is not a file")
        size = os.stat(path).st_size
    except (OSError, ValueError) as error:
        raise HTTPException(404, "A shared attachment is unavailable") from error
    return {
        "kind": "stored_file",
        "file_id": record.id,
        "name": name,
        "media_type": media_type,
        "size": size,
    }


async def _read_native_image(chat, session, attachment_id):
    from open_webui.routers.chats import _conversation_attachment_data

    if not _NATIVE_ID.fullmatch(attachment_id):
        raise HTTPException(400, "Invalid shared image reference")
    result = await _conversation_attachment_data(chat, session, attachment_id)
    image = result.get("attachment") if isinstance(result, dict) else None
    if not isinstance(image, dict) or image.get("attachmentId") != attachment_id:
        raise HTTPException(404, "A shared image is unavailable")
    media_type = image.get("mediaType")
    if media_type not in _IMAGE_TYPES:
        raise HTTPException(415, "Unsupported shared image type")
    encoded = result.get("data")
    if (
        not isinstance(encoded, str)
        or len(encoded) > ((MAX_SHARED_ASSET_BYTES + 2) // 3) * 4
    ):
        raise HTTPException(413, "Shared attachments exceed the 512 MB limit")
    try:
        data = base64.b64decode(encoded, validate=True)
    except (ValueError, TypeError) as error:
        raise HTTPException(502, "A shared image could not be read") from error
    if "sha256:" + hashlib.sha256(data).hexdigest() != attachment_id:
        raise HTTPException(502, "A shared image changed while it was being read")
    return {
        "kind": "native_image",
        "attachment_id": attachment_id,
        "name": image.get("name") or "",
        "media_type": media_type,
        "size": len(data),
    }, data


def _upload_attachment_copy(spool, file_id, tags, size):
    local_path = Path(UPLOAD_DIR) / file_id
    stored_path = None
    try:
        if isinstance(Storage, LocalStorageProvider):
            descriptor = os.open(
                local_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600
            )
            stored_path = str(local_path)
            with os.fdopen(descriptor, "wb") as destination:
                remaining = size
                while remaining and (chunk := spool.read(min(remaining, 64 * 1024))):
                    destination.write(chunk)
                    remaining -= len(chunk)
                if remaining or spool.read(1):
                    raise HTTPException(409, "A shared attachment changed while it was being copied")
        else:
            if local_path.exists():
                raise HTTPException(500, "Shared attachment storage is unavailable")
            data = spool.read(size + 1)
            if len(data) != size:
                raise HTTPException(409, "A shared attachment changed while it was being copied")
            _, stored_path = Storage.upload_file(io.BytesIO(data), file_id, tags)
        return stored_path
    except BaseException as error:
        if stored_path is not None:
            Storage.delete_file(stored_path)
        # Storage adapters may create the local upload before a remote write fails.
        elif not isinstance(Storage, LocalStorageProvider) and local_path.is_file():
            LocalStorageProvider.delete_file(str(local_path))
        if isinstance(error, OSError) and error.errno in {errno.ENOSPC, errno.EDQUOT}:
            raise HTTPException(507, "Insufficient storage space") from error
        raise


def _store_workspace_copy(spool, chat_id, share_id, name, media_type, size):
    file_id = str(uuid.uuid4())
    spool.seek(0)
    stored_path = _upload_attachment_copy(spool, file_id, {
        "user_id": f"shared-{chat_id}", "shared_snapshot": "true",
    }, size)
    try:
        record = Files.insert_new_file(
            f"shared-{chat_id}",
            FileForm(
                id=file_id,
                filename=name,
                path=stored_path,
                data={
                    "chat_id": share_id,
                    "owning_share_id": share_id,
                    "shared_snapshot": True,
                    "source_chat_id": chat_id,
                },
                meta={"name": name, "content_type": media_type, "size": size},
            ),
        )
        if record is None:
            raise HTTPException(500, "A shared attachment could not be saved")
        return {
            "kind": "stored_file",
            "file_id": record.id,
            "name": name,
            "media_type": media_type,
            "size": size,
            "owned_copy": True,
        }
    except BaseException:
        Storage.delete_file(stored_path)
        raise


async def _workspace_copy(request, user, chat, share_id, path, available):
    from open_webui.routers.dsh_web import _scoped_base_path, download_dsh_chat_workspace_file

    scope = {
        **request.scope,
        "method": "GET",
        "query_string": urlencode({"path": path}).encode(),
        "path": f"{_scoped_base_path(chat.id)}/_wangh/workspace/download",
        "headers": [
            (key, value)
            for key, value in request.scope.get("headers", [])
            if key.lower()
            not in {b"range", b"if-range", b"content-length", b"content-type"}
        ],
    }
    original = await download_dsh_chat_workspace_file(Request(scope), chat.id, user)
    upstream = getattr(original, "upstream", None)
    name = os.path.basename(path)
    media_type = original.headers.get("content-type", "").split(";", 1)[0]
    if not media_type or media_type == "application/octet-stream":
        media_type = mimetypes.guess_type(name)[0] or "application/octet-stream"
    try:
        if original.status_code != 200:
            if original.status_code in {400, 403, 404, 422}:
                raise HTTPException(original.status_code, "A shared attachment is unavailable")
            raise HTTPException(502, "A shared attachment could not be read")
        declared = original.headers.get("content-length")
        if declared is not None:
            try:
                declared = int(declared)
            except ValueError as error:
                raise HTTPException(502, "Invalid shared attachment size") from error
            if declared < 0:
                raise HTTPException(502, "Invalid shared attachment size")
            if declared > MAX_UPLOAD_BYTES or declared > available:
                raise HTTPException(413, "Shared attachment exceeds its size limit")
        with tempfile.SpooledTemporaryFile(max_size=1024 * 1024) as spool:
            size = 0
            async for chunk in original.body_iterator:
                if isinstance(chunk, str):
                    chunk = chunk.encode()
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES or size > available:
                    raise HTTPException(413, "Shared attachment exceeds its size limit")
                await asyncio.to_thread(spool.write, chunk)
            if declared is not None and size != declared:
                raise HTTPException(
                    502, "A shared attachment changed while it was being read"
                )
            storing = asyncio.create_task(
                asyncio.to_thread(
                    _store_workspace_copy,
                    spool,
                    chat.id,
                    share_id,
                    name,
                    media_type,
                    size,
                )
            )
            try:
                return await asyncio.shield(storing)
            except asyncio.CancelledError:
                saved = await storing
                await cleanup_shared_snapshot_assets(
                    {
                        "shared_snapshot": {
                            "source_chat_id": chat.id,
                            "share_id": share_id,
                            "assets": {"cancelled": saved},
                        }
                    }
                )
                raise
    finally:
        if upstream is not None:
            upstream.release()


def _cleanup_copied_asset(snapshot, asset):
    if asset.get("owned_copy") is not True or asset.get("kind") != "stored_file":
        return
    record = Files.get_file_by_id(asset.get("file_id"))
    if record is None:
        return
    data = record.data if isinstance(record.data, dict) else {}
    source_id, share_id = snapshot.get("source_chat_id"), snapshot.get("share_id")
    if (
        not source_id
        or not share_id
        or record.user_id != f"shared-{source_id}"
        or data.get("shared_snapshot") is not True
        or data.get("source_chat_id") != source_id
        or data.get("owning_share_id") != share_id
    ):
        return
    from open_webui.models.chats import Chats

    current = Chats.get_shared_chat_metadata_by_share_id(share_id)
    if current is not None:
        active = (current.meta or {}).get("shared_snapshot", {})
        active_assets = active.get("assets", {}) if isinstance(active, dict) else {}
        active_assets = active_assets if isinstance(active_assets, dict) else {}
        if any(
            item.get("file_id") == record.id
            for item in active_assets.values()
            if isinstance(item, dict)
        ):
            return
    if not Files.delete_file_by_id(record.id):
        raise RuntimeError("Could not schedule shared snapshot file cleanup")


async def cleanup_shared_snapshot_assets(metadata):
    """Remove only replaced/failed snapshot copies, never owner upload originals."""
    snapshot = metadata.get("shared_snapshot", {}) if isinstance(metadata, dict) else {}
    assets = snapshot.get("assets", {}) if isinstance(snapshot, dict) else {}
    for asset in assets.values() if isinstance(assets, dict) else []:
        if not isinstance(asset, dict):
            continue
        try:
            await asyncio.to_thread(_cleanup_copied_asset, snapshot, asset)
        except Exception:
            log.exception("Could not remove a discarded shared snapshot attachment")


def shared_stored_file(shared, source, asset):
    record = Files.get_file_by_id(asset.get("file_id"))
    if record is None or not record.path:
        raise HTTPException(404, "A shared attachment is unavailable")
    if record.user_id == source.user_id:
        return record
    if record.user_id == shared.user_id and (record.data or {}).get("owning_share_id") == shared.id:
        return record
    raise HTTPException(404, "A shared attachment is unavailable")


def shared_file_response(path, name, media_type, *, attachment=False):
    inline = not attachment and media_type in _INLINE_TYPES
    return FileResponse(path, media_type=media_type if media_type in _INLINE_TYPES else "application/octet-stream", headers={
        "Content-Disposition": f"{'inline' if inline else 'attachment'}; filename*=UTF-8''{quote(name, safe='')}",
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "sandbox",
    })


async def clone_shared_snapshot(request, user, shared, source, session, folder_id):
    from open_webui.models.chats import ChatImportForm, Chats

    metadata = (shared.meta or {}).get("shared_snapshot")
    payload = shared.chat
    if not metadata:
        messages = await asyncio.to_thread(legacy_shared_messages, payload)
        payload, projected = await prepare_shared_snapshot(
            request, SimpleNamespace(id=source.user_id), source, None, messages,
            shared.id, capture_workspace=False,
        )
        metadata = projected["shared_snapshot"]

    owner_id = str(user.id)
    staged, replacements, file_ids, inline_images = [], {}, {}, {}
    assets = metadata["assets"]
    if projection := legacy_workspace_projection(shared, source, session):
        hidden = legacy_workspace_assets(shared, projection)
        assets = {key: asset for key, asset in assets.items() if key not in hidden}
        payload = visible_shared_payload(shared, hidden)
    url_prefix = f"/api/v1/chats/share/{quote(shared.id, safe='')}/assets/"
    shared_url = re.compile(r"(?<![\w/:])" + re.escape(url_prefix) + r"([A-Za-z0-9_-]+)")
    remaining = MAX_SHARED_ASSET_BYTES
    saved = None

    def stage(stream, size, name, media_type, content=None):
        nonlocal remaining
        if type(size) is not int or size < 0 or size > remaining:
            raise HTTPException(413, "Shared attachments exceed the 512 MB limit")
        file_id = str(uuid.uuid4())
        path = _upload_attachment_copy(stream, file_id, {
            "OpenWebUI-User-Id": owner_id, "OpenWebUI-File-Id": file_id,
        }, size)
        staged.append(FileForm(
            id=file_id, filename=name, path=path,
            data={"content": content} if isinstance(content, str) else {},
            meta={"name": name, "content_type": media_type, "size": size},
        ))
        remaining -= size
        url = f"/api/v1/files/{file_id}/content"
        file_ids[url] = file_id
        return url

    def stage_stored(asset):
        record = shared_stored_file(shared, source, asset)
        try:
            path = Storage.get_file(record.path)
            with open(path, "rb") as stream:
                url = stage(stream, asset["size"], asset["name"], asset["media_type"],
                            (record.data or {}).get("content"))
                if asset.get("relative_path"):
                    staged[-1].meta["data"] = {"relative_path": asset["relative_path"]}
                return url
        except (FileNotFoundError, IsADirectoryError) as error:
            raise HTTPException(404, "A shared attachment is unavailable") from error

    def rewrite(value):
        if isinstance(value, dict):
            result = {key: rewrite(child) for key, child in value.items()}
            if isinstance(result.get("url"), str) and result.get("type") in {"image", "workspace_file"}:
                path = urlsplit(result["url"]).path
                if path in file_ids:
                    result["id"] = file_ids[path]
            return result
        if isinstance(value, list):
            return [rewrite(child) for child in value]
        if not isinstance(value, str):
            return value

        def replace_shared(match):
            if match[1] not in replacements:
                raise HTTPException(404, "A shared attachment is unavailable")
            return replacements[match[1]]

        def replace_inline(match):
            url = match[0]
            if url not in inline_images:
                try:
                    data = base64.b64decode(match[2], validate=True)
                except ValueError as error:
                    raise HTTPException(422, "Invalid shared image") from error
                extension = match[1].partition("/")[2]
                inline_images[url] = stage(io.BytesIO(data), len(data), f"image.{extension}", match[1])
            return inline_images[url]

        return _INLINE_IMAGE.sub(replace_inline, shared_url.sub(replace_shared, value))

    def persist():
        updated = rewrite(payload)
        occupied = set()
        # Workspace files retain their paths. Other originals with the same
        # filename get the usual numbered suffix when materialized.
        for attachment in sorted(staged, key=lambda file: not (file.meta.get("data") or {}).get("relative_path")):
            data = attachment.meta.get("data") or {}
            relative = data.get("relative_path") or attachment.filename
            destination = unique_entry_name(relative, occupied)
            occupied.add(destination)
            if destination != relative:
                attachment.meta["data"] = {**data, "relative_path": destination}
        updated.pop("shared_snapshot", None)
        updated.update(
            title=f"Clone of {shared.title}", originalChatId=shared.id,
            branchPointMessageId=updated["history"]["currentId"],
        )
        result = Chats.save_shared_chat_clone(
            shared, source.id, owner_id,
            ChatImportForm(chat=updated, pinned=shared.pinned, folder_id=folder_id), staged,
        )
        if result is None:
            raise HTTPException(409, "Share changed; please try again")
        return result

    async def finish_thread(function, *args):
        task = asyncio.create_task(asyncio.to_thread(function, *args))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            # Wait for storage writes before the enclosing cleanup uses their paths.
            await task
            raise

    def save():
        nonlocal saved
        saved = persist()

    try:
        for key, asset in assets.items():
            if asset.get("kind") == "stored_file":
                replacements[key] = await finish_thread(stage_stored, asset)
            elif asset.get("kind") == "native_image":
                details, data = await _read_native_image(source, session, asset["attachment_id"])
                if details["size"] != asset["size"] or details["media_type"] != asset["media_type"]:
                    raise HTTPException(409, "A shared image changed while it was being copied")
                name = asset["name"] or f"image.{details['media_type'].partition('/')[2]}"
                replacements[key] = await finish_thread(
                    stage, io.BytesIO(data), details["size"], name, details["media_type"],
                )
            else:
                raise HTTPException(404, "A shared attachment is unavailable")
        await finish_thread(save)
        return saved
    finally:
        if saved is None:
            for attachment in staged:
                try:
                    await asyncio.to_thread(Storage.delete_file, attachment.path)
                except Exception:
                    log.exception("Could not remove a discarded private attachment copy")


async def prepare_shared_snapshot(
    request, user, chat, session, messages, share_id, *, capture_workspace=True,
):
    """Return a detached legacy-compatible snapshot and its private asset manifest."""
    assets, identities, embedded_images = {}, {}, set()
    unavailable_workspace_paths = set()
    metadata = {
        "shared_snapshot": {
            "version": 2,
            "source_chat_id": chat.id,
            "share_id": share_id,
            "assets": assets,
        }
    }
    total_bytes = 0
    origin = urlsplit(str(request.base_url))
    native = bool(getattr(session, "harness_session_id", None))
    workspace_scope = None
    workspace_context = None
    folder_scope = None
    workspace_files = {}

    def register(identity, asset):
        nonlocal total_bytes
        if identity in identities:
            return identities[identity]
        size = asset.get("size", 0)
        if (
            isinstance(size, bool)
            or not isinstance(size, int)
            or size < 0
            or size > MAX_SHARED_ASSET_BYTES - total_bytes
        ):
            raise HTTPException(413, "Shared attachments exceed the 512 MB limit")
        total_bytes += size
        key = uuid.uuid4().hex
        assets[key] = asset
        url = f"/api/v1/chats/share/{quote(share_id, safe='')}/assets/{key}"
        identities[identity] = (url, asset)
        return url, asset

    async def stored_file(record, *, expected_size=None):
        if record is None or record.user_id != str(user.id):
            raise HTTPException(404, "A shared attachment is unavailable")
        data = (record.meta or {}).get("data")
        if isinstance(data, dict) and data.get("wangh_draft_attachment") and not data.get("chat_id"):
            raise HTTPException(404, "A shared attachment is unavailable")
        identity = ("stored_file", record.id)
        if identity not in identities:
            details = await asyncio.to_thread(_file_details, record)
            if expected_size is not None and details["size"] != expected_size:
                raise HTTPException(404, "A shared attachment is unavailable")
            if isinstance(data, dict) and data.get("shared_chat_copy") and data.get("chat_id") == chat.id:
                if relative := data.get("relative_path"):
                    details["relative_path"] = relative
            return register(identity, details)
        return identities[identity]

    async def native_image(attachment_id):
        if historical := _OPENWEBUI_IMAGE.fullmatch(attachment_id):
            if historical[1] != str(user.id):
                raise HTTPException(404, "A shared image is unavailable")
            return await stored_file(await asyncio.to_thread(Files.get_file_by_id, historical[2]))
        identity = ("native_image", attachment_id)
        if identity not in identities:
            details, _ = await _read_native_image(chat, session, attachment_id)
            return register(identity, details)
        return identities[identity]

    async def workspace_file(path):
        from open_webui.routers.agent_files import PRIVATE_WORKSPACE_DIRECTORIES
        from open_webui.routers.dsh_web import _folder_resource_path

        resource = _folder_resource_path(workspace_context, user, folder_scope, path) if workspace_context else None
        if resource is None and folder_scope is not None and not os.path.isabs(path):
            path = folder_scope.terminal_path(path)
            resource = _folder_resource_path(workspace_context, user, folder_scope, path)
        if resource is None or resource.relative == "." or any(
            part in PRIVATE_WORKSPACE_DIRECTORIES for part in resource.relative.split("/")
        ):
            raise HTTPException(404, "A shared attachment is unavailable")
        identity = ("workspace_file", resource.path)
        if identity in identities:
            return identities[identity]
        copied = await _workspace_copy(
            request, user, chat, share_id, path, MAX_SHARED_ASSET_BYTES - total_bytes,
        )
        copied["relative_path"] = resource.relative
        url, asset = register(identity, copied)
        workspace_files[url] = {
            "type": "workspace_file", "url": url, "name": asset["name"],
            "relative_path": resource.relative,
            "size": asset["size"], "meta": {"content_type": asset["media_type"]},
        }
        return url, asset

    async def optional_workspace_file(path):
        if path not in unavailable_workspace_paths:
            try:
                return await workspace_file(path)
            except HTTPException as error:
                if error.status_code not in {400, 403, 404, 422}:
                    raise
                unavailable_workspace_paths.add(path)
        return None

    async def rewrite_url(url):
        try:
            parsed = urlsplit(url)
        except ValueError as error:
            raise HTTPException(400, "Invalid shared attachment URL") from error
        if parsed.scheme or parsed.netloc:
            if parsed.scheme not in {"http", "https"} or (
                parsed.scheme,
                parsed.netloc,
            ) != (origin.scheme, origin.netloc):
                return url, None
        file_match = _FILE_PATH.fullmatch(parsed.path)
        if file_match:
            query = parse_qs(parsed.query, keep_blank_values=True)
            if (
                query not in ({}, {"attachment": ["true"]}, {"attachment": ["false"]}, {"download": ["true"]})
                or (parsed.fragment and not re.fullmatch(r"page=[1-9]\d*", parsed.fragment))
            ):
                raise HTTPException(400, "Invalid shared attachment URL")
            record = await asyncio.to_thread(Files.get_file_by_id, file_match[1])
            rewritten, asset = await stored_file(record)
            if ["true"] in query.values() or "/content/" in parsed.path.rstrip("/"):
                rewritten += "?attachment=true"
            if parsed.fragment:
                rewritten += "#" + parsed.fragment
            return rewritten, asset
        image_prefix = f"/api/v1/chats/{quote(chat.id, safe='')}/preview/attachments/"
        if parsed.path.startswith(image_prefix):
            if parsed.query or parsed.fragment:
                raise HTTPException(400, "Invalid shared image URL")
            return await native_image(unquote(parsed.path[len(image_prefix) :]))
        workspace_match = _WORKSPACE_DOWNLOAD.fullmatch(parsed.path)
        if workspace_match:
            if not capture_workspace:
                raise HTTPException(404, "A shared attachment is unavailable")
            query = parse_qs(parsed.query, keep_blank_values=True)
            paths = query.get("path", [])
            if (
                unquote(workspace_match[1]) != chat.id
                or parsed.fragment
                or len(paths) != 1
                or not paths[0]
                or set(query) - {"path", "preview"}
                or (
                    "preview" in query and query["preview"] not in (["pdf"], ["office"])
                )
            ):
                raise HTTPException(400, "Invalid shared attachment URL")
            return await workspace_file(paths[0])
        if (
            (parsed.path.startswith("/api/v1/files/") and "/content" in parsed.path)
            or "/preview/attachments/" in parsed.path
            or (
                parsed.path.startswith(("/api/v1/dsh/chats/", "/api/v1/wanglab/dsh/chats/"))
                and "/workspace/download" in parsed.path
            )
        ):
            raise HTTPException(400, "Invalid shared attachment URL")
        return url, None

    async def rewrite_text(value):
        if not isinstance(value, str):
            return ""
        value = _REFERENCED_CONVERSATION.sub("", _WORKSPACE_CONTEXT.sub("", value))
        if native and ("](" in value or "]:" in value):
            parts, offset = [], 0
            for start, end, path in await asyncio.to_thread(_markdown_workspace_paths, value):
                if resolved := await optional_workspace_file(path):
                    parts.extend((value[offset:start], resolved[0]))
                    offset = end
            parts.append(value[offset:])
            value = "".join(parts)
        parts, offset = [], 0
        for match in _URL.finditer(value):
            rewritten, _ = await rewrite_url(match[0])
            parts.extend((value[offset : match.start()], rewritten))
            offset = match.end()
        parts.append(value[offset:])
        return "".join(parts)

    async def projected_file(file):
        nonlocal total_bytes
        if not isinstance(file, dict) or file.get("type") in {"collection", "web", "chat"}:
            return None
        if file.get("status") in {"uploading", "error"}:
            return None
        native_ref = native_file_reference(file.get("native_file_ref"))
        asset = None
        if native_ref is not None:
            found = await asyncio.to_thread(
                lookup_owned_native_attachment_refs, str(user.id), [native_ref]
            )
            if not found:
                raise HTTPException(404, "A shared attachment is unavailable")
            url, asset = await stored_file(
                found[0][0], expected_size=native_ref["bytes"]
            )
        elif file.get("type") == "workspace_file" and isinstance(file.get("path"), str):
            if not capture_workspace or not (resolved := await optional_workspace_file(file["path"])):
                return None
            url, asset = resolved
        else:
            url = file.get("url")
            embedded_file = file.get("file") if isinstance(file.get("file"), dict) else {}
            file_id = file.get("id") or embedded_file.get("id")
            if isinstance(url, str) and _FILE_ID.fullmatch(url):
                file_id = url
            if (not url or url == file_id) and isinstance(file_id, str) and _FILE_ID.fullmatch(file_id):
                url = f"/api/v1/files/{file_id}/content"
            if not isinstance(url, str) or not url:
                return None
            parsed = urlsplit(url)
            if parsed.scheme == "data":
                header, _, encoded = url.partition(",")
                media_type = header.removeprefix("data:").removesuffix(";base64")
                if not header.endswith(";base64") or media_type not in _IMAGE_TYPES:
                    raise HTTPException(400, "Invalid shared attachment URL")
                try:
                    size = len(base64.b64decode(encoded, validate=True))
                except (ValueError, TypeError) as error:
                    raise HTTPException(400, "Invalid shared attachment URL") from error
                if url not in embedded_images:
                    if size > MAX_SHARED_ASSET_BYTES - total_bytes:
                        raise HTTPException(
                            413, "Shared attachments exceed the 512 MB limit"
                        )
                    total_bytes += size
                    embedded_images.add(url)
            elif parsed.scheme not in {"", "http", "https"} or url.startswith("//"):
                raise HTTPException(400, "Invalid shared attachment URL")
            url, asset = await rewrite_url(url)
        image = file.get("type") == "image" or (
            asset is not None and asset["media_type"] in _IMAGE_TYPES
        )
        result = {
            "type": "image" if image else "workspace_file",
            "url": url,
            "name": file.get("name") or (asset or {}).get("name") or "",
            "size": (asset or {}).get("size", file.get("size", 0)),
        }
        details = file.get("meta") if isinstance(file.get("meta"), dict) else {}
        media_type = (asset or {}).get("media_type") or details.get("content_type") or file.get("content_type")
        if isinstance(media_type, str):
            result["meta"] = {"content_type": media_type}
        if asset and asset.get("relative_path"):
            result["relative_path"] = asset["relative_path"]
        return result

    async def projected_files(files):
        projected = {}
        for file in files or []:
            if item := await projected_file(file):
                key = item["url"].removesuffix("?attachment=true")
                projected.setdefault(key, item)
        return list(projected.values())

    try:
        if capture_workspace and native:
            from open_webui.routers.agent_files import _workspace_archive_entries, _workspace_scope
            from open_webui.routers.dsh_web import DshChatContext, _current_folder_file_scope

            workspace_context = DshChatContext(chat.id, chat, session)
            folder_scope = await _current_folder_file_scope(user, workspace_context)
            workspace_scope = await asyncio.to_thread(_workspace_scope, user, None, chat_id=chat.id)
            private_root = await asyncio.to_thread(owned_private_root, str(user.id), chat.id, session.context_state)
            if workspace_scope.folder_id is None and workspace_scope.project_id is None and workspace_scope.root == private_root:
                for path, entry in await _workspace_archive_entries(request, user, workspace_scope, "."):
                    if entry.get("type") == "directory":
                        continue
                    await workspace_file(path)
        elif capture_workspace and (chat.meta or {}).get("shared_chat_copy"):
            from open_webui.models.chats import Chats

            copied = await asyncio.to_thread(Chats.get_chat_by_id_and_user_id, chat.id, str(user.id))
            if copied is not None:
                for item in await projected_files(copied.chat.get("files")):
                    workspace_files[item["url"]] = item
        cleaned, used_ids, models = [], set(), []
        for original in messages:
            if not isinstance(original, dict) or original.get("role") not in {
                "user",
                "assistant",
            }:
                continue
            message_id = original.get("id")
            if (
                not isinstance(message_id, str)
                or not message_id
                or message_id in used_ids
            ):
                message_id = uuid.uuid4().hex
            used_ids.add(message_id)
            message_content = original.get("content")
            original_files = original.get("files") or []
            if original["role"] == "user" and isinstance(message_content, str):
                history_files = [
                    {"type": "workspace_file", "url": match[1]}
                    for match in _HISTORY_FILE.finditer(message_content)
                ]
                if history_files:
                    message_content = _HISTORY_FILE.sub("", message_content)
                    original_files = [*original_files, *history_files]
            message = {
                "id": message_id,
                "role": original["role"],
                "done": True,
                "content": await rewrite_text(message_content),
                "parentId": cleaned[-1]["id"] if cleaned else None,
                "childrenIds": [],
            }
            if cleaned:
                cleaned[-1]["childrenIds"] = [message_id]
            for key in ("timestamp", "model"):
                if key in original and isinstance(original[key], (str, int, float)):
                    message[key] = original[key]
            if (
                isinstance(message.get("model"), str)
                and message["model"]
                and message["model"] not in models
            ):
                models.append(message["model"])
            if original.get("reasoning"):
                message["reasoning"] = await rewrite_text(original["reasoning"])
            if files := await projected_files(original_files):
                message["files"] = files
            if original.get("error"):
                error = original["error"]
                message["error"] = {
                    "content": await rewrite_text(
                        error.get("content", "")
                        if isinstance(error, dict)
                        else str(error)
                    )
                }
            if original.get("tools"):
                tools = []
                for tool in original["tools"]:
                    if not isinstance(tool, dict):
                        continue
                    clean_tool = {
                        key: tool[key]
                        for key in ("id", "name", "arguments", "status")
                        if key in tool and isinstance(tool[key], str)
                    }
                    clean_tool.setdefault("id", uuid.uuid4().hex)
                    clean_tool["content"] = await rewrite_text(tool.get("content"))
                    if tool.get("reasoning"):
                        clean_tool["reasoning"] = await rewrite_text(tool["reasoning"])
                    if files := await projected_files(tool.get("files")):
                        clean_tool["files"] = files
                    tools.append(clean_tool)
                message["tools"] = tools
            cleaned.append(message)
        payload = {
            "title": chat.title,
            "models": models,
            "shared_snapshot": True,
            "history": {
                "currentId": cleaned[-1]["id"] if cleaned else None,
                "messages": {item["id"]: item for item in cleaned},
            },
        }
        if workspace_files:
            payload["files"] = list(workspace_files.values())
        if (
            len(
                json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode(
                    "utf-8", errors="surrogatepass"
                )
            )
            > MAX_SHARED_PAYLOAD_BYTES
        ):
            raise HTTPException(413, "Conversation is too large to share")
        return payload, metadata
    except BaseException:
        await asyncio.shield(cleanup_shared_snapshot_assets(metadata))
        raise
