"""Build read-only native conversation snapshots with exact, revocable assets."""

import asyncio
import base64
import hashlib
import json
import logging
import mimetypes
import os
import re
import shutil
import tempfile
import uuid
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlencode, urlsplit

from fastapi import HTTPException, Request

from open_webui.config import UPLOAD_DIR
from open_webui.models.files import FileForm, Files
from open_webui.storage.provider import LocalStorageProvider, Storage
from open_webui.utils.dsh_file_attachments import (
    lookup_owned_native_attachment_refs,
    native_file_reference,
)
from open_webui.utils.upload_limits import MAX_UPLOAD_BYTES

log = logging.getLogger(__name__)
MAX_SHARED_ASSET_BYTES = 512 * 1024 * 1024
MAX_SHARED_PAYLOAD_BYTES = 32 * 1024 * 1024
_IMAGE_TYPES = {"image/png", "image/jpeg", "image/webp", "image/gif"}
_NATIVE_ID = re.compile(r"sha256:[0-9a-f]{64}\Z")
_FILE_PATH = re.compile(r"/api/v1/files/([A-Za-z0-9_-]+)/content\Z")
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


async def _native_image_details(chat, session, attachment_id):
    from open_webui.routers.chats import _conversation_history_rpc

    if not _NATIVE_ID.fullmatch(attachment_id):
        raise HTTPException(400, "Invalid shared image reference")
    result = await _conversation_history_rpc(
        chat, session, "session.attachment", {"attachmentId": attachment_id}
    )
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
    }


def _store_workspace_copy(spool, chat_id, share_id, name, media_type, size):
    file_id = str(uuid.uuid4())
    local_path = Path(UPLOAD_DIR) / file_id
    stored_path = None
    try:
        spool.seek(0)
        if isinstance(Storage, LocalStorageProvider):
            descriptor = os.open(
                local_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600
            )
            stored_path = str(local_path)
            with os.fdopen(descriptor, "wb") as destination:
                shutil.copyfileobj(spool, destination, length=64 * 1024)
        else:
            if local_path.exists():
                raise HTTPException(500, "Shared attachment storage is unavailable")
            _, stored_path = Storage.upload_file(
                spool,
                file_id,
                {
                    "user_id": f"shared-{chat_id}",
                    "shared_snapshot": "true",
                },
            )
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
        if stored_path is not None:
            Storage.delete_file(stored_path)
        # Storage adapters may create the local upload before a remote write fails.
        elif not isinstance(Storage, LocalStorageProvider) and local_path.is_file():
            LocalStorageProvider.delete_file(str(local_path))
        raise


async def _workspace_copy(request, user, chat, share_id, path, available):
    from open_webui.routers.dsh_web import download_dsh_chat_workspace_file

    scope = {
        **request.scope,
        "method": "GET",
        "query_string": urlencode({"path": path}).encode(),
        "path": f"/api/v1/dsh/chats/{quote(chat.id, safe='')}/_wangh/workspace/download",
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
    if record.path:
        Storage.delete_file(record.path)
    Files.delete_file_by_id(record.id)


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


async def prepare_shared_snapshot(request, user, chat, session, messages, share_id):
    """Return a detached legacy-compatible snapshot and its private asset manifest."""
    assets, identities, embedded_images = {}, {}, set()
    metadata = {
        "shared_snapshot": {
            "version": 1,
            "source_chat_id": chat.id,
            "share_id": share_id,
            "assets": assets,
        }
    }
    total_bytes = 0
    origin = urlsplit(str(request.base_url))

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
        identity = ("stored_file", record.id)
        if identity not in identities:
            details = await asyncio.to_thread(_file_details, record)
            if expected_size is not None and details["size"] != expected_size:
                raise HTTPException(404, "A shared attachment is unavailable")
            return register(identity, details)
        return identities[identity]

    async def native_image(attachment_id):
        identity = ("native_image", attachment_id)
        if identity not in identities:
            return register(
                identity, await _native_image_details(chat, session, attachment_id)
            )
        return identities[identity]

    async def rewrite_url(url):
        parsed = urlsplit(url)
        if parsed.scheme or parsed.netloc:
            if parsed.scheme not in {"http", "https"} or (
                parsed.scheme,
                parsed.netloc,
            ) != (origin.scheme, origin.netloc):
                return url, None
        file_match = _FILE_PATH.fullmatch(parsed.path)
        if file_match:
            query = parse_qs(parsed.query, keep_blank_values=True)
            if parsed.fragment or query not in ({}, {"attachment": ["true"]}):
                raise HTTPException(400, "Invalid shared attachment URL")
            record = await asyncio.to_thread(Files.get_file_by_id, file_match[1])
            rewritten, asset = await stored_file(record)
            return rewritten + ("?attachment=true" if query else ""), asset
        image_prefix = f"/api/v1/chats/{quote(chat.id, safe='')}/preview/attachments/"
        if parsed.path.startswith(image_prefix):
            if parsed.query or parsed.fragment:
                raise HTTPException(400, "Invalid shared image URL")
            return await native_image(unquote(parsed.path[len(image_prefix) :]))
        workspace_path = (
            f"/api/v1/dsh/chats/{quote(chat.id, safe='')}/_wangh/workspace/download"
        )
        if parsed.path == workspace_path:
            query = parse_qs(parsed.query, keep_blank_values=True)
            paths = query.get("path", [])
            if (
                parsed.fragment
                or len(paths) != 1
                or not paths[0]
                or set(query) - {"path", "preview"}
                or (
                    "preview" in query and query["preview"] not in (["pdf"], ["office"])
                )
            ):
                raise HTTPException(400, "Invalid shared attachment URL")
            identity = ("workspace_file", paths[0])
            if identity not in identities:
                copied = await _workspace_copy(
                    request,
                    user,
                    chat,
                    share_id,
                    paths[0],
                    MAX_SHARED_ASSET_BYTES - total_bytes,
                )
                return register(identity, copied)
            return identities[identity]
        if (
            (parsed.path.startswith("/api/v1/files/") and "/content" in parsed.path)
            or "/preview/attachments/" in parsed.path
            or (
                parsed.path.startswith("/api/v1/dsh/chats/")
                and "/workspace/download" in parsed.path
            )
        ):
            raise HTTPException(400, "Invalid shared attachment URL")
        return url, None

    async def rewrite_text(value):
        if not isinstance(value, str):
            return ""
        value = _REFERENCED_CONVERSATION.sub("", _WORKSPACE_CONTEXT.sub("", value))
        parts, offset = [], 0
        for match in _URL.finditer(value):
            rewritten, _ = await rewrite_url(match[0])
            parts.extend((value[offset : match.start()], rewritten))
            offset = match.end()
        parts.append(value[offset:])
        return "".join(parts)

    async def projected_file(file):
        nonlocal total_bytes
        if not isinstance(file, dict):
            raise HTTPException(400, "Invalid shared attachment")
        native_ref = native_file_reference(file.get("native_file_ref"))
        if native_ref is not None:
            found = await asyncio.to_thread(
                lookup_owned_native_attachment_refs, str(user.id), [native_ref]
            )
            if not found:
                raise HTTPException(404, "A shared attachment is unavailable")
            url, asset = await stored_file(
                found[0][0], expected_size=native_ref["bytes"]
            )
        else:
            url = file.get("url")
            if not isinstance(url, str) or not url:
                raise HTTPException(400, "Invalid shared attachment")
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
        media_type = (asset or {}).get("media_type") or (file.get("meta") or {}).get(
            "content_type"
        )
        if isinstance(media_type, str):
            result["meta"] = {"content_type": media_type}
        return result

    try:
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
            message = {
                "id": message_id,
                "role": original["role"],
                "done": True,
                "content": await rewrite_text(original.get("content")),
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
            if original.get("files"):
                message["files"] = [
                    await projected_file(file) for file in original["files"]
                ]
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
                    if tool.get("files"):
                        clean_tool["files"] = [
                            await projected_file(file) for file in tool["files"]
                        ]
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
