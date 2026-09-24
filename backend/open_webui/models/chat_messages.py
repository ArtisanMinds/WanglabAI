import time
from contextlib import nullcontext
from typing import Any, Optional

from sqlalchemy.orm import Session
from open_webui.internal.db import Base, get_db_context

from pydantic import BaseModel, ConfigDict
from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    ForeignKey,
    Text,
    JSON,
    Index,
)

####################
# ChatMessage DB Schema
####################


class ChatMessage(Base):
    __tablename__ = "chat_message"

    # Identity
    id = Column(Text, primary_key=True)
    chat_id = Column(
        Text, ForeignKey("chat.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id = Column(Text, index=True)

    # Structure
    role = Column(Text, nullable=False)  # user, assistant, system
    parent_id = Column(Text, nullable=True)

    # Content
    content = Column(JSON, nullable=True)  # Can be str or list of blocks
    output = Column(JSON, nullable=True)

    # Model (for assistant messages)
    model_id = Column(Text, nullable=True, index=True)

    # Attachments
    files = Column(JSON, nullable=True)
    sources = Column(JSON, nullable=True)
    embeds = Column(JSON, nullable=True)

    # Status
    done = Column(Boolean, default=True)
    status_history = Column(JSON, nullable=True)
    error = Column(JSON, nullable=True)

    # Usage (tokens, timing, etc.)
    usage = Column(JSON, nullable=True)

    # Timestamps
    created_at = Column(BigInteger, index=True)
    updated_at = Column(BigInteger)

    __table_args__ = (
        Index("chat_message_chat_parent_idx", "chat_id", "parent_id"),
        Index("chat_message_chat_user_idx", "chat_id", "user_id"),
        Index("chat_message_model_created_idx", "model_id", "created_at"),
        Index("chat_message_user_created_idx", "user_id", "created_at"),
    )


####################
# Pydantic Models
####################


class ChatMessageModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    chat_id: str
    user_id: str
    role: str
    parent_id: Optional[str] = None
    content: Optional[Any] = None  # str or list of blocks
    output: Optional[list] = None
    model_id: Optional[str] = None
    files: Optional[list] = None
    sources: Optional[list] = None
    embeds: Optional[list] = None
    done: bool = True
    status_history: Optional[list] = None
    error: Optional[dict | str] = None
    usage: Optional[dict] = None
    created_at: int
    updated_at: int


####################
# Table Operations
####################


class ChatMessageTable:
    @staticmethod
    def _usage(data: dict) -> Optional[dict]:
        usage = data.get("usage")
        if usage:
            return usage
        info = data.get("info")
        return info.get("usage") if isinstance(info, dict) else None

    def _apply_message_data(self, message: ChatMessage, data: dict, now: int) -> None:
        if "role" in data:
            message.role = data["role"]
        if "parent_id" in data or "parentId" in data:
            message.parent_id = data.get("parent_id") or data.get("parentId")
        if "content" in data:
            message.content = data.get("content")
        if "output" in data:
            message.output = data.get("output")
        if "model_id" in data or "model" in data:
            message.model_id = data.get("model_id") or data.get("model")
        if "files" in data:
            message.files = data.get("files")
        if "sources" in data:
            message.sources = data.get("sources")
        if "embeds" in data:
            message.embeds = data.get("embeds")
        if "done" in data:
            message.done = data.get("done", True)
        if "status_history" in data or "statusHistory" in data:
            message.status_history = data.get("status_history") or data.get(
                "statusHistory"
            )
        if "error" in data:
            message.error = data.get("error")
        usage = self._usage(data)
        if usage:
            message.usage = usage
        message.updated_at = now

    def _new_message(
        self,
        composite_id: str,
        chat_id: str,
        user_id: str,
        data: dict,
        now: int,
    ) -> ChatMessage:
        return ChatMessage(
            id=composite_id,
            chat_id=chat_id,
            user_id=user_id,
            role=data.get("role", "user"),
            parent_id=data.get("parent_id") or data.get("parentId"),
            content=data.get("content"),
            output=data.get("output"),
            model_id=data.get("model_id") or data.get("model"),
            files=data.get("files"),
            sources=data.get("sources"),
            embeds=data.get("embeds"),
            done=data.get("done", True),
            status_history=data.get("status_history") or data.get("statusHistory"),
            error=data.get("error"),
            usage=self._usage(data),
            created_at=data.get("timestamp", now),
            updated_at=now,
        )

    def upsert_message(
        self,
        message_id: str,
        chat_id: str,
        user_id: str,
        data: dict,
        db: Optional[Session] = None,
        commit: bool = True,
    ) -> Optional[ChatMessageModel]:
        """Insert or update a chat message."""
        db_context = nullcontext(db) if db is not None else get_db_context()
        with db_context as db:
            now = int(time.time())
            # Use composite ID: {chat_id}-{message_id}
            composite_id = f"{chat_id}-{message_id}"

            existing = db.get(ChatMessage, composite_id)
            if existing:
                self._apply_message_data(existing, data, now)
                if commit:
                    db.commit()
                    db.refresh(existing)
                else:
                    db.flush()
                return ChatMessageModel.model_validate(existing)
            else:
                message = self._new_message(
                    composite_id, chat_id, user_id, data, now
                )
                db.add(message)
                if commit:
                    db.commit()
                    db.refresh(message)
                else:
                    db.flush()
                return ChatMessageModel.model_validate(message)

    def upsert_messages(
        self,
        chat_id: str,
        user_id: str,
        messages: dict[str, dict],
        db: Optional[Session] = None,
        commit: bool = True,
        update_existing_ids: Optional[set[str]] = None,
    ) -> None:
        """Insert missing messages and update only the requested existing rows."""
        writable = {
            message_id: data
            for message_id, data in messages.items()
            if isinstance(data, dict)
            and (data.get("role") or "content" in data)
        }
        if not writable:
            return

        db_context = nullcontext(db) if db is not None else get_db_context()
        with db_context as db:
            now = int(time.time())
            composite_ids = [f"{chat_id}-{message_id}" for message_id in writable]
            existing_ids = {
                row_id
                for (row_id,) in db.query(ChatMessage.id)
                .filter(ChatMessage.id.in_(composite_ids))
                .all()
            }
            requested_updates = (
                existing_ids
                if update_existing_ids is None
                else {
                    f"{chat_id}-{message_id}"
                    for message_id in update_existing_ids
                }
                & existing_ids
            )
            existing = {}
            if requested_updates:
                existing = {
                    row.id: row
                    for row in db.query(ChatMessage)
                    .filter(ChatMessage.id.in_(requested_updates))
                    .all()
                }
            for message_id, data in writable.items():
                composite_id = f"{chat_id}-{message_id}"
                message = existing.get(composite_id)
                if composite_id not in existing_ids:
                    db.add(
                        self._new_message(
                            composite_id, chat_id, user_id, data, now
                        )
                    )
                elif message is not None:
                    self._apply_message_data(message, data, now)

            if commit:
                db.commit()
            else:
                db.flush()

    def get_message_by_id(
        self, id: str, db: Optional[Session] = None
    ) -> Optional[ChatMessageModel]:
        with get_db_context(db) as db:
            message = db.get(ChatMessage, id)
            return ChatMessageModel.model_validate(message) if message else None

    def get_messages_by_chat_id(
        self, chat_id: str, db: Optional[Session] = None
    ) -> list[ChatMessageModel]:
        with get_db_context(db) as db:
            messages = (
                db.query(ChatMessage)
                .filter_by(chat_id=chat_id)
                .order_by(ChatMessage.created_at.asc())
                .all()
            )
            return [ChatMessageModel.model_validate(message) for message in messages]

    def get_messages_by_user_id(
        self,
        user_id: str,
        skip: int = 0,
        limit: int = 50,
        db: Optional[Session] = None,
    ) -> list[ChatMessageModel]:
        with get_db_context(db) as db:
            messages = (
                db.query(ChatMessage)
                .filter_by(user_id=user_id)
                .order_by(ChatMessage.created_at.desc())
                .offset(skip)
                .limit(limit)
                .all()
            )
            return [ChatMessageModel.model_validate(message) for message in messages]

    def get_messages_by_model_id(
        self,
        model_id: str,
        start_date: Optional[int] = None,
        end_date: Optional[int] = None,
        skip: int = 0,
        limit: int = 100,
        db: Optional[Session] = None,
    ) -> list[ChatMessageModel]:
        with get_db_context(db) as db:
            query = db.query(ChatMessage).filter_by(model_id=model_id)
            if start_date:
                query = query.filter(ChatMessage.created_at >= start_date)
            if end_date:
                query = query.filter(ChatMessage.created_at <= end_date)
            messages = (
                query.order_by(ChatMessage.created_at.desc())
                .offset(skip)
                .limit(limit)
                .all()
            )
            return [ChatMessageModel.model_validate(message) for message in messages]

    def delete_messages_by_chat_id(
        self, chat_id: str, db: Optional[Session] = None
    ) -> bool:
        with get_db_context(db) as db:
            db.query(ChatMessage).filter_by(chat_id=chat_id).delete()
            db.commit()
            return True


ChatMessages = ChatMessageTable()
