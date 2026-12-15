import asyncio
import base64
import json
import logging
import re
import time
import uuid
from copy import deepcopy
from pathlib import Path, PurePosixPath
from typing import Optional
from urllib.parse import quote
import aiohttp
from sqlalchemy.orm import Session


from open_webui.socket.main import get_event_emitter
from open_webui.models.chats import (
    Chat,
    ChatForm,
    ChatImportForm,
    ChatUsageStatsListResponse,
    ChatsImportForm,
    ChatResponse,
    Chats,
    ChatTitleIdResponse,
    ChatLocationResponse,
    SharedChatResponse,
)
from open_webui.models.tags import TagModel, Tags
from open_webui.models.folders import Folders
from open_webui.models.projects import ProjectsTable
from open_webui.internal.db import get_session

from open_webui.config import ENABLE_ADMIN_CHAT_ACCESS, ENABLE_ADMIN_EXPORT
from open_webui.constants import ERROR_MESSAGES
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, WebSocket, status
from pydantic import BaseModel, Field


from open_webui.utils.auth import get_admin_user, get_verified_user
from open_webui.utils.access_control import has_permission
from open_webui.utils.chat_ownership import has_explicit_dsh_binding
from open_webui.utils.chat_titles import next_branch_title
from open_webui.utils.chat_search import parse_chat_search, chat_search_snippet
from open_webui.utils.chat_search_cache import load_search_snapshot, save_search_snapshot
from open_webui.utils.harness_pool import HarnessPoolConfigurationError, assigned_harness_worker, select_harness_worker, harness_worker_headers
from open_webui.utils.misc import get_message_list

log = logging.getLogger(__name__)
Projects = ProjectsTable()

router = APIRouter()


async def _verify_project_access(project_id: Optional[int], user_id: str, db: Session) -> None:
    if project_id is None:
        return
    if Projects.get_project_by_id(project_id, user_id, db=db) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="WanglabAI project not found",
        )


async def _sync_chat_project_session(
    chat_id: str, user_id: str, project_id: Optional[int], db: Session
) -> None:
    try:
        from open_webui.models.agents import Agents

        session = Agents.get_session_by_chat(chat_id, user_id, db=db)
        if session is not None:
            Agents.bind_session_to_project(
                session.id, user_id=user_id, project_id=project_id, db=db
            )
    except Exception:
        log.warning(
            "Could not sync WanglabAI chat project to runtime session",
            exc_info=True,
        )

def _is_harness_attachment(value: object) -> bool:
    if not isinstance(value, dict):
        return False
    attachment_type = value.get("type")
    if attachment_type == "workspace_file":
        return isinstance(value.get("path"), str) and bool(value["path"].strip())
    content_type = str(value.get("content_type") or "").lower()
    return attachment_type == "image" or (
        attachment_type == "file" and content_type.startswith("image/")
    )


def _normalize_attachments(value: object) -> list[dict]:
    if not isinstance(value, list):
        return []
    attachments = []
    seen = set()
    for item in value:
        if not _is_harness_attachment(item):
            continue
        serialized = json.dumps(item, sort_keys=True, ensure_ascii=False)
        if serialized in seen:
            continue
        seen.add(serialized)
        attachments.append(deepcopy(item))
    return attachments


def _normalize_message_attachments(message: object) -> None:
    if not isinstance(message, dict) or "files" not in message:
        return
    attachments = _normalize_attachments(message.get("files"))
    if attachments:
        message["files"] = attachments
    else:
        message.pop("files", None)


def _normalize_chat_payload(value: object) -> dict:
    payload = deepcopy(value) if isinstance(value, dict) else {}

    attachments = _normalize_attachments(payload.get("files"))
    if attachments:
        payload["files"] = attachments
    else:
        payload.pop("files", None)

    history = payload.get("history")
    messages = history.get("messages") if isinstance(history, dict) else None
    if isinstance(messages, dict):
        for message in messages.values():
            _normalize_message_attachments(message)

    flat_messages = payload.get("messages")
    if isinstance(flat_messages, list):
        for message in flat_messages:
            _normalize_message_attachments(message)
    return payload


def _is_dsh_native_chat(
    chat: object,
    *,
    user_id: Optional[str] = None,
    db: Optional[Session] = None,
) -> bool:
    """Return whether DSH, rather than legacy chat JSON, owns this chat.

    AgentSession rows predate DSH and are not ownership markers. Native
    conversations always carry an explicit WangH/session marker in chat JSON.
    """

    payload = getattr(chat, "chat", None)
    return has_explicit_dsh_binding(payload)


def _reject_legacy_dsh_operation(
    chat: object,
    *,
    operation: str,
    user_id: Optional[str] = None,
    db: Optional[Session] = None,
) -> None:
    if _is_dsh_native_chat(chat, user_id=user_id, db=db):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Native WanglabAI conversations are managed by DSH; "
                f"legacy chat {operation} is unavailable"
            ),
        )


_LEGACY_PROJECTION_KEYS = frozenset(
    {
        "history",
        "messages",
        "params",
        "task_ids",
        "taskIds",
        "selectionThreads",
        "files",
    }
)


def _reject_dsh_projection_update(
    chat: object,
    payload: object,
    *,
    user_id: Optional[str] = None,
    db: Optional[Session] = None,
) -> None:
    """Reject writes that would make legacy JSON authoritative for DSH."""

    if not _is_dsh_native_chat(chat, user_id=user_id, db=db):
        return
    if not isinstance(payload, dict):
        return
    changed = sorted(_LEGACY_PROJECTION_KEYS.intersection(payload.keys()))
    if not changed:
        return
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=(
            "Native WanglabAI conversations keep transcript and usage in DSH; "
            f"legacy fields cannot be updated ({', '.join(changed)})"
        ),
    )


def _chat_response_payload(
    chat: object,
    *,
    user_id: Optional[str] = None,
    db: Optional[Session] = None,
) -> dict:
    """Project a chat for read-only consumers without leaking DSH transcript.

    The legacy chat row is still used for title/folder/sidebar metadata. DSH
    prompt text and usage live in its event store; returning the placeholder
    history from a generic chat GET would make the old TXT/PDF/JSON exporters a
    second transcript surface.
    """

    if hasattr(chat, "model_dump"):
        model = chat.model_dump()
    elif isinstance(chat, dict):
        model = dict(chat)
    else:
        model = dict(vars(chat))
    payload = model.get("chat")
    if not _is_dsh_native_chat(chat, user_id=user_id, db=db) or not isinstance(payload, dict):
        return model
    projected = {key: value for key, value in payload.items() if key not in _LEGACY_PROJECTION_KEYS}
    projected["wangh_surface"] = "dsh"
    projected["history"] = {"messages": {}, "currentId": None}
    projected["messages"] = []
    projected["params"] = {}
    model["chat"] = projected
    return model


def _build_branch_chain(
    history: dict, branch_point_message_id: str
) -> tuple[list[str], dict[str, str]]:
    messages = history.get("messages", {})
    chain_ids = []
    visited = set()
    current_id = branch_point_message_id

    while current_id:
        if current_id in visited:
            raise ValueError("Cycle detected in chat history")
        message = messages.get(current_id)
        if not isinstance(message, dict):
            raise ValueError("Branch point message was not found")
        chain_ids.append(current_id)
        visited.add(current_id)
        parent_id = message.get("parentId")
        current_id = parent_id if isinstance(parent_id, str) and parent_id else None

    chain_ids.reverse()
    return chain_ids, {message_id: str(uuid.uuid4()) for message_id in chain_ids}


def _build_branch_history(
    history: dict, branch_point_message_id: str
) -> tuple[dict, list[str], dict[str, str]]:
    if not isinstance(history, dict) or not isinstance(history.get("messages"), dict):
        raise ValueError("Chat history is invalid")

    messages = history["messages"]
    chain_ids, message_id_map = _build_branch_chain(history, branch_point_message_id)
    branched_messages = {}

    for index, original_id in enumerate(chain_ids):
        message = deepcopy(messages[original_id])
        message_id = message_id_map[original_id]
        message["id"] = message_id
        message["parentId"] = message_id_map[chain_ids[index - 1]] if index else None
        message["childrenIds"] = (
            [message_id_map[chain_ids[index + 1]]] if index + 1 < len(chain_ids) else []
        )
        branched_messages[message_id] = message

    return (
        {
            "messages": branched_messages,
            "currentId": message_id_map[branch_point_message_id],
        },
        chain_ids,
        message_id_map,
    )


def _append_branch_file(files: list[dict], seen: set[str], file: object) -> None:
    if not _is_harness_attachment(file):
        return
    serialized = json.dumps(file, sort_keys=True, ensure_ascii=False)
    if serialized in seen:
        return
    seen.add(serialized)
    files.append(deepcopy(file))


def _collect_branch_files(
    messages: dict, chain_ids: list[str], chat_files: object = None
) -> list[dict]:
    files = []
    seen = set()

    for message_id in chain_ids:
        message = messages.get(message_id)
        if not isinstance(message, dict):
            continue
        for file in message.get("files") or []:
            _append_branch_file(files, seen, file)

    if files:
        return files

    has_message_file_metadata = False
    for message in messages.values():
        if not isinstance(message, dict):
            continue
        for file in message.get("files") or []:
            if _is_harness_attachment(file):
                has_message_file_metadata = True
                break
        if has_message_file_metadata:
            break

    if not has_message_file_metadata and isinstance(chat_files, list):
        for file in chat_files:
            _append_branch_file(files, seen, file)

    return files


def _remap_selection_threads(value: object, message_id_map: dict[str, str]) -> dict:
    if not isinstance(value, dict):
        return {"version": 1, "items": []}

    items = []
    for thread in value.get("items") or []:
        if not isinstance(thread, dict):
            continue
        source_id = thread.get("sourceMessageId")
        if source_id not in message_id_map:
            continue
        remapped = deepcopy(thread)
        remapped["sourceMessageId"] = message_id_map[source_id]
        items.append(remapped)

    version = value.get("version")
    return {"version": version if isinstance(version, int) else 1, "items": items}


def _build_branch_chat(
    source_chat: dict,
    source_chat_id: str,
    branch_point_message_id: str,
    title: str,
) -> dict:
    if not isinstance(source_chat, dict):
        raise ValueError("Chat payload is invalid")

    payload = deepcopy(source_chat)
    source_history = payload.get("history")
    history, chain_ids, message_id_map = _build_branch_history(
        source_history, branch_point_message_id
    )
    source_messages = source_history["messages"]
    if source_messages[branch_point_message_id].get("role") != "assistant":
        raise ValueError("Branch point must be an assistant message")

    payload["history"] = history
    payload["files"] = _collect_branch_files(
        source_messages, chain_ids, payload.get("files")
    )
    payload["selectionThreads"] = _remap_selection_threads(
        payload.get("selectionThreads"), message_id_map
    )
    payload["title"] = title
    payload["timestamp"] = int(time.time() * 1000)
    payload["originalChatId"] = source_chat_id
    payload["branchPointMessageId"] = message_id_map[branch_point_message_id]
    payload.pop("messages", None)
    return _normalize_chat_payload(payload)


############################
# GetChatList
############################


@router.get("/", response_model=list[ChatTitleIdResponse])
@router.get("/list", response_model=list[ChatTitleIdResponse])
def get_session_user_chat_list(
    user=Depends(get_verified_user),
    page: Optional[int] = None,
    include_pinned: Optional[bool] = False,
    include_folders: bool = True,
    db: Session = Depends(get_session),
):
    try:
        if page is not None:
            limit = 60
            skip = (page - 1) * limit

            return Chats.get_chat_title_id_list_by_user_id(
                user.id,
                include_folders=include_folders,
                include_pinned=include_pinned,
                skip=skip,
                limit=limit,
                db=db,
            )
        else:
            return Chats.get_chat_title_id_list_by_user_id(
                user.id,
                include_folders=include_folders,
                include_pinned=include_pinned,
                db=db,
            )
    except Exception as e:
        log.exception(e)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=ERROR_MESSAGES.DEFAULT()
        )


############################
# GetChatUsageStats
# EXPERIMENTAL: may be removed in future releases
############################


@router.get("/{id}/location", response_model=ChatLocationResponse)
def get_chat_location(
    id: str, user=Depends(get_verified_user), db: Session = Depends(get_session),
):
    location = Chats.get_chat_location_by_id_and_user_id(id, user.id, db=db)
    if location is None:
        raise HTTPException(status_code=404, detail=ERROR_MESSAGES.NOT_FOUND)
    return location


@router.get("/stats/usage", response_model=ChatUsageStatsListResponse)
def get_session_user_chat_usage_stats(
    items_per_page: Optional[int] = 50,
    page: Optional[int] = 1,
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    try:
        limit = items_per_page
        skip = (page - 1) * limit

        result = Chats.get_chats_by_user_id(user.id, skip=skip, limit=limit, db=db)

        chats = result.items
        total = result.total

        chat_stats = []
        for chat in chats:
            messages_map = chat.chat.get("history", {}).get("messages", {})
            message_id = chat.chat.get("history", {}).get("currentId")

            if messages_map and message_id:
                try:
                    history_models = {}
                    history_message_count = len(messages_map)
                    history_user_messages = []
                    history_assistant_messages = []

                    for message in messages_map.values():
                        if message.get("role", "") == "user":
                            history_user_messages.append(message)
                        elif message.get("role", "") == "assistant":
                            history_assistant_messages.append(message)
                            model = message.get("model", None)
                            if model:
                                if model not in history_models:
                                    history_models[model] = 0
                                history_models[model] += 1

                    average_user_message_content_length = (
                        sum(
                            len(message.get("content", ""))
                            for message in history_user_messages
                        )
                        / len(history_user_messages)
                        if len(history_user_messages) > 0
                        else 0
                    )
                    average_assistant_message_content_length = (
                        sum(
                            len(message.get("content", ""))
                            for message in history_assistant_messages
                        )
                        / len(history_assistant_messages)
                        if len(history_assistant_messages) > 0
                        else 0
                    )

                    response_times = []
                    for message in history_assistant_messages:
                        user_message_id = message.get("parentId", None)
                        if user_message_id and user_message_id in messages_map:
                            user_message = messages_map[user_message_id]
                            response_time = message.get(
                                "timestamp", 0
                            ) - user_message.get("timestamp", 0)

                            response_times.append(response_time)

                    average_response_time = (
                        sum(response_times) / len(response_times)
                        if len(response_times) > 0
                        else 0
                    )

                    message_list = get_message_list(messages_map, message_id)
                    message_count = len(message_list)

                    models = {}
                    for message in reversed(message_list):
                        if message.get("role") == "assistant":
                            model = message.get("model", None)
                            if model:
                                if model not in models:
                                    models[model] = 0
                                models[model] += 1

                            annotation = message.get("annotation", {})

                    chat_stats.append(
                        {
                            "id": chat.id,
                            "models": models,
                            "message_count": message_count,
                            "history_models": history_models,
                            "history_message_count": history_message_count,
                            "history_user_message_count": len(history_user_messages),
                            "history_assistant_message_count": len(
                                history_assistant_messages
                            ),
                            "average_response_time": average_response_time,
                            "average_user_message_content_length": average_user_message_content_length,
                            "average_assistant_message_content_length": average_assistant_message_content_length,
                            "tags": chat.meta.get("tags", []),
                            "last_message_at": message_list[-1].get("timestamp", None),
                            "updated_at": chat.updated_at,
                            "created_at": chat.created_at,
                        }
                    )
                except Exception as e:
                    pass

        return ChatUsageStatsListResponse(items=chat_stats, total=total)

    except Exception as e:
        log.exception(e)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=ERROR_MESSAGES.DEFAULT()
        )


@router.delete("/", response_model=bool | list[str])
def delete_all_user_chats(
    request: Request,
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
    include_deleted_ids: bool = False,
):

    if user.role == "user" and not has_permission(
        user.id, "chat.delete", request.app.state.config.USER_PERMISSIONS
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=ERROR_MESSAGES.ACCESS_PROHIBITED,
        )

    deleted_ids = Chats.delete_chats_by_user_id_result(user.id, db=db)
    if deleted_ids is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=ERROR_MESSAGES.DEFAULT("Failed to delete chats"),
        )
    return deleted_ids if include_deleted_ids else True


############################
# GetUserChatList
############################


@router.get("/list/user/{user_id}", response_model=list[ChatTitleIdResponse])
def get_user_chat_list_by_user_id(
    user_id: str,
    response: Response,
    page: int = Query(1, ge=1),
    query: Optional[str] = None,
    order_by: Optional[str] = None,
    direction: Optional[str] = None,
    user=Depends(get_admin_user),
    db: Session = Depends(get_session),
):
    if not ENABLE_ADMIN_CHAT_ACCESS:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=ERROR_MESSAGES.ACCESS_PROHIBITED,
        )

    limit = 60
    skip = (page - 1) * limit

    filter = {}
    if query:
        filter["query"] = query
    if order_by:
        filter["order_by"] = order_by
    if direction:
        filter["direction"] = direction

    response.headers["Cache-Control"] = "no-store"
    try:
        return Chats.get_chat_list_by_user_id(
            user_id, include_archived=True, filter=filter, skip=skip, limit=limit, db=db,
            title_only=True,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


class ChatStatesForm(BaseModel):
    chat_ids: list[str] = Field(max_length=256)


@router.post("/states")
async def get_owned_chat_states(
    request: Request, response: Response, form_data: ChatStatesForm,
    user=Depends(get_verified_user),
):
    from open_webui.tasks import get_active_chat_ids

    chats = await asyncio.to_thread(
        Chats.get_chat_titles_by_ids_and_user_id, list(dict.fromkeys(form_data.chat_ids)), str(user.id)
    )
    active = set(await get_active_chat_ids(request.app.state.redis, [chat.id for chat in chats]))
    response.headers["Cache-Control"] = "no-store"
    return {"chats": [{**chat.model_dump(), "active": chat.id in active} for chat in chats]}


def _admin_chat_context(chat_id: str):
    from open_webui.models.agents import Agents

    if not ENABLE_ADMIN_CHAT_ACCESS:
        raise HTTPException(status_code=403, detail=ERROR_MESSAGES.ACCESS_PROHIBITED)
    owner_id = Chats.get_chat_owner_id(chat_id)
    chat = Chats.get_chat_metadata_by_id_and_user_id(chat_id, owner_id) if owner_id else None
    if chat is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    session = Agents.get_session_by_chat(chat_id, owner_id)
    return chat, session


def _owned_chat_context(chat_id: str, user_id: str):
    from open_webui.models.agents import Agents

    chat = Chats.get_chat_metadata_by_id_and_user_id(chat_id, user_id)
    if chat is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return chat, Agents.get_session_by_chat(chat_id, user_id)


def _conversation_history_target(chat, session):
    from open_webui.routers.dsh_web import DshProxyTarget

    native_id = getattr(session, "harness_session_id", None)
    if not native_id:
        raise HTTPException(status_code=409, detail="Conversation history binding is unavailable")
    worker = select_harness_worker(native_id, assigned_worker=assigned_harness_worker(session.context_state))
    if not worker:
        raise HTTPException(status_code=503, detail="Conversation history is unavailable")
    return DshProxyTarget(
        base_url=f"{worker}/agent", headers=harness_worker_headers(),
        connection={}, policy_id="shared-dsh", context_id=chat.id, direct=False,
    )


async def _conversation_history_rpc(chat, session, method: str, params: dict):
    from open_webui.routers.dsh_web import _target_rpc

    target = _conversation_history_target(chat, session)
    try:
        return await asyncio.wait_for(_target_rpc(
            target, method, {**params, "sessionId": session.harness_session_id},
            rpc_id=f"history-read:{uuid.uuid4().hex}",
        ), timeout=15)
    except (aiohttp.ClientError, asyncio.TimeoutError, RuntimeError) as error:
        log.warning("Could not read conversation %s: %s", chat.id, error)
        raise HTTPException(status_code=503, detail="Conversation history is unavailable") from error


async def _conversation_snapshot(
    chat, session, before_seq: int | None, *, attachment_base_url: str
):
    from open_webui.routers.dsh_history import _active_messages
    from open_webui.utils.conversation_snapshot import native_conversation_messages

    if _is_dsh_native_chat(chat) or getattr(session, "harness_session_id", None):
        params = {"maxMessages": 30}
        if before_seq is not None:
            params["beforeSeq"] = before_seq
        history = await _conversation_history_rpc(chat, session, "session.history", params)
        events = history["events"]
        messages = await asyncio.to_thread(
            native_conversation_messages, chat.id, events, attachment_base_url=attachment_base_url
        )
        first_seq = min((entry["event"]["seq"] for entry in events), default=0)
        next_cursor = first_seq if history["hasMore"] and first_seq > 0 else None
    else:
        try:
            saved = await asyncio.to_thread(Chats.get_chat_by_id_and_user_id, chat.id, chat.user_id,
                max_payload_chars=8 * 1024 * 1024)
        except ValueError as error:
            raise HTTPException(status_code=413, detail="Conversation is too large to preview") from error
        if saved is None:
            raise HTTPException(status_code=404, detail="Conversation not found")
        branch = _active_messages(saved.chat)
        end = len(branch) if before_seq is None else min(before_seq, len(branch))
        start = max(0, end - 30)
        messages = branch[start:end]
        next_cursor = start or None
    return {
        "id": chat.id, "title": chat.title, "created_at": chat.created_at,
        "updated_at": chat.updated_at, "messages": messages, "next_cursor": next_cursor,
    }


async def _conversation_image_reference(chat, session, attachment_id: str) -> dict:
    """Resolve an image reference from this conversation before reading it."""
    before_seq = None
    while True:
        params = {"maxMessages": 500}
        if before_seq is not None:
            params["beforeSeq"] = before_seq
        history = await _conversation_history_rpc(chat, session, "session.history", params)
        events = history.get("events", [])
        sequences = []
        reference = None
        for entry in events:
            event = entry.get("event") if isinstance(entry, dict) else None
            if not isinstance(event, dict):
                continue
            if type(event.get("seq")) is int:
                sequences.append(event["seq"])
            pending = [event.get("data")]
            while pending:
                part = pending.pop()
                if isinstance(part, dict):
                    image = part.get("attachment") if part.get("type") == "image" else None
                    if isinstance(image, dict) and image.get("attachmentId") == attachment_id:
                        reference = image
                        break
                    pending.extend(value for value in part.values() if isinstance(value, (dict, list)))
                elif isinstance(part, list):
                    pending.extend(part)
            if reference is not None:
                break
        if reference is not None:
            return reference
        if not history.get("hasMore") or not sequences:
            break
        next_before = min(sequences)
        if before_seq is not None and next_before >= before_seq:
            break
        before_seq = next_before
    raise HTTPException(status_code=404, detail="Image not found in this conversation")


async def _conversation_attachment_data(chat, session, attachment_id: str) -> dict:
    reference = await _conversation_image_reference(chat, session, attachment_id)
    return await _conversation_history_rpc(
        chat, session, "session.attachment", {"attachment": reference}
    )


async def _conversation_attachment(chat, session, attachment_id: str):
    result = await _conversation_attachment_data(chat, session, attachment_id)
    media_type = result["attachment"]["mediaType"]
    if media_type not in {"image/png", "image/jpeg", "image/webp", "image/gif"}:
        raise HTTPException(status_code=415, detail="Unsupported image type")
    return Response(
        content=base64.b64decode(result["data"], validate=True), media_type=media_type,
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/admin/{id}")
async def get_admin_chat(
    id: str, response: Response, before_seq: Optional[int] = Query(None, ge=0),
    native: bool = False,
    user=Depends(get_admin_user),
):
    chat, session = await asyncio.to_thread(_admin_chat_context, id)
    response.headers["Cache-Control"] = "no-store"
    if native and (_is_dsh_native_chat(chat) or getattr(session, "harness_session_id", None)):
        _conversation_history_target(chat, session)
        return {
            "id": chat.id, "title": chat.title, "created_at": chat.created_at,
            "updated_at": chat.updated_at, "messages": [], "next_cursor": None,
            "native_surface": f"/api/v1/chats/admin/{quote(id, safe='')}/dsh/",
        }
    return await _conversation_snapshot(
        chat, session, before_seq,
        attachment_base_url=f"/api/v1/chats/admin/{quote(id, safe='')}/attachments",
    )


@router.api_route("/admin/{id}/dsh/", methods=["GET"])
@router.api_route("/admin/{id}/dsh/{path:path}", methods=["GET", "POST"])
async def get_admin_native_chat(
    id: str, request: Request, path: str = "", user=Depends(get_admin_user),
):
    from open_webui.utils.admin_chat_inspection import inspection_http

    chat, session = await asyncio.to_thread(_admin_chat_context, id)
    return await inspection_http(request, chat, session, user, path)


@router.websocket("/admin/{id}/dsh/{path:path}")
async def get_admin_native_chat_events(websocket: WebSocket, id: str, path: str):
    from open_webui.routers.dsh_web import _websocket_user
    from open_webui.utils.admin_chat_inspection import inspection_context, inspection_events

    user = await _websocket_user(websocket)
    if user is None or user.role != "admin":
        await websocket.close(code=4403, reason="Administrator access required")
        return
    try:
        chat, session = await asyncio.to_thread(_admin_chat_context, id)
        target = _conversation_history_target(chat, session)
    except HTTPException as error:
        await websocket.close(code=4404 if error.status_code == 404 else 4403, reason=str(error.detail))
        return
    await inspection_events(websocket, target, session.harness_session_id, path,
        context=inspection_context(chat, session), user=user, authorize=lambda: _admin_chat_context(id))


@router.get("/admin/{id}/attachments/{attachment_id:path}")
async def get_admin_chat_attachment(id: str, attachment_id: str, user=Depends(get_admin_user)):
    chat, session = await asyncio.to_thread(_admin_chat_context, id)
    return await _conversation_attachment(chat, session, attachment_id)


@router.get("/{id}/preview")
async def get_owned_chat_preview(
    id: str, response: Response, before_seq: Optional[int] = Query(None, ge=0),
    native: bool = False,
    user=Depends(get_verified_user),
):
    chat, session = await asyncio.to_thread(_owned_chat_context, id, str(user.id))
    response.headers["Cache-Control"] = "no-store"
    if native and (_is_dsh_native_chat(chat) or getattr(session, "harness_session_id", None)):
        from open_webui.utils.admin_chat_inspection import inspection_binding, inspection_context

        context = inspection_context(chat, session)
        if not getattr(context.session, "preview_only", False):
            _conversation_history_target(chat, session)
        return {
            "id": chat.id, "title": chat.title, "created_at": chat.created_at,
            "updated_at": chat.updated_at, "messages": [], "next_cursor": None,
            "preview_kind": "native", "native_surface": f"/api/v1/chats/{quote(id, safe='')}/preview/dsh/",
            "native_binding": inspection_binding(context),
        }
    snapshot = await _conversation_snapshot(
        chat, session, before_seq,
        attachment_base_url=f"/api/v1/chats/{quote(id, safe='')}/preview/attachments",
    )
    return {**snapshot, "preview_kind": "legacy" if not (_is_dsh_native_chat(chat) or getattr(session, "harness_session_id", None)) else "snapshot"}


async def _complete_conversation_messages(chat, session, request: Request, *, include_file_references=False):
    """Reuse the bounded native download reader for explicit snapshots only."""
    from open_webui.routers.dsh_history import history_events
    from open_webui.utils.conversation_snapshot import native_conversation_messages

    if _is_dsh_native_chat(chat) or getattr(session, "harness_session_id", None):
        pages = []
        before_seq = None
        total_bytes = 0
        started = time.monotonic()
        while True:
            remaining = 60 - (time.monotonic() - started)
            if len(pages) >= 200 or remaining <= 0:
                raise HTTPException(status_code=413, detail="Conversation is too large to download")
            if await request.is_disconnected():
                raise HTTPException(status_code=499, detail="Download cancelled")
            params = {"maxMessages": 100}
            if before_seq is not None:
                params["beforeSeq"] = before_seq
            try:
                history = await asyncio.wait_for(
                    _conversation_history_rpc(chat, session, "session.history", params),
                    timeout=remaining,
                )
            except asyncio.TimeoutError as error:
                raise HTTPException(status_code=413, detail="Conversation is too large to download") from error
            events = history["events"]
            total_bytes += len(json.dumps(events, ensure_ascii=True).encode("utf-8"))
            if total_bytes > 32 * 1024 * 1024:
                raise HTTPException(status_code=413, detail="Conversation is too large to download")
            pages.append(events)
            if not history["hasMore"]:
                break
            first_seq = min((entry["event"]["seq"] for entry in events), default=-1)
            if first_seq < 0 or (before_seq is not None and first_seq >= before_seq):
                raise HTTPException(status_code=503, detail="Conversation history could not be fully read")
            before_seq = first_seq
        # Resolve edits, retries and tool results once across all page boundaries.
        entries = [entry for page in reversed(pages) for entry in page]
    else:
        saved = await asyncio.to_thread(Chats.get_chat_by_id_and_user_id, chat.id, chat.user_id)
        if saved is None:
            raise HTTPException(status_code=404, detail="Conversation not found")
        if len(json.dumps(saved.chat, ensure_ascii=True).encode("utf-8")) > 32 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Conversation is too large to download")
        events = await asyncio.to_thread(history_events, saved, "history")
        entries = [{"event": event} for event in events]
    messages = await asyncio.to_thread(
        native_conversation_messages, chat.id, entries,
        attachment_base_url=f"/api/v1/chats/{quote(chat.id, safe='')}/preview/attachments",
        include_file_references=include_file_references,
    )
    return messages


@router.get("/{id}/export")
async def get_owned_chat_export(id: str, request: Request, response: Response, user=Depends(get_verified_user)):
    """Read a complete, user-facing conversation on demand without starting an agent."""
    if user.role != "admin" and not has_permission(
        user.id, "chat.export", request.app.state.config.USER_PERMISSIONS
    ):
        raise HTTPException(status_code=403, detail=ERROR_MESSAGES.ACCESS_PROHIBITED)
    chat, session = await asyncio.to_thread(_owned_chat_context, id, str(user.id))
    response.headers["Cache-Control"] = "private, no-store"
    messages = await _complete_conversation_messages(chat, session, request)
    return {"title": chat.title, "messages": messages}


@router.api_route("/{id}/preview/dsh/", methods=["GET"])
@router.api_route("/{id}/preview/dsh/{path:path}", methods=["GET", "POST"])
async def get_owned_native_chat_preview(
    id: str, request: Request, path: str = "", user=Depends(get_verified_user),
):
    from open_webui.utils.admin_chat_inspection import inspection_http

    chat, session = await asyncio.to_thread(_owned_chat_context, id, str(user.id))
    return await inspection_http(
        request, chat, session, user, path,
        base_path=f"/api/v1/chats/{quote(id, safe='')}/preview/dsh",
    )


@router.websocket("/{id}/preview/dsh/{path:path}")
async def get_owned_native_chat_preview_events(websocket: WebSocket, id: str, path: str):
    from open_webui.routers.dsh_web import _websocket_user
    from open_webui.utils.admin_chat_inspection import inspection_context, inspection_events

    user = await _websocket_user(websocket)
    if user is None or user.role not in {"user", "admin"}:
        await websocket.close(code=4403, reason="User access required")
        return
    try:
        chat, session = await asyncio.to_thread(_owned_chat_context, id, str(user.id))
        context = inspection_context(chat, session)
        target = None if getattr(context.session, "preview_only", False) else _conversation_history_target(chat, session)
    except HTTPException as error:
        await websocket.close(code=4404 if error.status_code == 404 else 4403, reason=str(error.detail))
        return
    await inspection_events(websocket, target, context.harness_session_id, path,
        context=context, user=user, authorize=lambda: _owned_chat_context(id, str(user.id)))


@router.get("/{id}/preview/attachments/{attachment_id:path}")
async def get_owned_chat_preview_attachment(
    id: str, attachment_id: str, user=Depends(get_verified_user),
):
    chat, session = await asyncio.to_thread(_owned_chat_context, id, str(user.id))
    return await _conversation_attachment(chat, session, attachment_id)


############################
# CreateNewChat
############################


@router.post("/new", response_model=Optional[ChatResponse])
async def create_new_chat(
    form_data: ChatForm,
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    try:
        await _verify_project_access(form_data.project_id, user.id, db)
        chat = Chats.insert_new_chat(
            user.id,
            form_data.model_copy(
                update={"chat": _normalize_chat_payload(form_data.chat)}
            ),
            db=db,
        )
        if chat:
            await _sync_chat_project_session(chat.id, user.id, chat.project_id, db)
        return ChatResponse(**chat.model_dump())
    except HTTPException:
        raise
    except Exception as e:
        log.exception(e)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=ERROR_MESSAGES.DEFAULT()
        )


############################
# ImportChats
############################


@router.post("/import", response_model=list[ChatResponse])
async def import_chats(
    form_data: ChatsImportForm,
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    try:
        # Imported chats may carry a WanglabAI project id. Resolve it against
        # the importing user before writing any row; otherwise a crafted
        # import could attach a chat to another tenant's project.
        for item in form_data.chats:
            await _verify_project_access(item.project_id, user.id, db)
        chats = Chats.import_chats(
            user.id,
            [
                item.model_copy(
                    update={"chat": _normalize_chat_payload(item.chat)}
                )
                for item in form_data.chats
            ],
            db=db,
        )
        Tags.ensure_tags_exist(
            list({tag_id for chat in chats for tag_id in (chat.meta or {}).get("tags", [])}),
            user.id,
            db=db,
        )
        return chats
    except HTTPException:
        raise
    except Exception as e:
        log.exception(e)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=ERROR_MESSAGES.DEFAULT()
        )


############################
# GetChats
############################


async def _search_harness_chats(
    user_id: str, query: str, *, archived: bool | None = False,
    workspace_path: str | None = None,
    sessions: list[dict] | None = None,
    partial: set[str] | None = None,
    semaphore: asyncio.Semaphore | None = None,
) -> dict[str, str]:
    from open_webui.routers.dsh_web import DshProxyTarget, _target_rpc
    from pathlib import PurePosixPath

    if sessions is None:
        sessions = await asyncio.to_thread(Chats.get_harness_search_sessions, user_id, archived=archived)
    semaphore = semaphore or asyncio.Semaphore(4)
    groups: dict[tuple[str, str], dict[str, str]] = {}
    for session in sessions:
        session_query = query
        if workspace_path is not None:
            root = (session["context_state"] or {}).get("workspace_root")
            if not root or not PurePosixPath(workspace_path).is_relative_to(root):
                continue
            session_query = str(PurePosixPath(workspace_path).relative_to(root))
        try:
            worker = select_harness_worker(
                session["session_id"],
                assigned_worker=assigned_harness_worker(session["context_state"]),
            )
        except HarnessPoolConfigurationError:
            if partial is None:
                raise
            partial.add("unassigned")
            continue
        if worker:
            groups.setdefault((worker, session_query), {})[session["session_id"]] = session["chat_id"]
        elif partial is not None:
            partial.add("unassigned")

    async def search_worker(worker: str, search: str, owned: dict[str, str]) -> dict[str, str]:
        remaining = dict(owned)
        found = {}
        try:
            while remaining:
                if partial is not None and worker in partial:
                    break
                async with semaphore:
                    if partial is not None and worker in partial:
                        break
                    result = await _target_rpc(
                        DshProxyTarget(
                            base_url=f"{worker}/agent", headers=harness_worker_headers(),
                            connection={}, policy_id="shared-dsh", context_id="search", direct=False,
                        ),
                        "session.search", {"query": search, "sessionIds": list(remaining)},
                        rpc_id=f"wangh-search:{uuid.uuid4().hex}",
                    )
                accepted = {
                    item["sessionId"]: item["snippet"] for item in result.get("items", [])
                    if item.get("sessionId") in remaining and isinstance(item.get("snippet"), str)
                }
                for session_id, snippet in accepted.items():
                    found[remaining.pop(session_id)] = snippet
                if not result.get("hasMore"):
                    break
                if not accepted:
                    raise RuntimeError("Session search did not advance")
                # The native API caps each response at 20 and has no cursor.
                # Excluding accepted identities retrieves the next disjoint page.
        except Exception:
            if partial is None:
                raise
            partial.add(worker)
            log.warning("Native conversation search incomplete", exc_info=True)
        return found

    batches = []
    for (worker, search), owned in groups.items():
        items = list(owned.items())
        batches.extend(search_worker(worker, search, dict(items[start:start + 256])) for start in range(0, len(items), 256))
    tasks = [asyncio.create_task(batch) for batch in batches]
    try:
        matches = await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    return {chat_id: snippet for result in matches for chat_id, snippet in result.items()}


async def _await_search_request(request: Request, search):
    task = asyncio.create_task(search)
    try:
        while not task.done():
            await asyncio.wait({task}, timeout=0.1)
            if not task.done() and await request.is_disconnected():
                raise HTTPException(status_code=499, detail="Search cancelled")
        return await task
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


class ChatSearchResponse(ChatTitleIdResponse):
    snippet: Optional[str] = None


@router.get("/search", response_model=list[ChatSearchResponse])
async def search_user_chats(
    request: Request,
    response: Response,
    text: str = Query(max_length=500),
    page: int = Query(default=1, ge=1),
    search_id: str | None = Query(default=None, pattern="^[a-f0-9]{32}$"),
    user=Depends(get_verified_user),
    local_only: bool = False,
):
    limit = 60
    skip = (page - 1) * limit
    parsed = parse_chat_search(text)
    if any(len(term) > 500 for term in parsed.terms):
        raise HTTPException(status_code=400, detail="Search term is too long")
    redis = getattr(request.app.state, "redis", None)
    response.headers["Cache-Control"] = "no-store"

    async def search():
        nonlocal search_id, skip
        partial: set[str] = set()
        snippets = {}
        if local_only or not parsed.terms:
            rows = await asyncio.to_thread(
                Chats.get_chats_by_user_id_and_search_text, user.id, text, skip=skip, limit=limit + 1,
            )
            has_more = len(rows) > limit
            rows = rows[:limit]
            search_id = None
        else:
            snapshot = await load_search_snapshot(redis, str(user.id), search_id, text) if search_id and page > 1 else None
            if snapshot is None:
                if search_id and page > 1:
                    skip = 0
                    response.headers["X-Search-Reset"] = "true"
                sessions = await asyncio.to_thread(
                    Chats.get_harness_search_sessions, str(user.id), search_text=text,
                    archived=parsed.flag("archived:", False),
                )
                semaphore = asyncio.Semaphore(4)
                results = await asyncio.gather(*(
                    _search_harness_chats(str(user.id), term, sessions=sessions, partial=partial, semaphore=semaphore)
                    for term in parsed.terms
                )) if sessions else [{} for _ in parsed.terms]
                matches = dict(zip(parsed.terms, results))
                snippets = {chat_id: snippet for hits in reversed(results) for chat_id, snippet in hits.items()}
                ids = await asyncio.to_thread(
                    Chats.get_chats_by_user_id_and_search_text, user.id, text, limit=None, ids_only=True,
                    matched_term_ids={term: list(hits) for term, hits in matches.items()},
                    matched_phrase_ids=[chat_id for chat_id, snippet in snippets.items() if parsed.phrase.lower() in snippet.lower()],
                )
                snapshot = {"ids": ids, "snippets": snippets}
                search_id = await save_search_snapshot(redis, str(user.id), text, snapshot) if not partial else None
            ids = snapshot["ids"]
            snippets = dict(snapshot["snippets"])
            has_more = skip + limit < len(ids)
            # Recheck ownership and current filters without changing snapshot offsets.
            rows = await asyncio.to_thread(Chats.get_search_result_page, user.id, text, ids[skip:skip + limit])
        response.headers["X-Search-Partial"] = str(bool(partial)).lower()
        response.headers["X-Has-More"] = str(has_more).lower()
        if search_id:
            response.headers["X-Search-Id"] = search_id
        for chat in rows:
            if chat.id not in snippets:
                snippets[chat.id] = chat_search_snippet(getattr(chat, "chat", {}) or {}, parsed)
        missing = [chat.id for chat in rows if not snippets.get(chat.id)]
        contents = await asyncio.to_thread(Chats.get_search_message_contents, user.id, missing, text)
        for chat_id, content in contents.items():
            snippets[chat_id] = chat_search_snippet({"messages": [{"content": content}]}, parsed)
        return [ChatSearchResponse(
            id=chat.id, title=chat.title, created_at=chat.created_at, updated_at=chat.updated_at,
            snippet=snippets.get(chat.id),
        ) for chat in rows]

    return await _await_search_request(request, search())


############################
# GetChatsByFolderId
############################


@router.get("/folder/{folder_id}", response_model=list[ChatResponse])
async def get_chats_by_folder_id(
    folder_id: str, user=Depends(get_verified_user), db: Session = Depends(get_session)
):
    return [
        ChatResponse(**chat.model_dump())
        for chat in Chats.get_chats_by_folder_ids_and_user_id(
            [folder_id], user.id, db=db
        )
    ]


@router.get("/folder/{folder_id}/list")
async def get_chat_list_by_folder_id(
    folder_id: str,
    response: Response,
    page: Optional[int] = 1,
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    try:
        limit = 10
        skip = (max(page or 1, 1) - 1) * limit

        chats = Chats.get_chats_by_folder_id_and_user_id(
            folder_id, user.id, skip=skip, limit=limit + 1, db=db
        )
        response.headers["X-Has-More"] = "true" if len(chats) > limit else "false"

        return [
            {
                "title": chat.title,
                "id": chat.id,
                "created_at": chat.created_at,
                "updated_at": chat.updated_at,
            }
            for chat in chats[:limit]
        ]

    except Exception as e:
        log.exception(e)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=ERROR_MESSAGES.DEFAULT()
        )


############################
# GetPinnedChats
############################


@router.get("/pinned", response_model=list[ChatTitleIdResponse])
async def get_user_pinned_chats(
    user=Depends(get_verified_user), db: Session = Depends(get_session)
):
    return Chats.get_pinned_chats_by_user_id(user.id, db=db)


############################
# GetChats
############################


@router.get("/all", response_model=list[ChatResponse])
async def get_user_chats(
    user=Depends(get_verified_user), db: Session = Depends(get_session)
):
    result = Chats.get_chats_by_user_id(user.id, db=db)
    return [ChatResponse(**chat.model_dump()) for chat in result.items]


############################
# GetArchivedChats
############################


@router.get("/all/archived", response_model=list[ChatResponse])
async def get_user_archived_chats(
    user=Depends(get_verified_user), db: Session = Depends(get_session)
):
    return [
        ChatResponse(**chat.model_dump())
        for chat in Chats.get_archived_chats_by_user_id(user.id, db=db)
    ]


############################
# GetAllTags
############################


@router.get("/all/tags", response_model=list[TagModel])
async def get_all_user_tags(
    user=Depends(get_verified_user), db: Session = Depends(get_session)
):
    try:
        tags = Tags.get_tags_by_user_id(user.id, db=db)
        return tags
    except Exception as e:
        log.exception(e)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=ERROR_MESSAGES.DEFAULT()
        )


############################
# GetAllChatsInDB
############################


@router.get("/all/db", response_model=list[ChatResponse])
async def get_all_user_chats_in_db(
    user=Depends(get_admin_user), db: Session = Depends(get_session)
):
    if not ENABLE_ADMIN_EXPORT:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=ERROR_MESSAGES.ACCESS_PROHIBITED,
        )
    return [
        ChatResponse(
            **_chat_response_payload(
                chat,
                user_id=getattr(chat, "user_id", None),
                db=db,
            )
        )
        for chat in Chats.get_chats(db=db)
    ]


############################
# GetArchivedChats
############################


@router.get("/archived", response_model=list[ChatTitleIdResponse])
async def get_archived_session_user_chat_list(
    page: Optional[int] = None,
    query: Optional[str] = None,
    order_by: Optional[str] = None,
    direction: Optional[str] = None,
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    if page is None:
        page = 1

    limit = 60
    skip = (page - 1) * limit

    filter = {}
    if query:
        filter["query"] = query
    if order_by:
        filter["order_by"] = order_by
    if direction:
        filter["direction"] = direction

    return Chats.get_archived_chat_list_by_user_id(
        user.id,
        filter=filter,
        skip=skip,
        limit=limit,
        db=db,
    )


############################
# GetArchivedChatsCount
############################


@router.get("/archived/count", response_model=int)
async def get_archived_session_user_chat_count(
    user=Depends(get_verified_user), db: Session = Depends(get_session)
):
    return Chats.count_archived_chats_by_user_id(user.id, db=db)


############################
# ArchiveAllChats
############################


@router.post("/archive/all", response_model=bool)
async def archive_all_chats(
    user=Depends(get_verified_user), db: Session = Depends(get_session)
):
    return Chats.archive_all_chats_by_user_id(user.id, db=db)


############################
# UnarchiveAllChats
############################


@router.post("/unarchive/all", response_model=bool)
async def unarchive_all_chats(
    user=Depends(get_verified_user), db: Session = Depends(get_session)
):
    return Chats.unarchive_all_chats_by_user_id(user.id, db=db)


############################
# UnshareAllChats
############################


@router.delete("/share/all", response_model=bool)
async def unshare_all_chats(
    user=Depends(get_verified_user), db: Session = Depends(get_session)
):
    if not Chats.unshare_all_chats_by_user_id(user.id, db=db):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=ERROR_MESSAGES.DEFAULT("Failed to unshare chats"),
        )
    return True


############################
# GetSharedChats
############################


@router.get("/shared", response_model=list[SharedChatResponse])
async def get_shared_session_user_chat_list(
    page: Optional[int] = None,
    query: Optional[str] = None,
    order_by: Optional[str] = None,
    direction: Optional[str] = None,
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    if page is None:
        page = 1

    limit = 60
    skip = (page - 1) * limit

    filter = {}
    if query:
        filter["query"] = query
    if order_by:
        filter["order_by"] = order_by
    if direction:
        filter["direction"] = direction

    return Chats.get_shared_chat_list_by_user_id(
        user.id,
        filter=filter,
        skip=skip,
        limit=limit,
        db=db,
    )


############################
# GetSharedChatById
############################


@router.get("/share/{share_id}", response_model=Optional[ChatResponse])
def get_shared_chat_by_id(
    share_id: str, response: Response, user=Depends(get_verified_user), db: Session = Depends(get_session)
):
    response.headers["Cache-Control"] = "private, no-store"
    if user.role == "pending":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=ERROR_MESSAGES.NOT_FOUND
        )

    if user.role == "user" or (user.role == "admin" and not ENABLE_ADMIN_CHAT_ACCESS):
        chat = Chats.get_chat_by_share_id(share_id, db=db)
    elif user.role == "admin" and ENABLE_ADMIN_CHAT_ACCESS:
        chat = Chats.get_chat_by_id(share_id, db=db)

    if chat:
        _reject_legacy_dsh_operation(
            chat,
            operation="sharing",
            user_id=getattr(chat, "user_id", None),
            db=db,
        )
        return _shared_chat_response(chat)

    else:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=ERROR_MESSAGES.NOT_FOUND
        )


def _shared_chat_response(chat):
    from open_webui.utils.chat_sharing import (
        legacy_workspace_assets,
        legacy_workspace_projection,
        visible_shared_payload,
    )

    value = chat.model_dump()
    snapshot = (value.get("meta") or {}).get("shared_snapshot")
    if snapshot:
        if snapshot.get("version") == 1 and chat.user_id.startswith("shared-"):
            source_id = chat.user_id.removeprefix("shared-")
            owner_id = Chats.get_chat_owner_id(source_id)
            if owner_id:
                source, session = _owned_chat_context(source_id, owner_id)
                if projection := legacy_workspace_projection(chat, source, session):
                    value["chat"] = visible_shared_payload(chat, legacy_workspace_assets(chat, projection))
        value["meta"] = {}
    return ChatResponse(**value)


def _shared_asset_context(share_id: str, asset_key: str):
    from open_webui.utils.chat_sharing import legacy_workspace_assets, legacy_workspace_projection

    shared = Chats.get_shared_chat_metadata_by_share_id(share_id)
    asset = ((shared.meta or {}).get("shared_snapshot", {}).get("assets", {}).get(asset_key)
             if shared is not None else None)
    if not isinstance(asset, dict) or not shared.user_id.startswith("shared-"):
        raise HTTPException(status_code=404, detail=ERROR_MESSAGES.NOT_FOUND)
    source_id = shared.user_id.removeprefix("shared-")
    owner_id = Chats.get_chat_owner_id(source_id)
    if not owner_id:
        raise HTTPException(status_code=404, detail=ERROR_MESSAGES.NOT_FOUND)
    source, session = _owned_chat_context(source_id, owner_id)
    if source.share_id != share_id:
        raise HTTPException(status_code=404, detail=ERROR_MESSAGES.NOT_FOUND)
    if asset.get("owned_copy") is True and asset.get("relative_path"):
        if projection := legacy_workspace_projection(shared, source, session):
            snapshot = Chats.get_chat_by_id_and_user_id(share_id, shared.user_id)
            if snapshot is None or snapshot.meta != shared.meta or asset_key in legacy_workspace_assets(snapshot, projection):
                raise HTTPException(status_code=404, detail=ERROR_MESSAGES.NOT_FOUND)
    return shared, source, session, asset


@router.api_route("/share/{share_id}/assets/{asset_key}", methods=["GET", "HEAD"])
async def get_shared_chat_asset(
    share_id: str, asset_key: str, attachment: bool = False, user=Depends(get_verified_user),
):
    if user.role not in {"user", "admin"}:
        raise HTTPException(status_code=404, detail=ERROR_MESSAGES.NOT_FOUND)
    shared, source, session, asset = await asyncio.to_thread(_shared_asset_context, share_id, asset_key)
    if asset.get("kind") == "native_image":
        response = await _conversation_attachment(source, session, asset["attachment_id"])
        if attachment:
            response.headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(asset.get('name') or 'image', safe='')}"
        return response
    if asset.get("kind") != "stored_file":
        raise HTTPException(status_code=404, detail=ERROR_MESSAGES.NOT_FOUND)
    from open_webui.storage.provider import Storage
    from open_webui.utils.chat_sharing import shared_file_response, shared_stored_file

    file = await asyncio.to_thread(shared_stored_file, shared, source, asset)
    path = Path(await asyncio.to_thread(Storage.get_file, file.path))
    if not await asyncio.to_thread(path.is_file):
        raise HTTPException(status_code=404, detail=ERROR_MESSAGES.NOT_FOUND)
    return shared_file_response(
        path, asset.get("name") or file.filename, asset.get("media_type"), attachment=attachment,
    )


############################
# GetChatsByTags
############################


class TagForm(BaseModel):
    name: str


class TagFilterForm(TagForm):
    skip: Optional[int] = 0
    limit: Optional[int] = 50


@router.post("/tags", response_model=list[ChatTitleIdResponse])
async def get_user_chat_list_by_tag_name(
    form_data: TagFilterForm,
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    chats = Chats.get_chat_list_by_user_id_and_tag_name(
        user.id, form_data.name, form_data.skip, form_data.limit, db=db
    )
    if len(chats) == 0:
        Tags.delete_tag_by_name_and_user_id(form_data.name, user.id, db=db)

    return chats


############################
# GetChatById
############################


@router.get("/{id}", response_model=Optional[ChatResponse])
async def get_chat_by_id(
    id: str,
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    chat = Chats.get_chat_by_id_and_user_id(id, user.id, db=db)

    if chat:
        return ChatResponse(**_chat_response_payload(chat, user_id=user.id, db=db))

    else:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=ERROR_MESSAGES.NOT_FOUND
        )


############################
# UpdateChatById
############################


@router.post("/{id}", response_model=Optional[ChatResponse])
async def update_chat_by_id(
    id: str,
    form_data: ChatForm,
    request: Request,
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    chat = Chats.get_chat_by_id_and_user_id(id, user.id, db=db)
    if chat:
        _reject_dsh_projection_update(
            chat,
            form_data.chat,
            user_id=user.id,
            db=db,
        )
        await _verify_project_access(form_data.project_id, user.id, db)
        updated_chat = _normalize_chat_payload({**chat.chat, **form_data.chat})
        requested_title = form_data.chat.get("title")
        title_changed = (
            isinstance(requested_title, str)
            and requested_title != str(getattr(chat, "title", ""))
        )
        update_project = "project_id" in form_data.model_fields_set
        chat = Chats.update_chat_by_id(
            id,
            updated_chat,
            project_id=form_data.project_id,
            update_project=update_project,
            sync_messages=(
                "history" in form_data.chat or "messages" in form_data.chat
            ),
            db=db,
        )
        if chat and update_project:
            await _sync_chat_project_session(chat.id, user.id, chat.project_id, db)
        if chat and title_changed:
            event_emitter = get_event_emitter(
                {"user_id": user.id, "chat_id": id, "message_id": ""},
                False,
            )
            if event_emitter:
                await event_emitter({"type": "chat:title", "data": chat.title})
        return ChatResponse(**chat.model_dump())
    else:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=ERROR_MESSAGES.ACCESS_PROHIBITED,
        )


class ChatProjectBindingForm(BaseModel):
    project_id: Optional[int] = None


@router.post("/{id}/project", response_model=Optional[ChatResponse])
async def bind_chat_to_project(
    id: str,
    form_data: ChatProjectBindingForm,
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    """Bind or unbind one owned chat to one owned WanglabAI project.

    This explicit endpoint is used by the project manager. The existing chat
    update endpoint remains compatible with older clients and delegates to
    the same ownership and durable-session synchronization helpers.
    """
    chat = Chats.get_chat_by_id_and_user_id(id, user.id, db=db)
    if chat is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ERROR_MESSAGES.NOT_FOUND,
        )
    await _verify_project_access(form_data.project_id, user.id, db)
    updated = Chats.update_chat_by_id(
        id,
        chat.chat,
        project_id=form_data.project_id,
        update_project=True,
        db=db,
    )
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ERROR_MESSAGES.NOT_FOUND,
        )
    await _sync_chat_project_session(id, user.id, form_data.project_id, db)
    return ChatResponse(**updated.model_dump())


############################
# UpdateChatMessageById
############################
class MessageForm(BaseModel):
    content: str


@router.post("/{id}/messages/{message_id}", response_model=Optional[ChatResponse])
async def update_chat_message_by_id(
    id: str,
    message_id: str,
    form_data: MessageForm,
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    chat = Chats.get_chat_by_id(id, db=db)

    if not chat:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=ERROR_MESSAGES.ACCESS_PROHIBITED,
        )

    # Admins act on another user's chat only with ENABLE_ADMIN_CHAT_ACCESS
    # (OpenWebUI fc9ad7516); the owner path is unchanged.
    if chat.user_id != user.id and not (
        user.role == "admin" and ENABLE_ADMIN_CHAT_ACCESS
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=ERROR_MESSAGES.ACCESS_PROHIBITED,
        )

    _reject_legacy_dsh_operation(
        chat,
        operation="message updates",
        user_id=chat.user_id,
        db=db,
    )

    chat = Chats.upsert_message_to_chat_by_id_and_message_id(
        id,
        message_id,
        {
            "content": form_data.content,
        },
        db=db,
    )

    event_emitter = get_event_emitter(
        {
            "user_id": user.id,
            "chat_id": id,
            "message_id": message_id,
        },
        False,
    )

    if event_emitter:
        await event_emitter(
            {
                "type": "chat:message",
                "data": {
                    "chat_id": id,
                    "message_id": message_id,
                    "content": form_data.content,
                },
            }
        )

    return ChatResponse(**chat.model_dump())


############################
# SendChatMessageEventById
############################
class EventForm(BaseModel):
    type: str
    data: dict


@router.post("/{id}/messages/{message_id}/event", response_model=Optional[bool])
async def send_chat_message_event_by_id(
    id: str,
    message_id: str,
    form_data: EventForm,
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    chat = Chats.get_chat_by_id(id, db=db)

    if not chat:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=ERROR_MESSAGES.ACCESS_PROHIBITED,
        )

    # Admins act on another user's chat only with ENABLE_ADMIN_CHAT_ACCESS
    # (OpenWebUI fc9ad7516); the owner path is unchanged.
    if chat.user_id != user.id and not (
        user.role == "admin" and ENABLE_ADMIN_CHAT_ACCESS
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=ERROR_MESSAGES.ACCESS_PROHIBITED,
        )

    _reject_legacy_dsh_operation(
        chat,
        operation="message events",
        user_id=chat.user_id,
        db=db,
    )

    event_emitter = get_event_emitter(
        {
            "user_id": user.id,
            "chat_id": id,
            "message_id": message_id,
        }
    )

    try:
        if event_emitter:
            await event_emitter(form_data.model_dump())
        else:
            return False
        return True
    except:
        return False


############################
# DeleteChatById
############################


@router.delete("/{id}", response_model=bool)
def delete_chat_by_id(
    request: Request,
    id: str,
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    # Without ENABLE_ADMIN_CHAT_ACCESS an admin takes the owner-only branch.
    if user.role == "admin" and ENABLE_ADMIN_CHAT_ACCESS:
        chat = db.query(Chat.id, Chat.user_id, Chat.meta).filter_by(id=id).first()
        if not chat:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=ERROR_MESSAGES.NOT_FOUND,
            )
        Chats.delete_orphan_tags_for_user(
            (chat.meta or {}).get("tags", []), chat.user_id, threshold=1, db=db
        )

        result = Chats.delete_chat_by_id_result(id, db=db)
        if result == "failed":
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=ERROR_MESSAGES.DEFAULT("Failed to delete chat"),
            )
        if result == "missing":
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=ERROR_MESSAGES.NOT_FOUND)
        return True
    else:
        if not has_permission(
            user.id, "chat.delete", request.app.state.config.USER_PERMISSIONS
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=ERROR_MESSAGES.ACCESS_PROHIBITED,
            )

        chat = db.query(Chat.id, Chat.user_id, Chat.meta).filter_by(id=id, user_id=user.id).first()
        if not chat:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=ERROR_MESSAGES.NOT_FOUND,
            )
        Chats.delete_orphan_tags_for_user(
            (chat.meta or {}).get("tags", []), chat.user_id, threshold=1, db=db
        )

        result = Chats.delete_chat_by_id_and_user_id_result(id, user.id, db=db)
        if result == "failed":
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=ERROR_MESSAGES.DEFAULT("Failed to delete chat"),
            )
        if result == "missing":
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=ERROR_MESSAGES.NOT_FOUND)
        return True


############################
# GetPinnedStatusById
############################


@router.get("/{id}/pinned", response_model=Optional[bool])
async def get_pinned_status_by_id(
    id: str, user=Depends(get_verified_user), db: Session = Depends(get_session)
):
    chat = Chats.get_chat_by_id_and_user_id(id, user.id, db=db)
    if chat:
        return chat.pinned
    else:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=ERROR_MESSAGES.DEFAULT()
        )


############################
# PinChatById
############################


@router.post("/{id}/pin", response_model=Optional[ChatResponse])
async def pin_chat_by_id(
    id: str, user=Depends(get_verified_user), db: Session = Depends(get_session)
):
    chat = Chats.get_chat_by_id_and_user_id(id, user.id, db=db)
    if chat:
        chat = Chats.toggle_chat_pinned_by_id(id, db=db)
        return chat
    else:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=ERROR_MESSAGES.DEFAULT()
        )


############################
# BranchChat
############################


class BranchForm(BaseModel):
    branch_point_message_id: str


@router.post("/{id}/branch", response_model=Optional[ChatResponse])
async def branch_chat_by_id(
    form_data: BranchForm,
    id: str,
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    chat = Chats.get_chat_by_id_and_user_id(id, user.id, db=db)
    if not chat:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=ERROR_MESSAGES.DEFAULT()
        )

    _reject_legacy_dsh_operation(
        chat,
        operation="branching",
        user_id=user.id,
        db=db,
    )

    # A branch inherits the source project's durable DSH context. Keep the
    # binding only while the project is still owned and active.
    await _verify_project_access(chat.project_id, user.id, db)

    branch_point_message_id = form_data.branch_point_message_id.strip()
    if not branch_point_message_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Branch point message is required",
        )

    title = next_branch_title(
        chat.title,
        Chats.get_chat_titles_by_user_id(user.id, db=db),
        source_is_branch=isinstance(chat.chat, dict)
        and bool(chat.chat.get("originalChatId")),
    )

    try:
        branch_chat = _build_branch_chat(
            chat.chat, chat.id, branch_point_message_id, title
        )
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(error)
        ) from error

    imported = Chats.import_chats(
        user.id,
        [
            ChatImportForm(
                chat=branch_chat,
                meta=deepcopy(chat.meta or {}),
                pinned=False,
                folder_id=chat.folder_id,
                project_id=chat.project_id,
            )
        ],
        db=db,
    )
    if not imported:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=ERROR_MESSAGES.DEFAULT(),
        )
    return ChatResponse(**imported[0].model_dump())


############################
# CloneChat
############################


class CloneForm(BaseModel):
    title: Optional[str] = None


@router.post("/{id}/clone", response_model=Optional[ChatResponse])
async def clone_chat_by_id(
    form_data: CloneForm,
    id: str,
    request: Request,
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    chat = Chats.get_chat_by_id_and_user_id(id, user.id, db=db)
    if chat:
        await _verify_project_access(chat.project_id, user.id, db)
        if _is_dsh_native_chat(chat, user_id=user.id, db=db):
            from open_webui.routers import dsh_web
            from open_webui.routers.agent_files import _request_with
            from open_webui.utils.dsh_wire import remote_request
            from open_webui.utils.dsh_wire_compat import DSH_WIRE_HEADER, DSH_WIRE_VERSION

            context = await dsh_web._resolve_scoped_surface_context(request, user, id)
            envelope = remote_request(
                "session.fork", {"sessionId": context.harness_session_id}, str(uuid.uuid4())
            )
            fork_request = _request_with(request, method="POST",
                body=json.dumps(envelope).encode(),
                headers={"Content-Type": "application/json", DSH_WIRE_HEADER: DSH_WIRE_VERSION})
            response = await dsh_web._proxy_http(
                fork_request, f"api/{envelope['method']}", user, context=context
            )
            if response.status_code != 200:
                return response
            result = json.loads(response.body)["result"]
            if not result["ok"]:
                error = result["error"]
                raise HTTPException(
                    409 if error["code"] == "session/fork-unavailable" else 502,
                    error["message"],
                )
            child_id = result["value"]["sessionId"]
            cloned = Chats.get_chat_by_id_and_user_id(child_id, user.id, db=db)
            if cloned is None:
                raise HTTPException(500, "WanglabAI could not save the conversation branch")
            if form_data.title:
                cloned = Chats.update_chat_by_id(child_id, {**cloned.chat, "title": form_data.title}, db=db)
            return ChatResponse(**cloned.model_dump())
        updated_chat = {
            **chat.chat,
            "originalChatId": chat.id,
            "branchPointMessageId": chat.chat["history"]["currentId"],
            "title": form_data.title if form_data.title else f"Clone of {chat.title}",
        }
        updated_chat = _normalize_chat_payload(updated_chat)

        chats = Chats.import_chats(
            user.id,
            [
                ChatImportForm(
                    **{
                        "chat": updated_chat,
                        "meta": chat.meta,
                        "pinned": chat.pinned,
                        "folder_id": chat.folder_id,
                        "project_id": chat.project_id,
                    }
                )
            ],
            db=db,
        )

        if chats:
            chat = chats[0]
            return ChatResponse(**chat.model_dump())
        else:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=ERROR_MESSAGES.DEFAULT(),
            )
    else:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=ERROR_MESSAGES.DEFAULT()
        )


############################
# CloneSharedChatById
############################


@router.post("/{id}/clone/shared", response_model=Optional[ChatResponse])
async def clone_shared_chat_by_id(
    id: str, user=Depends(get_verified_user), db: Session = Depends(get_session),
    request: Request = None,
):

    # Share id first; only an admin with ENABLE_ADMIN_CHAT_ACCESS may clone an
    # arbitrary chat by its id (OpenWebUI fc9ad7516, cde21b9f6).
    chat = Chats.get_chat_by_share_id(id, db=db)
    if chat is None and user.role == "admin" and ENABLE_ADMIN_CHAT_ACCESS:
        chat = Chats.get_chat_by_id(id, db=db)

    if chat:
        _reject_legacy_dsh_operation(
            chat,
            operation="cloning",
            user_id=getattr(chat, "user_id", None),
            db=db,
        )
        folder_id = chat.folder_id if chat.folder_id and Folders.get_folder_by_id_and_user_id(
            chat.folder_id, user.id, db=db
        ) is not None else None
        if chat.user_id.startswith("shared-"):
            from open_webui.utils.chat_sharing import clone_shared_snapshot

            source_id = chat.user_id.removeprefix("shared-")
            owner_id = await asyncio.to_thread(Chats.get_chat_owner_id, source_id)
            if not owner_id:
                raise HTTPException(status_code=404, detail=ERROR_MESSAGES.NOT_FOUND)
            source, session = await asyncio.to_thread(_owned_chat_context, source_id, owner_id)
            if source.share_id != id:
                raise HTTPException(status_code=404, detail=ERROR_MESSAGES.NOT_FOUND)
            cloned = await clone_shared_snapshot(request, user, chat, source, session, folder_id)
            return ChatResponse(**cloned.model_dump())

        updated_chat = {
            **chat.chat,
            "originalChatId": chat.id,
            "branchPointMessageId": chat.chat["history"]["currentId"],
            "title": f"Clone of {chat.title}",
        }
        updated_chat = _normalize_chat_payload(updated_chat)

        chats = Chats.import_chats(
            user.id,
            [
                ChatImportForm(
                    **{
                        "chat": updated_chat,
                        "meta": chat.meta,
                        "pinned": chat.pinned,
                        "folder_id": folder_id,
                    }
                )
            ],
            db=db,
        )

        if chats:
            chat = chats[0]
            return ChatResponse(**chat.model_dump())
        else:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=ERROR_MESSAGES.DEFAULT(),
            )
    else:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=ERROR_MESSAGES.DEFAULT()
        )


############################
# ArchiveChat
############################


@router.post("/{id}/archive", response_model=Optional[ChatResponse])
async def archive_chat_by_id(
    id: str, user=Depends(get_verified_user), db: Session = Depends(get_session)
):
    chat = Chats.get_chat_by_id_and_user_id(id, user.id, db=db)
    if chat:
        chat = Chats.toggle_chat_archive_by_id(id, db=db)

        tag_ids = chat.meta.get("tags", [])
        if chat.archived:
            # Archived chats are excluded from count — clean up orphans
            Chats.delete_orphan_tags_for_user(tag_ids, user.id, db=db)
        else:
            # Unarchived — ensure tag rows exist
            Tags.ensure_tags_exist(tag_ids, user.id, db=db)

        return ChatResponse(**chat.model_dump())
    else:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=ERROR_MESSAGES.DEFAULT()
        )


############################
# ShareChatById
############################


@router.post("/{id}/share", response_model=Optional[ChatResponse])
async def share_chat_by_id(
    request: Request,
    id: str,
    user=Depends(get_verified_user),
):
    if (user.role != "admin") and (
        not has_permission(
            user.id, "chat.share", request.app.state.config.USER_PERMISSIONS
        )
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=ERROR_MESSAGES.ACCESS_PROHIBITED,
        )

    chat, session = await asyncio.to_thread(_owned_chat_context, id, str(user.id))

    from open_webui.utils.chat_sharing import (
        MAX_SHARED_PAYLOAD_BYTES,
        cleanup_shared_snapshot_assets,
        legacy_shared_messages,
        prepare_shared_snapshot,
    )

    native = _is_dsh_native_chat(chat) or bool(getattr(session, "harness_session_id", None))
    share_id = chat.share_id or str(uuid.uuid4())
    metadata = None
    try:
        if native:
            messages = await _complete_conversation_messages(chat, session, request, include_file_references=True)
        else:
            try:
                saved_chat = await asyncio.to_thread(
                    Chats.get_chat_by_id_and_user_id, chat.id, chat.user_id,
                    max_payload_chars=MAX_SHARED_PAYLOAD_BYTES,
                )
            except ValueError as error:
                raise HTTPException(status_code=413, detail="Conversation is too large to share") from error
            if saved_chat is None:
                raise HTTPException(status_code=404, detail="Conversation not found")
            messages = await asyncio.to_thread(legacy_shared_messages, saved_chat.chat)
        payload, metadata = await prepare_shared_snapshot(request, user, chat, session, messages, share_id)
        saved = await asyncio.to_thread(
            Chats.save_shared_chat_snapshot, chat.id, str(user.id), share_id, chat.share_id, payload, metadata,
        )
        if saved is None:
            raise HTTPException(status_code=409, detail="Share changed; please try again")
        shared_chat, replaced_metadata = saved
    except BaseException:
        if metadata is not None:
            await cleanup_shared_snapshot_assets(metadata)
        raise
    await cleanup_shared_snapshot_assets(replaced_metadata)
    return _shared_chat_response(shared_chat)


############################
# DeletedSharedChatById
############################


@router.delete("/{id}/share", response_model=Optional[bool])
def delete_shared_chat_by_id(
    id: str, user=Depends(get_verified_user), db: Session = Depends(get_session)
):
    chat = Chats.get_chat_by_id_and_user_id(id, user.id, db=db)
    if chat:
        result = Chats.delete_shared_chat_by_chat_id(id, db=db)
        if not result:
            return False

        return True
    else:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=ERROR_MESSAGES.ACCESS_PROHIBITED,
        )


############################
# UpdateChatFolderIdById
############################


class ChatFolderIdForm(BaseModel):
    folder_id: Optional[str] = None


class ChatFolderResponse(ChatResponse):
    workspace: Optional[dict] = None


@router.post("/{id}/folder", response_model=Optional[ChatFolderResponse])
async def update_chat_folder_id_by_id(
    id: str,
    form_data: ChatFolderIdForm,
    request: Request,
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    chat = Chats.get_chat_by_id_and_user_id(id, user.id, db=db)
    if chat:
        if form_data.folder_id is not None and Folders.get_folder_by_id_and_user_id(
            form_data.folder_id, user.id, db=db
        ) is None:
            raise HTTPException(status_code=404, detail="Workspace folder not found")
        from open_webui.models.agents import Agents
        from open_webui.models.folders import folder_workspace_bindings
        from open_webui.routers.agent_files import (
            _folder_workspace_scope,
            ensure_shared_folder_workspace,
        )
        from open_webui.utils.agent_workspace import (
            AGENT_CONVERSATION_WORKSPACE_DIRECTORY, AGENT_WORKSPACE_ROOT,
            conversation_execution_root, conversation_workspace_path,
        )
        from open_webui.utils.conversation_file_move import (
            move_chat_files_into_folder, owned_private_root,
        )

        changing = form_data.folder_id != chat.folder_id
        if changing and Agents.has_active_run_for_chat(chat.id, db=db):
            # Files and the working directory must not change under a turn.
            raise HTTPException(status_code=409, detail=(
                "This conversation is still replying. Wait for it to finish or stop it, then move it."))
        session = Agents.get_session_by_chat(chat.id, user.id, db=db)
        source_root = None
        if chat.folder_id is not None:
            # Leaving needs only the old address, not its project: a chat must
            # be able to leave a folder whose project was deleted or whose
            # metadata is unreadable.
            try:
                binding = folder_workspace_bindings(
                    Folders.get_folders_by_user_id(user.id, db=db) or []).get(chat.folder_id)
            except (TypeError, ValueError):
                binding = None
            source_root = binding.root if binding is not None else None
        state = (session.context_state or {}) if session is not None else {}
        private_root = state.get("workspace_private_root")
        replace_private_root = False
        if chat.folder_id is None:
            execution_root = conversation_execution_root(chat.project_id, str(user.id), chat.id, state)
            if PurePosixPath(execution_root).is_relative_to(
                f"{AGENT_WORKSPACE_ROOT}/{AGENT_CONVERSATION_WORKSPACE_DIRECTORY}"
            ):
                private_root = execution_root
        elif form_data.folder_id is None and private_root and session is not None and (
            await asyncio.to_thread(owned_private_root, str(user.id), chat.id, state) is None
        ):
            # Branches made before 0.9 inherited their parent's directory;
            # leaving the folder gives this chat its own, as for any other.
            private_root = conversation_workspace_path(None, str(user.id), chat.id)
            replace_private_root = True
        native_root = private_root or conversation_workspace_path(
            chat.project_id, str(user.id), chat.id, workspace_root=state.get("workspace_root"),
        )
        # Old addresses stay readable for history links. The model merges
        # these with the locked state, so repeated moves only add new roots.
        roots = list(dict.fromkeys([native_root, *([source_root] if source_root else [])]))
        if form_data.folder_id is not None:
            target = await asyncio.to_thread(_folder_workspace_scope, user, form_data.folder_id)
            await ensure_shared_folder_workspace(request, user, target)
            if chat.folder_id is None and session is not None:
                # The chat's own files move with it; on failure nothing else
                # changes and a retry moves only what is still left.
                await move_chat_files_into_folder(request, user, chat_id=chat.id, state=state, target=target)
        chat = Chats.update_chat_folder_id_by_id_and_user_id(
            id, user.id, form_data.folder_id, db=db,
            workspace_roots=roots,
            workspace_private_root=private_root,
            replace_private_root=replace_private_root,
        )
        if chat:
            await _sync_chat_project_session(chat.id, user.id, chat.project_id, db)
            from open_webui.models.agents import Agents
            from open_webui.routers.dsh_web import DshChatContext, _workspace_binding_payload

            session = Agents.get_session_by_chat(chat.id, user.id, db=db)
            workspace = (await asyncio.to_thread(_workspace_binding_payload, user,
                DshChatContext(chat_id=chat.id, chat=chat, session=session)) if session is not None else None)
            return ChatFolderResponse(**chat.model_dump(), workspace=workspace)
        raise HTTPException(status_code=404, detail="Conversation not found")
    else:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=ERROR_MESSAGES.DEFAULT()
        )


############################
# GetChatTagsById
############################


@router.get("/{id}/tags", response_model=list[TagModel])
async def get_chat_tags_by_id(
    id: str, user=Depends(get_verified_user), db: Session = Depends(get_session)
):
    chat = Chats.get_chat_by_id_and_user_id(id, user.id, db=db)
    if chat:
        tags = chat.meta.get("tags", [])
        return Tags.get_tags_by_ids_and_user_id(tags, user.id, db=db)
    else:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=ERROR_MESSAGES.NOT_FOUND
        )


############################
# AddChatTagById
############################


@router.post("/{id}/tags", response_model=list[TagModel])
async def add_tag_by_id_and_tag_name(
    id: str,
    form_data: TagForm,
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    chat = Chats.get_chat_by_id_and_user_id(id, user.id, db=db)
    if chat:
        tags = chat.meta.get("tags", [])
        tag_id = form_data.name.replace(" ", "_").lower()

        if tag_id == "none":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=ERROR_MESSAGES.DEFAULT("Tag name cannot be 'None'"),
            )

        if tag_id not in tags:
            Chats.add_chat_tag_by_id_and_user_id_and_tag_name(
                id, user.id, form_data.name, db=db
            )

        chat = Chats.get_chat_by_id_and_user_id(id, user.id, db=db)
        tags = chat.meta.get("tags", [])
        return Tags.get_tags_by_ids_and_user_id(tags, user.id, db=db)
    else:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=ERROR_MESSAGES.DEFAULT()
        )


############################
# DeleteChatTagById
############################


@router.delete("/{id}/tags", response_model=list[TagModel])
async def delete_tag_by_id_and_tag_name(
    id: str,
    form_data: TagForm,
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    chat = Chats.get_chat_by_id_and_user_id(id, user.id, db=db)
    if chat:
        Chats.delete_tag_by_id_and_user_id_and_tag_name(
            id, user.id, form_data.name, db=db
        )

        if (
            Chats.count_chats_by_tag_name_and_user_id(form_data.name, user.id, db=db)
            == 0
        ):
            Tags.delete_tag_by_name_and_user_id(form_data.name, user.id, db=db)

        chat = Chats.get_chat_by_id_and_user_id(id, user.id, db=db)
        tags = chat.meta.get("tags", [])
        return Tags.get_tags_by_ids_and_user_id(tags, user.id, db=db)
    else:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=ERROR_MESSAGES.NOT_FOUND
        )


############################
# DeleteAllTagsById
############################


@router.delete("/{id}/tags/all", response_model=Optional[bool])
async def delete_all_tags_by_id(
    id: str, user=Depends(get_verified_user), db: Session = Depends(get_session)
):
    chat = Chats.get_chat_by_id_and_user_id(id, user.id, db=db)
    if chat:
        old_tags = chat.meta.get("tags", [])
        Chats.delete_all_tags_by_id_and_user_id(id, user.id, db=db)
        Chats.delete_orphan_tags_for_user(old_tags, user.id, db=db)

        return True
    else:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=ERROR_MESSAGES.NOT_FOUND
        )
