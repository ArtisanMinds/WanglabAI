"""Per-user memory API (Settings -> Personalization).

Every route acts on ``user.id`` from the session token. Memory ids from the
client are only used together with that owner id, so one account can never
read, edit, rate or delete another account's memory. Admin inspection of a
given account is gated by ``ENABLE_ADMIN_CHAT_ACCESS`` (false in production).
"""

from __future__ import annotations

import asyncio
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from open_webui.models.user_memory import MAX_MEMORY_CHARS, UserMemories, UserMemoryModel
from open_webui.utils.auth import get_admin_user, get_verified_user
from open_webui.utils.user_memory import config as memory_config

router = APIRouter()


class MemoryItem(BaseModel):
    id: str
    kind: str
    content: str
    outcome: Optional[str] = None
    source_chat_id: Optional[str] = None
    source_chat_title: Optional[str] = None
    source_question: Optional[str] = None
    rating: int = 0
    recall_count: int = 0
    last_recalled_at: Optional[int] = None
    last_recalled_chat_id: Optional[str] = None
    created_at: int
    updated_at: int


class MemorySettings(BaseModel):
    available: bool
    enabled: bool
    count: int = 0
    pending: int = 0


class SettingsForm(BaseModel):
    enabled: bool


class ContentForm(BaseModel):
    content: str = Field(min_length=1, max_length=MAX_MEMORY_CHARS)


class RatingForm(BaseModel):
    rating: int = Field(ge=-1, le=1)


class MemoryConfigForm(BaseModel):
    ENABLE_USER_MEMORY: bool
    USER_MEMORY_RECALL_TOP_K: int = Field(default=5, ge=1, le=10)
    USER_MEMORY_RECALL_TOKEN_BUDGET: int = Field(default=1200, ge=200, le=4000)


class MemoryConfigResponse(MemoryConfigForm):
    USER_MEMORY_MODEL: str


def _chat_titles(user_id: str, chat_ids: set[str]) -> dict[str, str]:
    if not chat_ids:
        return {}
    from open_webui.internal.db import get_db
    from open_webui.models.chats import Chat

    with get_db() as db:
        rows = db.query(Chat.id, Chat.title).filter(
            Chat.user_id == str(user_id), Chat.id.in_(list(chat_ids))
        ).all()
    return {str(row.id): row.title or "New Chat" for row in rows}


def _items(user_id: str, memories: list[UserMemoryModel]) -> list[MemoryItem]:
    last_chat: dict[str, str] = {}
    for recall in UserMemories.list_recalls(user_id, limit=500):
        for memory_id in recall.memory_ids:
            last_chat.setdefault(memory_id, recall.chat_id)
    titles = _chat_titles(
        user_id,
        {m.source_chat_id for m in memories if m.source_chat_id} | set(last_chat.values()),
    )
    return [
        MemoryItem(
            id=m.id, kind=m.kind, content=m.content, outcome=m.outcome,
            # A source chat that no longer belongs to this user is not linked.
            source_chat_id=m.source_chat_id if m.source_chat_id in titles else None,
            source_chat_title=titles.get(m.source_chat_id or ""),
            source_question=m.source_question,
            rating=m.rating, recall_count=m.recall_count, last_recalled_at=m.last_recalled_at,
            last_recalled_chat_id=last_chat.get(m.id) if last_chat.get(m.id) in titles else None,
            created_at=m.created_at, updated_at=m.updated_at,
        )
        for m in memories
    ]


def _settings(request: Request, user_id: str) -> MemorySettings:
    available = bool(memory_config.read(request.app.state.config)["ENABLE_USER_MEMORY"])
    return MemorySettings(
        available=available,
        enabled=available and UserMemories.is_enabled(user_id),
        count=len(UserMemories.list_memories(user_id)),
        pending=UserMemories.pending_count(user_id),
    )


@router.get("/settings", response_model=MemorySettings)
async def get_memory_settings(request: Request, user=Depends(get_verified_user)):
    return await asyncio.to_thread(_settings, request, str(user.id))


@router.post("/settings", response_model=MemorySettings)
async def update_memory_settings(request: Request, form: SettingsForm, user=Depends(get_verified_user)):
    if form.enabled and not memory_config.read(request.app.state.config)["ENABLE_USER_MEMORY"]:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Memory is disabled by the administrator")
    await asyncio.to_thread(UserMemories.set_enabled, str(user.id), form.enabled)
    if not form.enabled:
        await asyncio.to_thread(UserMemories.drop_pending_turns, str(user.id))
    return await asyncio.to_thread(_settings, request, str(user.id))


@router.get("/", response_model=list[MemoryItem])
async def list_memories(user=Depends(get_verified_user)):
    user_id = str(user.id)
    return await asyncio.to_thread(lambda: _items(user_id, UserMemories.list_memories(user_id)))


@router.post("/add", response_model=MemoryItem)
async def add_memory(form: ContentForm, user=Depends(get_verified_user)):
    user_id = str(user.id)
    memory = await asyncio.to_thread(UserMemories.add_manual, user_id, form.content)
    if memory is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Memory content is empty")
    return (await asyncio.to_thread(_items, user_id, [memory]))[0]


def _owned_or_404(memory: Optional[UserMemoryModel]) -> UserMemoryModel:
    if memory is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Memory not found")
    return memory


@router.post("/{memory_id}/update", response_model=MemoryItem)
async def update_memory(memory_id: str, form: ContentForm, user=Depends(get_verified_user)):
    user_id = str(user.id)
    memory = _owned_or_404(await asyncio.to_thread(UserMemories.update_content, user_id, memory_id, form.content))
    return (await asyncio.to_thread(_items, user_id, [memory]))[0]


@router.post("/{memory_id}/rate", response_model=MemoryItem)
async def rate_memory(memory_id: str, form: RatingForm, user=Depends(get_verified_user)):
    user_id = str(user.id)
    memory = _owned_or_404(await asyncio.to_thread(UserMemories.rate, user_id, memory_id, form.rating))
    return (await asyncio.to_thread(_items, user_id, [memory]))[0]


@router.delete("/{memory_id}")
async def delete_memory(memory_id: str, user=Depends(get_verified_user)):
    if not await asyncio.to_thread(UserMemories.delete, str(user.id), memory_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Memory not found")
    return {"status": True}


@router.delete("/")
async def clear_memories(user=Depends(get_verified_user)):
    count = await asyncio.to_thread(UserMemories.clear, str(user.id))
    return {"status": True, "deleted": count}


@router.get("/recalls/{chat_id}")
async def list_chat_recalls(chat_id: str, user=Depends(get_verified_user)):
    """Which of this user's memories were injected into prompts of one chat."""
    user_id = str(user.id)

    def load():
        recalls = UserMemories.list_recalls(user_id, chat_id=chat_id, limit=50)
        result = []
        for recall in recalls:
            memories = [m for m in (UserMemories.get_memory(user_id, mid) for mid in recall.memory_ids) if m]
            result.append({
                "request_id": recall.request_id,
                "created_at": recall.created_at,
                "memories": [{"id": m.id, "content": m.content} for m in memories],
            })
        return result

    return await asyncio.to_thread(load)


# --------------------------------------------------------------------- admin
@router.get("/config", response_model=MemoryConfigResponse)
async def get_memory_config(request: Request, user=Depends(get_admin_user)):
    return memory_config.read(request.app.state.config)


@router.post("/config", response_model=MemoryConfigResponse)
async def update_memory_config(request: Request, form: MemoryConfigForm, user=Depends(get_admin_user)):
    return memory_config.write(request.app.state.config, form.model_dump())


@router.get("/admin/users/{user_id}", response_model=list[MemoryItem])
async def admin_list_user_memories(user_id: str, user=Depends(get_admin_user)):
    from open_webui.config import ENABLE_ADMIN_CHAT_ACCESS

    if not ENABLE_ADMIN_CHAT_ACCESS:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Administrator access to user memory is disabled")
    return await asyncio.to_thread(lambda: _items(user_id, UserMemories.list_memories(user_id)))
