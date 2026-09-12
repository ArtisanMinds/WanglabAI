import asyncio
import json
import logging
import re
import time
import uuid
from copy import deepcopy
from typing import Optional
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
    SharedChatResponse,
)
from open_webui.models.tags import TagModel, Tags
from open_webui.models.folders import Folders
from open_webui.models.projects import ProjectsTable
from open_webui.internal.db import get_session

from open_webui.config import ENABLE_ADMIN_CHAT_ACCESS, ENABLE_ADMIN_EXPORT
from open_webui.constants import ERROR_MESSAGES
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel


from open_webui.utils.auth import get_admin_user, get_verified_user
from open_webui.utils.access_control import has_permission
from open_webui.utils.chat_ownership import has_explicit_dsh_binding
from open_webui.utils.chat_titles import next_branch_title
from open_webui.utils.harness_pool import assigned_harness_worker, select_harness_worker, harness_worker_headers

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
    include_folders: Optional[bool] = False,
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


@router.delete("/", response_model=bool)
def delete_all_user_chats(
    request: Request,
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):

    if user.role == "user" and not has_permission(
        user.id, "chat.delete", request.app.state.config.USER_PERMISSIONS
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=ERROR_MESSAGES.ACCESS_PROHIBITED,
        )

    result = Chats.delete_chats_by_user_id(user.id, db=db)
    return result


############################
# GetUserChatList
############################


@router.get("/list/user/{user_id}", response_model=list[ChatTitleIdResponse])
async def get_user_chat_list_by_user_id(
    user_id: str,
    page: Optional[int] = None,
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

    return Chats.get_chat_list_by_user_id(
        user_id, include_archived=True, filter=filter, skip=skip, limit=limit, db=db
    )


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
) -> dict[str, str]:
    from open_webui.routers.dsh_web import DshProxyTarget, _target_rpc
    from pathlib import PurePosixPath

    sessions = await asyncio.to_thread(Chats.get_harness_search_sessions, user_id, archived=archived)
    groups: dict[tuple[str, str], dict[str, str]] = {}
    for session in sessions:
        session_query = query
        if workspace_path is not None:
            root = (session["context_state"] or {}).get("workspace_root")
            if not root or not PurePosixPath(workspace_path).is_relative_to(root):
                continue
            session_query = str(PurePosixPath(workspace_path).relative_to(root))
        worker = select_harness_worker(
            session["session_id"],
            assigned_worker=assigned_harness_worker(session["context_state"]),
        )
        if worker:
            groups.setdefault((worker, session_query), {})[session["session_id"]] = session["chat_id"]

    async def search_worker(worker: str, search: str, owned: dict[str, str]) -> dict[str, str]:
        result = await _target_rpc(
            DshProxyTarget(
                base_url=f"{worker}/agent", headers=harness_worker_headers(),
                connection={}, policy_id="shared-dsh", context_id="search", direct=False,
            ),
            "session.search", {"query": search, "sessionIds": list(owned)},
            rpc_id=f"wangh-search:{uuid.uuid4().hex}",
        )
        return {
            owned[item["sessionId"]]: item["snippet"]
            for item in result.get("items", [])
            if item.get("sessionId") in owned and isinstance(item.get("snippet"), str)
        }

    matches = await asyncio.gather(*(search_worker(worker, search, owned) for (worker, search), owned in groups.items()))
    return {chat_id: snippet for result in matches for chat_id, snippet in result.items()}


class ChatSearchResponse(ChatTitleIdResponse):
    snippet: Optional[str] = None


@router.get("/search", response_model=list[ChatSearchResponse])
async def search_user_chats(
    text: str,
    page: Optional[int] = None,
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    if page is None:
        page = 1

    limit = 60
    skip = (page - 1) * limit

    query = " ".join(word for word in text.strip().split() if not word.startswith(
        ("tag:", "folder:", "pinned:", "archived:", "shared:")
    ))
    snippets = await _search_harness_chats(
        str(user.id), query, archived="archived:true" in text.split(),
    ) if query else {}

    matching_chats = await asyncio.to_thread(
        Chats.get_chats_by_user_id_and_search_text,
        user.id, text, skip=skip, limit=limit, db=db, matched_chat_ids=list(snippets),
    )
    chat_list = [
        ChatSearchResponse(**chat.model_dump(), snippet=snippets.get(chat.id))
        for chat in matching_chats
    ]

    # Delete tag if no chat is found
    words = text.strip().split(" ")
    if page == 1 and len(words) == 1 and words[0].startswith("tag:"):
        tag_id = words[0].replace("tag:", "")
        if len(chat_list) == 0:
            if Tags.get_tag_by_name_and_user_id(tag_id, user.id, db=db):
                log.debug(f"deleting tag: {tag_id}")
                Tags.delete_tag_by_name_and_user_id(tag_id, user.id, db=db)

    return chat_list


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
async def get_shared_chat_by_id(
    share_id: str, user=Depends(get_verified_user), db: Session = Depends(get_session)
):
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
        return ChatResponse(**chat.model_dump())

    else:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=ERROR_MESSAGES.NOT_FOUND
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

    if chat.user_id != user.id and user.role != "admin":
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

    if chat.user_id != user.id and user.role != "admin":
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
    if user.role == "admin":
        chat = db.query(Chat.id, Chat.user_id, Chat.meta).filter_by(id=id).first()
        if not chat:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=ERROR_MESSAGES.NOT_FOUND,
            )
        Chats.delete_orphan_tags_for_user(
            (chat.meta or {}).get("tags", []), chat.user_id, threshold=1, db=db
        )

        result = Chats.delete_chat_by_id(id, db=db)

        return result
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

        result = Chats.delete_chat_by_id_and_user_id(id, user.id, db=db)
        return result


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
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    chat = Chats.get_chat_by_id_and_user_id(id, user.id, db=db)
    if chat:
        _reject_legacy_dsh_operation(
            chat,
            operation="cloning",
            user_id=user.id,
            db=db,
        )
        await _verify_project_access(chat.project_id, user.id, db)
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
    id: str, user=Depends(get_verified_user), db: Session = Depends(get_session)
):

    if user.role == "admin":
        chat = Chats.get_chat_by_id(id, db=db)
    else:
        chat = Chats.get_chat_by_share_id(id, db=db)

    if chat:
        _reject_legacy_dsh_operation(
            chat,
            operation="cloning",
            user_id=getattr(chat, "user_id", None),
            db=db,
        )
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
                        "folder_id": chat.folder_id,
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
    db: Session = Depends(get_session),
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

    chat = Chats.get_chat_by_id_and_user_id(id, user.id, db=db)

    if chat:
        _reject_legacy_dsh_operation(
            chat,
            operation="sharing",
            user_id=user.id,
            db=db,
        )
        if chat.share_id:
            shared_chat = Chats.update_shared_chat_by_chat_id(chat.id, db=db)
            return ChatResponse(**shared_chat.model_dump())

        shared_chat = Chats.insert_shared_chat_by_chat_id(chat.id, db=db)
        if not shared_chat:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=ERROR_MESSAGES.DEFAULT(),
            )
        return ChatResponse(**shared_chat.model_dump())

    else:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=ERROR_MESSAGES.ACCESS_PROHIBITED,
        )


############################
# DeletedSharedChatById
############################


@router.delete("/{id}/share", response_model=Optional[bool])
async def delete_shared_chat_by_id(
    id: str, user=Depends(get_verified_user), db: Session = Depends(get_session)
):
    chat = Chats.get_chat_by_id_and_user_id(id, user.id, db=db)
    if chat:
        result = Chats.delete_shared_chat_by_chat_id(id, db=db)
        if not result:
            return False

        if chat.share_id:
            return Chats.update_chat_share_id_by_id(id, None, db=db) is not None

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


@router.post("/{id}/folder", response_model=Optional[ChatResponse])
async def update_chat_folder_id_by_id(
    id: str,
    form_data: ChatFolderIdForm,
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    chat = Chats.get_chat_by_id_and_user_id(id, user.id, db=db)
    if chat:
        chat = Chats.update_chat_folder_id_by_id_and_user_id(
            id, user.id, form_data.folder_id, db=db
        )
        if chat:
            await _sync_chat_project_session(chat.id, user.id, chat.project_id, db)
        return ChatResponse(**chat.model_dump())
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
