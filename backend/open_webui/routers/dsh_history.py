"""Import OpenWebUI history into the single native conversation log."""

import asyncio
import base64
import copy
import io
import json
import logging
import math
import re
import time
import uuid
from contextlib import nullcontext
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import FileResponse
from bs4 import BeautifulSoup
from PIL import Image, UnidentifiedImageError

from open_webui.internal.db import get_db
from open_webui.models.agents import AgentSession, AgentSessionModel, Agents
from open_webui.models.chats import Chat, ChatFile, ChatModel, Chats
from open_webui.models.files import FileForm, FileModel, Files
from open_webui.models.users import Users
from open_webui.storage.provider import Storage
from open_webui.utils.access_control.files import has_access_to_file
from open_webui.utils.agent_runtime import protocol_for_model
from open_webui.utils.auth import get_verified_user
from open_webui.utils.chat_ownership import has_explicit_dsh_binding
from open_webui.utils.files import get_conversation_workspace_target
from open_webui.utils.misc import get_message_list

router = APIRouter()
log = logging.getLogger(__name__)
_FILE_URL = re.compile(r"^/api/v1/files/([^/]+)/content(?:/[^/]*)?/?$")
_MARKDOWN_IMAGE = re.compile(r"!\[([^\]]*)\]\(([^\s)]+)\)")
_IMAGE_TYPES = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp", "GIF": "image/gif"}


def _history_image_info(source) -> tuple[str, tuple[int, int] | None]:
    # A single-format probe identifies oversized originals without decoding them.
    for image_format in _IMAGE_TYPES:
        try:
            with Image.open(source, formats=[image_format]) as image:
                detected = "JPEG" if image.format == "MPO" else image.format
                if detected in _IMAGE_TYPES:
                    return detected, image.size
        except (Image.DecompressionBombError, Image.DecompressionBombWarning):
            return image_format, None
        except UnidentifiedImageError:
            continue
    raise UnidentifiedImageError("Unsupported historical image type")


def _all_messages(payload: dict) -> list[dict]:
    history = payload.get("history")
    if isinstance(history, dict) and isinstance(history.get("messages"), dict):
        messages = [
            {**message, "id": message.get("id") or key}
            for key, message in history["messages"].items() if isinstance(message, dict)
        ]
    else:
        messages = [message for message in payload.get("messages") or [] if isinstance(message, dict)]
    if payload.get("files"):
        messages.append({"files": payload["files"]})
    return messages


def _content_parts(message: dict) -> list[dict]:
    content = message.get("content") or ""
    parts = [{"type": "text", "text": content}] if isinstance(content, str) else content
    if not isinstance(parts, list) or not all(isinstance(part, dict) for part in parts):
        raise HTTPException(status_code=422, detail="Unsupported message content")
    if not parts or parts == [{"type": "text", "text": ""}]:
        parts = [
            part
            for output in message.get("output", [])
            if isinstance(output, dict) and output.get("type") == "message"
            for part in output.get("content", [])
        ]
    return parts


def _part_image_url(part: dict) -> str | None:
    image = part.get("image_url") or part.get("url") or part.get("source")
    if isinstance(image, dict):
        if image.get("type") == "base64" and image.get("media_type") and image.get("data"):
            return f'data:{image["media_type"]};base64,{image["data"]}'
        image = image.get("url")
    return image if isinstance(image, str) else None


def _message_images(message: dict):
    tools = (tool for tool in message.get("tools") or [] if isinstance(tool, dict))
    for item in (message, *tools):
        for part in _content_parts(item):
            url = _part_image_url(part)
            if url:
                yield url, ""
            if isinstance(part.get("text"), str):
                for match in _MARKDOWN_IMAGE.finditer(part["text"]):
                    yield match[2], match[1]
    for file in _message_files(message):
        if isinstance(file, dict) and isinstance(file.get("url"), str):
            yield file["url"], str(file.get("name") or file.get("filename") or "")


def _message_files(message: dict):
    yield from message.get("files") or []
    for tool in message.get("tools") or []:
        if isinstance(tool, dict):
            yield from tool.get("files") or []


def _file_id(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    match = _FILE_URL.fullmatch(urlsplit(value).path)
    return unquote(match[1]) if match else None


def _file_reference(file: dict) -> tuple[str | None, str, str]:
    nested = file.get("file") if isinstance(file.get("file"), dict) else {}
    file_id = file.get("id") or nested.get("id") or _file_id(file.get("url"))
    if file.get("type") == "collection":
        file_id = None
    name = str(file.get("name") or file.get("filename") or nested.get("filename") or file_id or "")
    url = f"/api/v1/files/{quote(str(file_id), safe='')}/content" if file_id else str(file.get("url") or "")
    return str(file_id) if file_id else None, name, url


def _referenced_files(messages: list[dict]) -> dict[str, str]:
    references = {}
    for message in messages:
        message_id = str(message.get("id") or "")
        for file in _message_files(message):
            if isinstance(file, dict):
                file_id, _, _ = _file_reference(file)
                if file_id:
                    references.setdefault(file_id, message_id)
        for url, _ in _message_images(message):
            file_id = _file_id(url)
            if file_id:
                references.setdefault(file_id, message_id)
    return references


def _persist_inline_image(chat: ChatModel, user, message_id: str, index: int, url: str, name: str) -> FileModel:
    file_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"wanglab:history-060:{chat.id}:{message_id}:{index}"))
    existing = Files.get_file_by_id_and_user_id(file_id, str(user.id))
    if existing is not None:
        return existing
    header, encoded = url.split(",", 1)
    if not header.endswith(";base64"):
        raise HTTPException(status_code=422, detail="Unsupported inline image encoding")
    content = base64.b64decode(encoded, validate=True)
    try:
        image_format, _ = _history_image_info(io.BytesIO(content))
    except OSError as error:
        raise HTTPException(status_code=415, detail="Unsupported historical image type") from error
    media_type = _IMAGE_TYPES[image_format]
    extension = "jpg" if image_format == "JPEG" else image_format.lower()
    name = name or f"image.{extension}"
    _, path = Storage.upload_file(io.BytesIO(content), f"{file_id}.{extension}", {
        "OpenWebUI-User-Id": str(user.id), "OpenWebUI-File-Id": file_id,
    })
    saved = Files.insert_new_file(str(user.id), FileForm(
        id=file_id, filename=name, path=path, data={},
        meta={
            "name": name, "content_type": media_type, "size": len(content),
            "data": {"chat_id": chat.id, "message_id": message_id, "history_inline_image": True},
        },
    ))
    if saved is None:
        raise HTTPException(status_code=500, detail="Historical image could not be saved")
    return saved


def _historical_assets(chat: ChatModel, user) -> tuple[dict[str, FileModel], dict[str, dict]]:
    messages = _all_messages(chat.chat)
    references = _referenced_files(messages)
    files = {
        file.id: file for file in Files.get_files_by_ids(list(references))
        if file.user_id == str(user.id) or user.role == "admin" or has_access_to_file(file.id, "read", user)
    } if references else {}
    inline_images = {}
    for message in messages:
        for index, (url, name) in enumerate(_message_images(message)):
            if not url.startswith("data:image/") or url in inline_images:
                continue
            file = _persist_inline_image(chat, user, str(message.get("id") or ""), index, url, name)
            files[file.id] = file
            inline_images[url] = file.id
    images = {}
    for file in files.values():
        content_type = (file.meta or {}).get("content_type")
        if not str(content_type or "").startswith("image/") and Path(file.filename).suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp", ".gif"}:
            continue
        if not file.path:
            continue
        try:
            path = Path(Storage.get_file(file.path))
            image_format, size = _history_image_info(path)
            if size is None:
                log.warning("Historical image %s exceeds the pixel limit; keeping its file reference", file.id)
                continue
            images[file.id] = {
                "attachmentId": f"openwebui:{user.id}:{file.id}",
                "mediaType": _IMAGE_TYPES[image_format],
                "bytes": path.stat().st_size,
                "width": size[0],
                "height": size[1],
                "name": file.filename,
            }
        except UnidentifiedImageError:
            log.info("Historical image %s uses an unsupported inline format; keeping its file reference", file.id)
        except OSError:
            log.warning("Historical image %s has no readable original", file.id)
    images.update({url: images[file_id] for url, file_id in inline_images.items() if file_id in images})
    return files, images


def _complete_branch(messages: object) -> bool:
    return (
        isinstance(messages, list)
        and bool(messages)
        and all(isinstance(item, dict) and item.get("role") for item in messages)
        and not messages[0].get("parentId")
        and all(
            not item.get("parentId") or item["parentId"] == messages[index - 1].get("id")
            for index, item in enumerate(messages[1:], 1)
        )
    )


def _active_messages(payload: dict) -> list[dict]:
    history = payload.get("history")
    if isinstance(history, dict) and history.get("messages"):
        messages = get_message_list(history["messages"], history.get("currentId"))
        if not messages or messages[0].get("parentId"):
            saved = payload.get("messages")
            # OpenWebUI also saves the displayed branch as an ordered list.
            if _complete_branch(saved):
                messages = saved
            else:
                current = history["messages"].get(history.get("currentId"))
                # Legacy error placeholders can point outside the saved tree.
                if isinstance(current, dict) and current.get("error") and not current.get("role"):
                    for message_id in reversed(history["messages"]):
                        message = history["messages"][message_id]
                        if not isinstance(message, dict) or not message.get("role"):
                            continue
                        branch = get_message_list(history["messages"], message_id)
                        if _complete_branch(branch):
                            log.warning(
                                "Historical error cursor %s replaced by saved branch %s",
                                history.get("currentId"), message_id,
                            )
                            return branch
                raise HTTPException(
                    status_code=422, detail="The conversation branch is incomplete"
                )
    else:
        messages = payload.get("messages") or []
    if not isinstance(messages, list) or not all(
        isinstance(item, dict) for item in messages
    ):
        raise HTTPException(
            status_code=422, detail="The conversation history is invalid"
        )
    return messages


def _text_blocks(text: str) -> list[dict]:
    # OpenWebUI serializes reasoning and tool results in typed details elements.
    blocks = []
    cursor = 0
    for match in re.finditer(r'<details\s+[^>]*type=["\x27](reasoning|tool_calls|code_interpreter)["\x27][^>]*>[\s\S]*?</details>', text):
        if match.start() > cursor:
            blocks.append({"type": "text", "text": text[cursor:match.start()]})
        details = BeautifulSoup(match.group(), "html.parser").find("details")
        summary = details.find("summary")
        if summary is not None:
            summary.decompose()
        body = details.get_text().strip()
        if match.group(1) == "reasoning":
            body = "\n".join(line.removeprefix("> ") for line in body.splitlines())
            blocks.append({"type": "reasoning", "text": body})
        else:
            result = details.get("result")
            if result:
                body = str(result)
            if body:
                blocks.append({"type": "text", "text": body})
        cursor = match.end()
    if cursor < len(text):
        blocks.append({"type": "text", "text": text[cursor:]})
    return blocks


def _saved_images(text: str, images: dict[str, dict], *, native: bool) -> list[dict]:
    blocks = []
    cursor = 0
    for match in _MARKDOWN_IMAGE.finditer(text):
        image = images.get(_file_id(match[2]) or match[2])
        if image is None:
            continue
        blocks.extend(_text_blocks(text[cursor:match.start()]))
        file_id = image["attachmentId"].rsplit(":", 1)[1]
        blocks.append({"type": "image", "attachment": image} if native else {"type": "text", "text": f"![{match[1]}](/api/v1/files/{file_id}/content)"})
        cursor = match.end()
    blocks.extend(_text_blocks(text[cursor:]))
    return blocks


def _message_content(
    message: dict, files: dict[str, FileModel], images: dict[str, dict]
) -> list[dict]:
    parts = _content_parts(message)
    blocks = []
    if reasoning := message.get("reasoning_content") or message.get("reasoning"):
        blocks.append({"type": "reasoning", "text": str(reasoning)})
    for part in parts:
        if not isinstance(part, dict):
            raise HTTPException(
                status_code=422, detail="Unsupported message content"
            )
        kind = part.get("type")
        if kind in {"text", "input_text", "output_text"} and isinstance(part.get("text"), str):
            blocks.extend(_saved_images(part["text"], images, native=message.get("role") == "user"))
        elif kind in {"reasoning", "thinking"}:
            blocks.append({"type": "reasoning", "text": str(part.get("text") or part.get("thinking") or "")})
        elif kind in {"image", "image_url", "output_image"}:
            url = _part_image_url(part)
            if not isinstance(url, str) or not url:
                raise HTTPException(
                    status_code=422,
                    detail="An image message has no saved image reference",
                )
            saved = images.get(_file_id(url) or url)
            if saved and message.get("role") == "user":
                blocks.append({"type": "image", "attachment": saved})
            else:
                if saved:
                    url = f'/api/v1/files/{saved["attachmentId"].rsplit(":", 1)[1]}/content'
                blocks.append({"type": "text", "text": f"![]({url})"})
        else:
            blocks.append({"type": "text", "text": json.dumps(part, ensure_ascii=False)})
    text = "\n\n".join(block.get("text", "") for block in blocks)
    image_ids = {block["attachment"]["attachmentId"] for block in blocks if block["type"] == "image"}
    attachments = []
    linked_urls = set()
    for file in message.get("files") or []:
        if not isinstance(file, dict):
            raise HTTPException(
                status_code=422, detail="Unsupported attachment reference"
            )
        file_id, name, url = _file_reference(file)
        record = files.get(file_id)
        if record:
            name = record.filename
        image = images.get(file_id or url)
        if image and message.get("role") == "user":
            if image["attachmentId"] not in image_ids:
                blocks.append({"type": "image", "attachment": image})
                image_ids.add(image["attachmentId"])
            continue
        if image:
            url = f'/api/v1/files/{image["attachmentId"].rsplit(":", 1)[1]}/content'
        if not url:
            if name:
                blocks.append({"type": "text", "text": name})
            continue
        if url in linked_urls or url in text:
            continue
        linked_urls.add(url)
        if file_id and message.get("role") == "user":
            attachments.append(f'@"{url}/{quote(name, safe="")}"\n')
        else:
            label = name.replace("[", "\\[").replace("]", "\\]")
            image_marker = "!" if file.get("type") == "image" else ""
            blocks.append({"type": "text", "text": f"{image_marker}[{label}]({url})"})
    if attachments:
        blocks.insert(0, {"type": "text", "text": "".join(attachments)})
    if message.get("error") and not any(block.get("text") for block in blocks):
        error = message["error"]
        blocks.append({"type": "text", "text": error if isinstance(error, str) else json.dumps(error, ensure_ascii=False)})
    return blocks or [{"type": "text", "text": ""}]


def history_events(
    chat: ChatModel,
    model_id: str,
    *,
    files: dict[str, FileModel] | None = None,
    images: dict[str, dict] | None = None,
) -> list[dict]:
    """Project only the selected branch without reissuing historical usage."""
    events = []
    turn = 0
    step = 0
    turn_time = chat.created_at * 1000
    turn_reason = {"kind": "interrupted"}
    message_ids = set()
    call_ids = set()
    contextual_files = set()
    files = files or {}
    images = images or {}

    def append(kind, data, *, surface=False):
        events.append(
            {
                "type": kind,
                "seq": len(events),
                "time": turn_time,
                "data": data,
                **({"surfaceOp": "append"} if surface else {}),
            }
        )

    for index, message in enumerate(_active_messages(chat.chat)):
        role = message.get("role")
        message_id = str(message.get("id") or f"{chat.id}-message-{index}")
        if message_id in message_ids:
            raise HTTPException(
                status_code=422,
                detail="The conversation has duplicate message identities",
            )
        message_ids.add(message_id)
        if role == "user" and turn:
            append("turn/end", {"turn": turn, "reason": turn_reason})
        timestamp = message.get("timestamp")
        if (
            isinstance(timestamp, (int, float))
            and not isinstance(timestamp, bool)
            and math.isfinite(timestamp)
        ):
            turn_time = int(
                timestamp * 1000 if timestamp < 100_000_000_000 else timestamp
            )
        content = _message_content(message, files, images)
        if role == "user" or turn == 0:
            turn += 1
            step = 0
            turn_reason = {"kind": "interrupted"}
            append("turn/start", {"turn": turn})
        if role != "assistant":
            append(
                "user/message",
                {
                    "id": message_id,
                    "role": "user",
                    "content": content,
                    "source": {"kind": "user"} if role == "user" else {
                        "kind": "plugin", "plugin": "openwebui-history", "form": "recall"
                    },
                },
                surface=True,
            )
            for file_id in _referenced_files([message]):
                file = files.get(file_id)
                if file is None or file_id in contextual_files or file_id in images:
                    continue
                extracted = (file.data or {}).get("content")
                if isinstance(extracted, str) and extracted.strip():
                    contextual_files.add(file_id)
                    append(
                        "user/message",
                        {
                            "id": f"{chat.id}-file-{file_id}",
                            "role": "user",
                            "content": [{"type": "text", "text": f"{file.filename}\n\n{extracted}"}],
                            "source": {"kind": "plugin", "plugin": "openwebui-files", "form": "notice", "summary": file.filename[:120]},
                        },
                        surface=True,
                    )
        else:
            step += 1
            interrupted = message.get("done") is False or bool(message.get("error"))
            tools = []
            for tool_index, tool in enumerate(message.get("tools") or []):
                if not isinstance(tool, dict) or not isinstance(tool.get("name"), str) or not tool["name"]:
                    continue
                call_id = str(tool.get("id") or f"history-tool-{message_id}-{tool_index}")
                while call_id in call_ids:
                    call_id = f"history-{call_id}"
                call_ids.add(call_id)
                arguments = tool.get("arguments")
                call = {
                    "type": "tool-call", "id": call_id, "name": tool["name"],
                    "arguments": arguments if isinstance(arguments, str) else "{}",
                }
                content.append(call)
                tools.append((call, tool))
            append("step/start", {"turn": turn, "step": step})
            append(
                "assistant/message",
                {
                    "turn": turn,
                    "step": step,
                    "message": {
                        "id": message_id,
                        "role": "assistant",
                        "content": content,
                        "source": {
                            "kind": "model",
                            "provider": str(message.get("provider") or "openwebui"),
                            "model": str(message.get("model") or model_id),
                        },
                    },
                    **({"interrupted": True} if interrupted else {}),
                },
                surface=True,
            )
            for call, tool in tools:
                call_id = call["id"]
                append("tool/call", {
                    "turn": turn, "step": step, "callId": call_id,
                    "name": call["name"], "arguments": call["arguments"],
                })
                result = _message_content(tool, files, images)
                if tool.get("status") == "running":
                    result.append({"type": "text", "text": "Tool execution was interrupted."})
                append("tool/result", {
                    "turn": turn, "step": step, "message": {
                        "id": f"history-result-{message_id}-{len(events)}",
                        "role": "user",
                        "source": {"kind": "tool", "callId": call_id},
                        "content": [{
                            "type": "tool-result", "toolCallId": call_id, "content": result,
                            "isError": tool.get("status") in {"error", "running"},
                        }],
                    },
                }, surface=True)
            append("step/end", {"turn": turn, "step": step})
            turn_reason = {"kind": "interrupted" if interrupted else "completed"}
    if turn:
        append("turn/end", {"turn": turn, "reason": turn_reason})
    return events


def _bind_history(
    source,
    user,
    *,
    session_id,
    worker_url,
    root,
    project_id,
    model_id,
    protocol,
    files=None,
    db=None,
):
    from open_webui.routers.dsh_web import DshChatContext

    with nullcontext(db) if db is not None else get_db() as database:
        chat = (
            database.query(Chat)
            .filter_by(id=source.id, user_id=str(user.id))
            .with_for_update()
            .populate_existing()
            .first()
        )
        if chat is None:
            raise HTTPException(status_code=404, detail="WanglabAI chat not found")
        existing = (
            database.query(AgentSession)
            .filter_by(chat_id=source.id, user_id=str(user.id))
            .first()
        )
        if (
            has_explicit_dsh_binding(chat.chat)
            and existing is not None
            and existing.harness_session_id == session_id
        ):
            return DshChatContext(
                chat.id,
                ChatModel.model_validate(chat),
                AgentSessionModel.model_validate(existing),
            )
        if (
            existing is not None
            or chat.chat != source.chat
            or chat.folder_id != source.folder_id
            or chat.project_id != source.project_id
        ):
            raise HTTPException(
                status_code=409, detail="The conversation changed during import"
            )
        Agents._assert_project_access(
            database, user_id=str(user.id), project_id=project_id
        )
        now = int(time.time() * 1000)
        state = {
            "workspace_root": root,
            "agent_preset": "minimal",
            "agent_mode": "minimal",
            "harness": {"worker_url": worker_url},
        }
        if source.folder_id:
            state["workspace_folder_id"] = source.folder_id
        if project_id is not None:
            state["project"] = {"project_id": project_id}
        binding = AgentSession(
            id=str(uuid.uuid4()),
            user_id=str(user.id),
            chat_id=chat.id,
            harness_session_id=session_id,
            model_id=model_id,
            protocol=protocol,
            project_id=project_id,
            context_state=state,
            created_at=now,
            updated_at=now,
        )
        chat.chat = {
            **copy.deepcopy(chat.chat),
            "wangh_surface": "dsh",
            "harness_session_id": session_id,
        }
        if files:
            linked = {
                item[0] for item in database.query(ChatFile.file_id).filter_by(chat_id=chat.id)
            }
            references = _referenced_files(_all_messages(source.chat))
            for file in files.values():
                metadata = (file.meta or {}).get("data") or {}
                if metadata.get("history_inline_image") and metadata.get("chat_id") == source.id:
                    references[file.id] = metadata.get("message_id") or ""
            for file_id, message_id in references.items():
                if file_id not in files or file_id in linked:
                    continue
                database.add(ChatFile(
                    id=str(uuid.uuid4()), user_id=str(user.id), chat_id=chat.id,
                    message_id=message_id or None, file_id=file_id,
                    created_at=source.created_at, updated_at=source.updated_at,
                ))
        database.add(binding)
        database.commit()
        database.refresh(binding)
        return DshChatContext(
            chat.id,
            ChatModel.model_validate(chat),
            AgentSessionModel.model_validate(binding),
        )


@router.post("/chats/{chat_id}/_wangh/import-history")
async def import_history(
    request: Request, chat_id: str, user=Depends(get_verified_user)
) -> dict:
    from open_webui.routers.dsh_web import (
        _chat_model_id,
        _authorized_model_catalog,
        _initial_authorized_model_id,
        _resolve_chat_context,
        _resolve_target,
        _target_rpc,
        _user_settings_dict,
        _workspace_rebind_locks,
    )

    # Opening an already bound chat is a read. Answer it without waiting behind
    # a workspace rebind of the same chat; only a legacy import takes the lock.
    metadata = await asyncio.to_thread(
        Chats.get_chat_metadata_by_id_and_user_id, chat_id, str(user.id)
    )
    if metadata is None:
        raise HTTPException(status_code=404, detail="WanglabAI chat not found")
    if has_explicit_dsh_binding(metadata.chat):
        context = await asyncio.to_thread(
            _resolve_chat_context, user, chat_id, metadata=metadata
        )
        return await _opened_chat(request, user, context)

    lock_key = (id(asyncio.get_running_loop()), str(user.id), chat_id)
    lock = _workspace_rebind_locks.setdefault(lock_key, asyncio.Lock())
    async with lock:
        metadata = await asyncio.to_thread(
            Chats.get_chat_metadata_by_id_and_user_id, chat_id, str(user.id)
        )
        if metadata is None:
            raise HTTPException(status_code=404, detail="WanglabAI chat not found")
        if has_explicit_dsh_binding(metadata.chat):
            context = await asyncio.to_thread(
                _resolve_chat_context, user, chat_id, metadata=metadata
            )
            # Opening history is a metadata read. Folder file preparation stays
            # on send and actual Files access, outside the navigation chain.
            return await _opened_chat(request, user, context)
        source = await asyncio.to_thread(
            Chats.get_chat_by_id_and_user_id, chat_id, str(user.id)
        )
        if source is None:
            raise HTTPException(status_code=404, detail="WanglabAI chat not found")
        original_model_id = _chat_model_id(source)
        catalog = await asyncio.to_thread(_authorized_model_catalog, request, user)
        model_id = _initial_authorized_model_id(request, catalog, original_model_id)
        if not model_id:
            preferred = (_user_settings_dict(user).get("ui") or {}).get("models") or []
            model_id = next((item for item in preferred if item in catalog), "") or _initial_authorized_model_id(request, catalog)
        files, images = await asyncio.to_thread(_historical_assets, source, user)
        events = await asyncio.to_thread(
            history_events, source, original_model_id, files=files, images=images
        )
        workspace, directory = await asyncio.to_thread(
            get_conversation_workspace_target,
            {"chat_id": chat_id, "project_id": source.project_id},
            user,
        )
        root = workspace.terminal_path(directory)
        session_id = f"history-060-{chat_id}"
        target = await _resolve_target(request, user, affinity_key=session_id)
        await _target_rpc(
            target,
            "session.importHistory",
            {
                "sessionId": session_id,
                "cwd": root,
                "agentPreset": "minimal",
                "formatVersion": 0,
                "createdAt": int(events[0]["time"]) if events else int(time.time() * 1000),
                "events": events,
            },
            rpc_id=f"import-history-{chat_id}",
        )
        context = await asyncio.to_thread(
            _bind_history,
            source,
            user,
            session_id=session_id,
            worker_url=target.base_url.removesuffix("/agent"),
            root=root,
            project_id=workspace.project_id,
            model_id=model_id or original_model_id,
            protocol=protocol_for_model(catalog[model_id]) if model_id else "openai-completions",
            files=files,
        )
        # A frame started before this import saw no binding; the host restarts it.
        return {**await _opened_chat(request, user, context), "imported": True}


async def _opened_chat(request: Request, user, context) -> dict:
    """Return the chat binding with the host-authored model directory scope."""
    from open_webui.routers.chats import _chat_response_payload
    from open_webui.routers.dsh_web import (
        _embedded_workspace_binding,
        _session_value,
    )

    if (context.chat.meta or {}).get("shared_chat_copy"):
        from open_webui.models.files import File as FileRecord
        from open_webui.routers.dsh_attachments import commit_attachment

        def pending_copies():
            with get_db() as db:
                records = db.query(FileRecord).join(ChatFile, ChatFile.file_id == FileRecord.id).filter(
                    ChatFile.chat_id == context.chat_id, FileRecord.user_id == str(user.id),
                ).all()
                return [record.id for record in records
                        if (data := (record.meta or {}).get("data", {})).get("shared_chat_copy")
                        and data.get("chat_id") == context.chat_id and not data.get("destinations")]

        for file_id in await asyncio.to_thread(pending_copies):
            await commit_attachment(request, context.chat_id, file_id, user)

        def finish_copies():
            with get_db() as db:
                chat = db.query(Chat).filter_by(id=context.chat_id, user_id=str(user.id)).with_for_update().first()
                if chat is not None:
                    metadata = dict(chat.meta or {})
                    metadata.pop("shared_chat_copy", None)
                    chat.meta = metadata
                    db.commit()
                    context.chat.meta = metadata

        await asyncio.to_thread(finish_copies)

    result = _chat_response_payload(context.chat, user_id=str(user.id))
    result["chat"]["models"] = [_session_value(context.session, "model_id")]
    result["workspace"] = await _embedded_workspace_binding(request, user, context)
    return result


@router.get("/internal/history/images/{user_id}/{file_id}")
async def read_history_image(
    user_id: str,
    file_id: str,
    authorization: str | None = Header(default=None),
):
    """Serve original image bytes only to the authenticated native attachment provider."""
    from open_webui.routers.agent_runtime import _runtime_auth

    _runtime_auth(authorization=authorization, x_agent_runtime_token=None)

    def resolve():
        user = Users.get_user_by_id(user_id)
        file = Files.get_file_by_id(file_id)
        if user is None or file is None or not file.path or not (
            file.user_id == user_id or user.role == "admin" or has_access_to_file(file_id, "read", user)
        ):
            raise HTTPException(status_code=404, detail="Image not found")
        path = Path(Storage.get_file(file.path))
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Image not found")
        try:
            image_format, _ = _history_image_info(path)
        except OSError as error:
            raise HTTPException(status_code=415, detail="Unsupported image type") from error
        return path, _IMAGE_TYPES[image_format]

    path, media_type = await asyncio.to_thread(resolve)
    return FileResponse(path, media_type=media_type, headers={"Cache-Control": "private, no-store"})
