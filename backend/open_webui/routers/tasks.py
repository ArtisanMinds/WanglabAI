from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from open_webui.config import ENABLE_ADMIN_CHAT_ACCESS
from open_webui.internal.db import get_session
from open_webui.models.chats import Chats
from open_webui.utils.auth import get_verified_user


router = APIRouter()


class ActiveChatsForm(BaseModel):
    chat_ids: list[str]


@router.post("/active/chats")
async def check_active_chats(
    request: Request,
    form_data: ActiveChatsForm,
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    from open_webui.tasks import get_active_chat_ids

    owner_id = None if user.role == "admin" and ENABLE_ADMIN_CHAT_ACCESS else user.id
    accessible_chat_ids = Chats.get_existing_chat_ids(
        form_data.chat_ids,
        user_id=owner_id,
        db=db,
    )
    active = await get_active_chat_ids(
        request.app.state.redis,
        accessible_chat_ids,
    )
    return {"active_chat_ids": active}
