import logging
import json
import re
import time
import uuid
from copy import deepcopy
from contextlib import nullcontext
from typing import Optional

from sqlalchemy.orm import Session
from open_webui.internal.db import Base, JSONField, get_db, get_db_context
from open_webui.models.tags import TagModel, Tag, Tags
from open_webui.models.folders import Folders
from open_webui.models.chat_messages import ChatMessage, ChatMessages
from open_webui.models.files import File as FileRecord
from open_webui.models.agents import AgentSession
from open_webui.utils.misc import sanitize_data_for_db, sanitize_text_for_db
from open_webui.utils.chat_ownership import has_explicit_dsh_binding
from open_webui.utils.chat_titles import PLACEHOLDER_CHAT_TITLES, next_branch_title
from open_webui.utils.chat_search import parse_chat_search, literal_like

from pydantic import BaseModel, ConfigDict
from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    ForeignKey,
    String,
    Text,
    JSON,
    Index,
    UniqueConstraint,
)
from sqlalchemy import or_, func, select, and_, case, text, literal_column, false
from sqlalchemy.sql import exists

####################
# Chat DB Schema
####################

log = logging.getLogger(__name__)




def _chat_search_scope(db: Session, user_id: str, parsed, include_archived=False):
    query = db.query(Chat).filter(Chat.user_id == user_id)
    archived = parsed.flag("archived:", None if include_archived else False)
    if archived is not None:
        query = query.filter(Chat.archived == archived)
    pinned = parsed.flag("pinned:")
    if pinned is not None:
        query = query.filter(Chat.pinned == pinned)
    shared = parsed.flag("shared:")
    if shared is not None:
        query = query.filter(Chat.share_id.isnot(None) if shared else Chat.share_id.is_(None))
    folder_names = parsed.values("folder:")
    if folder_names:
        folders = Folders.search_folders_by_names(user_id, folder_names, db)
        query = query.filter(Chat.folder_id.in_([folder.id for folder in folders]))
    tags = parsed.values("tag:")
    if tags:
        dialect = db.bind.dialect.name
        source = (
            "json_each(Chat.meta, '$.tags') AS tag"
            if dialect == "sqlite" else "json_array_elements_text(Chat.meta->'tags') AS tag(value)"
        )
        if "none" in tags:
            query = query.filter(text(f"NOT EXISTS (SELECT 1 FROM {source})"))
        else:
            for index, tag in enumerate(tags):
                query = query.filter(text(
                    f"EXISTS (SELECT 1 FROM {source} WHERE tag.value = :search_tag_{index})"
                ).bindparams(**{f"search_tag_{index}": tag}))
    return query


def _search_message_text_sql(dialect: str, value: str) -> str:
    if dialect == "sqlite":
        return f"""CASE json_type({value})
            WHEN 'text' THEN json_extract({value}, '$')
            WHEN 'array' THEN (SELECT group_concat(part.value->>'text', ' ')
                FROM json_each({value}) AS part WHERE part.type = 'object')
            ELSE NULL END"""
    return f"""CASE json_typeof({value})
        WHEN 'string' THEN {value} #>> '{{}}'
        WHEN 'array' THEN (SELECT string_agg(part->>'text', ' ')
            FROM json_array_elements({value}) AS part WHERE json_typeof(part) = 'object')
        ELSE NULL END"""


def _search_content_sql(dialect: str, key: str) -> str:
    legacy = _search_message_text_sql(dialect, "message.value->'content'")
    normalized = _search_message_text_sql(dialect, "message.content")
    if dialect == "sqlite":
        return f"""(
            EXISTS (SELECT 1 FROM chat_message AS message
                WHERE message.chat_id = Chat.id AND message.user_id = Chat.user_id
                AND LOWER({normalized}) LIKE :{key} ESCAPE '\\')
            OR (NOT EXISTS (SELECT 1 FROM chat_message AS indexed
                    WHERE indexed.chat_id = Chat.id AND indexed.user_id = Chat.user_id)
                AND (EXISTS (SELECT 1 FROM json_each(Chat.chat, '$.messages') AS message
                        WHERE LOWER({legacy}) LIKE :{key} ESCAPE '\\')
                    OR EXISTS (SELECT 1 FROM json_each(Chat.chat, '$.history.messages') AS message
                        WHERE LOWER({legacy}) LIKE :{key} ESCAPE '\\')))
        )"""
    if dialect == "postgresql":
        return f"""(
            EXISTS (SELECT 1 FROM chat_message AS message
                WHERE message.chat_id = Chat.id AND message.user_id = Chat.user_id
                AND LOWER({normalized}) LIKE :{key} ESCAPE '\\')
            OR (NOT EXISTS (SELECT 1 FROM chat_message AS indexed
                    WHERE indexed.chat_id = Chat.id AND indexed.user_id = Chat.user_id)
                AND (EXISTS (SELECT 1 FROM json_each(Chat.chat#>'{{history,messages}}') AS message
                        WHERE LOWER({legacy}) LIKE :{key} ESCAPE '\\')
                    OR EXISTS (SELECT 1 FROM json_array_elements(Chat.chat->'messages') AS message(value)
                        WHERE LOWER({legacy}) LIKE :{key} ESCAPE '\\')))
        )"""
    raise NotImplementedError(f"Unsupported dialect: {dialect}")


def _search_id_match(dialect: str, ids: list[str], key: str):
    if not ids:
        return false()
    source = (
        f"json_each(:{key})" if dialect == "sqlite"
        else f"json_array_elements_text(CAST(:{key} AS json)) AS matched(value)"
    )
    return text(f"Chat.id IN (SELECT value FROM {source})").bindparams(**{key: json.dumps(ids)})


def _retain_composer_images(db: Session, chat: "Chat") -> None:
    """Keep accessible attachments linked in the transaction saving their chat."""
    from open_webui.utils.chat_file_references import chat_file_references

    references = chat_file_references(chat.chat)
    if not references:
        return
    db.flush()
    linked = {row.file_id for row in db.query(ChatFile.file_id).filter_by(chat_id=chat.id)}
    shared = select(ChatFile.file_id).join(Chat, Chat.id == ChatFile.chat_id).where(Chat.share_id.isnot(None))
    for file in db.query(FileRecord).filter(
        FileRecord.id.in_(references),
        or_(FileRecord.user_id == chat.user_id, FileRecord.id.in_(shared)),
    ).order_by(FileRecord.id).with_for_update():
        if file.user_id != chat.user_id and not Chats.get_shared_chats_by_file_id(file.id, db=db):
            continue
        if file.id not in linked:
            now = int(time.time())
            db.add(ChatFile(
                id=str(uuid.uuid4()), user_id=chat.user_id, chat_id=chat.id,
                message_id=references[file.id], file_id=file.id, created_at=now, updated_at=now,
            ))
        metadata = dict(file.meta or {})
        data = dict(metadata.get("data") or {})
        if file.user_id != chat.user_id or not data.pop("wangh_draft_attachment", False):
            continue
        data["chat_id"] = chat.id
        metadata["data"] = data
        file.meta = metadata
        file.updated_at = int(time.time())


def _begin_sqlite_write(session: Session) -> None:
    """Lock SQLite before a conditional read followed by a JSON update."""

    if session.get_bind().dialect.name != "sqlite":
        return
    connection = session.connection()
    if not getattr(connection.connection, "in_transaction", False):
        connection.exec_driver_sql("BEGIN IMMEDIATE")


class Chat(Base):
    __tablename__ = "chat"

    id = Column(String, primary_key=True, unique=True)
    user_id = Column(String)
    title = Column(Text)
    chat = Column(JSON)

    created_at = Column(BigInteger)
    updated_at = Column(BigInteger)

    share_id = Column(Text, unique=True, nullable=True)
    archived = Column(Boolean, default=False)
    pinned = Column(Boolean, default=False, nullable=True)

    meta = Column(JSON, server_default="{}")
    folder_id = Column(Text, nullable=True)
    project_id = Column(BigInteger, nullable=True, index=True)

    __table_args__ = (
        # Performance indexes for common queries
        # WHERE folder_id = ...
        Index("folder_id_idx", "folder_id"),
        # WHERE user_id = ... AND pinned = ...
        Index("user_id_pinned_idx", "user_id", "pinned"),
        # WHERE user_id = ... AND archived = ...
        Index("user_id_archived_idx", "user_id", "archived"),
        # WHERE user_id = ... ORDER BY updated_at DESC
        Index("updated_at_user_id_idx", "updated_at", "user_id"),
        # WHERE folder_id = ... AND user_id = ...
        Index("folder_id_user_id_idx", "folder_id", "user_id"),
    )


class ChatModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    title: str
    chat: dict

    created_at: int  # timestamp in epoch
    updated_at: int  # timestamp in epoch

    share_id: Optional[str] = None
    archived: bool = False
    pinned: Optional[bool] = False

    meta: dict = {}
    folder_id: Optional[str] = None
    project_id: Optional[int] = None


class ChatFile(Base):
    __tablename__ = "chat_file"

    id = Column(Text, unique=True, primary_key=True)
    user_id = Column(Text, nullable=False)

    chat_id = Column(Text, ForeignKey("chat.id", ondelete="CASCADE"), nullable=False)
    message_id = Column(Text, nullable=True)
    file_id = Column(Text, ForeignKey("file.id", ondelete="CASCADE"), nullable=False)

    created_at = Column(BigInteger, nullable=False)
    updated_at = Column(BigInteger, nullable=False)

    __table_args__ = (
        UniqueConstraint("chat_id", "file_id", name="uq_chat_file_chat_file"),
        Index("ix_chat_file_file_id", "file_id"),
    )


class ChatFileModel(BaseModel):
    id: str
    user_id: str

    chat_id: str
    message_id: Optional[str] = None
    file_id: str

    created_at: int
    updated_at: int

    model_config = ConfigDict(from_attributes=True)


####################
# Forms
####################


class ChatForm(BaseModel):
    chat: dict
    folder_id: Optional[str] = None
    project_id: Optional[int] = None


class ChatImportForm(ChatForm):
    meta: Optional[dict] = {}
    pinned: Optional[bool] = False
    created_at: Optional[int] = None
    updated_at: Optional[int] = None


class ChatsImportForm(BaseModel):
    chats: list[ChatImportForm]


class ChatTitleMessagesForm(BaseModel):
    title: str
    messages: list[dict]


class ChatTitleForm(BaseModel):
    title: str


class ChatResponse(BaseModel):
    id: str
    user_id: str
    title: str
    chat: dict
    updated_at: int  # timestamp in epoch
    created_at: int  # timestamp in epoch
    share_id: Optional[str] = None  # id of the chat to be shared
    archived: bool
    pinned: Optional[bool] = False
    meta: dict = {}
    folder_id: Optional[str] = None
    project_id: Optional[int] = None


class ChatTitleIdResponse(BaseModel):
    id: str
    title: str
    updated_at: int
    created_at: int


class ChatLocationResponse(ChatTitleIdResponse):
    folder_id: Optional[str] = None
    pinned: bool = False
    archived: bool = False


class SharedChatResponse(BaseModel):
    id: str
    title: str
    share_id: Optional[str] = None
    updated_at: int
    created_at: int


class ChatListResponse(BaseModel):
    items: list[ChatModel]
    total: int


class ChatUsageStatsResponse(BaseModel):
    id: str  # chat id

    models: dict = {}  # models used in the chat with their usage counts
    message_count: int  # number of messages in the chat

    history_models: dict = {}  # models used in the chat history with their usage counts
    history_message_count: int  # number of messages in the chat history
    history_user_message_count: int  # number of user messages in the chat history
    history_assistant_message_count: (
        int  # number of assistant messages in the chat history
    )

    average_response_time: (
        float  # average response time of assistant messages in seconds
    )
    average_user_message_content_length: (
        float  # average length of user message contents
    )
    average_assistant_message_content_length: (
        float  # average length of assistant message contents
    )

    tags: list[str] = []  # tags associated with the chat

    last_message_at: int  # timestamp of the last message
    updated_at: int
    created_at: int

    model_config = ConfigDict(extra="allow")


class ChatUsageStatsListResponse(BaseModel):
    items: list[ChatUsageStatsResponse]
    total: int
    model_config = ConfigDict(extra="allow")


class MessageStats(BaseModel):
    id: str
    role: str
    model: Optional[str] = None
    content_length: int
    token_count: Optional[int] = None
    timestamp: Optional[int] = None
    rating: Optional[int] = None  # Derived from message.annotation.rating
    tags: Optional[list[str]] = None  # Derived from message.annotation.tags


class ChatHistoryStats(BaseModel):
    messages: dict[str, MessageStats]
    currentId: Optional[str] = None


class ChatBody(BaseModel):
    history: ChatHistoryStats


class AggregateChatStats(BaseModel):
    average_response_time: float
    average_user_message_content_length: float
    average_assistant_message_content_length: float
    models: dict[str, int]
    message_count: int
    history_models: dict[str, int]
    history_message_count: int
    history_user_message_count: int
    history_assistant_message_count: int


class ChatStatsExport(BaseModel):
    id: str
    user_id: str
    created_at: int
    updated_at: int
    tags: list[str] = []
    stats: AggregateChatStats
    chat: ChatBody


class ChatTable:
    def _clean_null_bytes(self, obj):
        """Recursively remove null bytes from strings in dict/list structures."""
        return sanitize_data_for_db(obj)

    def _sanitize_chat_row(self, chat_item):
        """
        Clean a Chat SQLAlchemy model's title + chat JSON,
        and return True if anything changed.
        """
        changed = False

        # Clean title
        if chat_item.title:
            cleaned = self._clean_null_bytes(chat_item.title)
            if cleaned != chat_item.title:
                chat_item.title = cleaned
                changed = True

        # Clean JSON
        if chat_item.chat:
            cleaned = self._clean_null_bytes(chat_item.chat)
            if cleaned != chat_item.chat:
                chat_item.chat = cleaned
                changed = True

        return changed

    def insert_new_chat(
        self,
        user_id: str,
        form_data: ChatForm,
        db: Optional[Session] = None,
        chat_id: Optional[str] = None,
        commit: bool = True,
        meta: Optional[dict] = None,
    ) -> Optional[ChatModel]:
        if not commit and db is None:
            raise ValueError("A session is required for transactional chat creation")
        with (nullcontext(db) if not commit else get_db_context(db)) as db:
            id = str(chat_id or uuid.uuid4())
            existing = db.get(Chat, id)
            if existing is not None:
                if str(existing.user_id) != str(user_id):
                    raise ValueError("Chat id is already owned by another user")
                return ChatModel.model_validate(existing)
            chat = ChatModel(
                **{
                    "id": id,
                    "user_id": user_id,
                    "title": self._clean_null_bytes(
                        form_data.chat["title"]
                        if "title" in form_data.chat
                        else "New Chat"
                    ),
                    "chat": self._clean_null_bytes(form_data.chat),
                    "folder_id": form_data.folder_id,
                    "project_id": form_data.project_id,
                    "meta": meta or {},
                    "created_at": int(time.time()),
                    "updated_at": int(time.time()),
                }
            )

            chat_item = Chat(**chat.model_dump())
            db.add(chat_item)
            _retain_composer_images(db, chat_item)
            if commit:
                db.commit()
            else:
                db.flush()
            db.refresh(chat_item)

            # Dual-write initial messages to chat_message table
            try:
                history = form_data.chat.get("history", {})
                messages = history.get("messages", {})
                ChatMessages.upsert_messages(id, user_id, messages, db=db, commit=commit)
            except Exception as e:
                log.warning(
                    f"Failed to write initial messages to chat_message table: {e}"
                )

            return ChatModel.model_validate(chat_item) if chat_item else None

    def insert_dsh_fork(
        self,
        *,
        user_id: str,
        source_chat_id: str,
        harness_session_id: str,
        harness_worker_url: str,
        workspace_root: str,
        independent_workspace: bool = False,
        db: Optional[Session] = None,
    ) -> ChatModel:
        """Atomically publish an owned DSH fork and its independent chat binding.

        A branch shares folder-owned files and owns an independent private
        directory, which the caller has filled before publishing the branch.
        """

        with (nullcontext(db) if db is not None else get_db()) as session:
            if session.get_bind().dialect.name == "postgresql":
                session.execute(select(func.pg_advisory_xact_lock(
                    func.hashtext(f"chat-branch-title:{user_id}")
                )))
            else:
                _begin_sqlite_write(session)
            source = session.query(Chat).filter_by(
                id=source_chat_id, user_id=user_id
            ).with_for_update().first()
            parent = session.query(AgentSession).filter_by(
                chat_id=source_chat_id, user_id=user_id
            ).first()
            if source is None or parent is None:
                raise ValueError("WanglabAI fork source is unavailable")
            existing = session.get(Chat, harness_session_id)
            if existing is not None:
                bound = session.query(AgentSession).filter_by(
                    user_id=user_id,
                    chat_id=harness_session_id,
                    harness_session_id=harness_session_id,
                ).first()
                if (
                    existing.user_id != user_id
                    or bound is None
                    or (existing.meta or {}).get("fork_source_chat_id") != source_chat_id
                ):
                    raise ValueError("WanglabAI fork chat is already bound")
                return ChatModel.model_validate(existing)
            title = next_branch_title(
                source.title,
                (row.title for row in session.query(Chat.title).filter_by(user_id=user_id)),
                source_is_branch=bool((source.meta or {}).get("fork_source_chat_id")),
            )
            state = {
                key: deepcopy(value)
                for key, value in (parent.context_state or {}).items()
                if key in {"workspace_root", "workspace_private_root", "workspace_folder_id", "workspace_folder_selected",
                           "workspace_roots", "workspace_moves", "workspace_imported_root", "project",
                           "agent_preset", "agent_mode", "library"}
            }
            state["harness"] = {"worker_url": harness_worker_url}
            state["workspace_root"] = workspace_root
            state["fork_source_chat_id"] = source_chat_id
            if independent_workspace:
                from open_webui.utils.agent_workspace import conversation_workspace_path

                state["workspace_private_root"] = conversation_workspace_path(None, user_id, harness_session_id)
            else:
                # A folder or project branch shares that root and owns no
                # copy; the parent's private directory is never inherited.
                # Leaving the folder later gives the branch its own directory.
                state.pop("workspace_private_root", None)
                if source.folder_id is not None:
                    state["workspace_files_migrated"] = True
            if independent_workspace and source.folder_id is None and source.project_id is None:
                # The native cwd stays the parent's; it is only an alias for
                # the branch's private directory, never a second writer.
                state["workspace_folder_selected"] = True
                for key in ("workspace_folder_id", "workspace_imported_root", "workspace_roots"):
                    state.pop(key, None)
            payload = {
                "title": title,
                "models": [parent.model_id],
                "params": deepcopy((source.chat or {}).get("params", {})),
                "agentPreset": state.get("agent_mode") or state.get("agent_preset"),
                "wangh_surface": "dsh",
                "history": {"messages": {}, "currentId": None},
                "messages": [],
                "tags": [],
                "timestamp": int(time.time() * 1000),
            }
            now = int(time.time())
            child = Chat(
                id=harness_session_id,
                user_id=user_id,
                title=title,
                chat=payload,
                folder_id=source.folder_id,
                project_id=source.project_id,
                created_at=now,
                updated_at=now,
                meta={"fork_source_chat_id": source_chat_id,
                      **({"library": source.meta["library"]} if "library" in (source.meta or {}) else {})},
            )
            session.add(child)
            session.flush()
            _retain_composer_images(session, source)
            session.flush()
            source_links = {
                link.file_id: link.message_id
                for link in session.query(ChatFile).filter_by(chat_id=source_chat_id)
            }
            # Imported/generated files can predate the normalized chat links.
            for file in session.query(FileRecord).filter(
                FileRecord.user_id == user_id,
                FileRecord.meta["data"]["chat_id"].as_string() == source_chat_id,
            ).order_by(FileRecord.id).with_for_update():
                source_links.setdefault(file.id, ((file.meta or {}).get("data") or {}).get("message_id"))
            for file_id, message_id in source_links.items():
                session.add(ChatFile(
                    id=str(uuid.uuid4()), user_id=user_id, chat_id=child.id,
                    message_id=message_id, file_id=file_id,
                    created_at=now, updated_at=now,
                ))
            session.add(AgentSession(
                id=str(uuid.uuid4()),
                user_id=user_id,
                chat_id=harness_session_id,
                harness_session_id=harness_session_id,
                workspace_id=parent.workspace_id,
                project_id=parent.project_id,
                model_id=parent.model_id,
                protocol=parent.protocol,
                context_state=state,
                created_at=now * 1000,
                updated_at=now * 1000,
            ))
            session.commit()
            session.refresh(child)
            return ChatModel.model_validate(child)

    def _chat_import_form_to_chat_model(
        self, user_id: str, form_data: ChatImportForm
    ) -> ChatModel:
        id = str(uuid.uuid4())
        chat = ChatModel(
            **{
                "id": id,
                "user_id": user_id,
                "title": self._clean_null_bytes(
                    form_data.chat["title"] if "title" in form_data.chat else "New Chat"
                ),
                "chat": self._clean_null_bytes(form_data.chat),
                "meta": form_data.meta,
                "pinned": form_data.pinned,
                "folder_id": form_data.folder_id,
                "project_id": form_data.project_id,
                "created_at": (
                    form_data.created_at if form_data.created_at else int(time.time())
                ),
                "updated_at": (
                    form_data.updated_at if form_data.updated_at else int(time.time())
                ),
            }
        )
        return chat

    def import_chats(
        self,
        user_id: str,
        chat_import_forms: list[ChatImportForm],
        db: Optional[Session] = None,
    ) -> list[ChatModel]:
        with get_db_context(db) as db:
            chats = []

            for form_data in chat_import_forms:
                chat = self._chat_import_form_to_chat_model(user_id, form_data)
                chats.append(Chat(**chat.model_dump()))

            db.add_all(chats)
            db.commit()

            # Dual-write messages to chat_message table
            try:
                for form_data, chat_obj in zip(chat_import_forms, chats):
                    history = form_data.chat.get("history", {})
                    messages = history.get("messages", {})
                    ChatMessages.upsert_messages(
                        chat_obj.id, user_id, messages, db=db
                    )
            except Exception as e:
                log.warning(
                    f"Failed to write imported messages to chat_message table: {e}"
                )

            return [ChatModel.model_validate(chat) for chat in chats]

    def touch_chat_by_id_and_user_id(
        self,
        id: str,
        user_id: str,
        updated_at: int,
        db: Optional[Session] = None,
    ) -> None:
        """Advance owned chat activity without loading or rewriting its history."""
        with get_db_context(db) as db:
            db.query(Chat).filter(
                Chat.id == id,
                Chat.user_id == user_id,
                Chat.updated_at < updated_at,
            ).update({"updated_at": updated_at}, synchronize_session=False)
            db.commit()

    def update_chat_by_id(
        self,
        id: str,
        chat: dict,
        project_id: Optional[int] = None,
        update_project: bool = False,
        db: Optional[Session] = None,
        sync_messages: bool = False,
    ) -> Optional[ChatModel]:
        try:
            with get_db_context(db) as db:
                chat_item = db.get(Chat, id)
                if chat_item is None:
                    return None

                chat_item.chat = self._clean_null_bytes(chat)
                chat_item.title = (
                    self._clean_null_bytes(chat["title"])
                    if "title" in chat
                    else "New Chat"
                )
                if update_project:
                    chat_item.project_id = project_id

                chat_item.updated_at = int(time.time())

                _retain_composer_images(db, chat_item)
                if sync_messages:
                    history = chat_item.chat.get("history") or {}
                    messages = history.get("messages") or {}
                    current_id = history.get("currentId")
                    ChatMessages.upsert_messages(
                        id,
                        chat_item.user_id,
                        messages,
                        db=db,
                        commit=False,
                        update_existing_ids=(
                            {current_id} if isinstance(current_id, str) else set()
                        ),
                    )
                db.commit()
                db.refresh(chat_item)

                return ChatModel.model_validate(chat_item)
        except Exception:
            if db is not None:
                db.rollback()
            log.exception("Failed to update chat %s", id)
            return None

    def update_chat_title_by_id(self, id: str, title: str) -> Optional[ChatModel]:
        chat = self.get_chat_by_id(id)
        if chat is None:
            return None

        chat = chat.chat
        chat["title"] = title

        return self.update_chat_by_id(id, chat)

    def update_chat_title_if_current_in(
        self,
        id: str,
        title: str,
        current_titles: set[str] | frozenset[str],
        db: Optional[Session] = None,
    ) -> Optional[ChatModel]:
        """Replace an automatic placeholder without racing a user rename."""

        with get_db_context(db) as db:
            _begin_sqlite_write(db)
            item = (
                db.query(Chat)
                .filter(Chat.id == id)
                .with_for_update()
                .first()
            )
            if item is None or str(item.title or "").strip() not in current_titles:
                return None
            payload = deepcopy(item.chat) if isinstance(item.chat, dict) else {}
            payload["title"] = title
            item.chat = self._clean_null_bytes(payload)
            item.title = self._clean_null_bytes(title)
            item.updated_at = int(time.time())
            db.commit()
            db.refresh(item)
            return ChatModel.model_validate(item)

    def update_chat_tags_by_id(
        self, id: str, tags: list[str], user
    ) -> Optional[ChatModel]:
        with get_db_context() as db:
            chat = db.get(Chat, id)
            if chat is None:
                return None

            old_tags = chat.meta.get("tags", [])
            new_tags = [t for t in tags if t.replace(" ", "_").lower() != "none"]
            new_tag_ids = [t.replace(" ", "_").lower() for t in new_tags]

            # Single meta update
            chat.meta = {**chat.meta, "tags": new_tag_ids}
            db.commit()
            db.refresh(chat)

            # Batch-create any missing tag rows
            Tags.ensure_tags_exist(new_tags, user.id, db=db)

            # Clean up orphaned old tags in one query
            removed = set(old_tags) - set(new_tag_ids)
            if removed:
                self.delete_orphan_tags_for_user(list(removed), user.id, db=db)

            return ChatModel.model_validate(chat)

    def update_chat_tags_if_empty(
        self,
        id: str,
        tags: list[str],
        user_id: str,
        db: Optional[Session] = None,
    ) -> Optional[ChatModel]:
        with get_db_context(db) as db:
            _begin_sqlite_write(db)
            chat = (
                db.query(Chat)
                .filter(Chat.id == id, Chat.user_id == user_id)
                .with_for_update()
                .first()
            )
            meta = chat.meta if chat is not None and isinstance(chat.meta, dict) else {}
            if chat is None or meta.get("tags"):
                return None

            names: list[str] = []
            ids: list[str] = []
            for raw in tags:
                name = " ".join(raw.split()) if isinstance(raw, str) else ""
                tag_id = name.replace(" ", "_").lower()
                if not name or len(name) > 32 or tag_id == "none" or tag_id in ids:
                    continue
                names.append(name)
                ids.append(tag_id)
                if len(ids) == 3:
                    break
            if not ids:
                return None

            existing = {
                row.id
                for row in db.query(Tag.id).filter(
                    Tag.id.in_(ids), Tag.user_id == user_id
                )
            }
            db.add_all(
                Tag(id=tag_id, name=name, user_id=user_id)
                for tag_id, name in zip(ids, names)
                if tag_id not in existing
            )
            chat.meta = {**meta, "tags": ids}
            db.commit()
            db.refresh(chat)
            return ChatModel.model_validate(chat)

    def get_chat_title_by_id(self, id: str) -> Optional[str]:
        with get_db_context() as db:
            result = db.query(Chat.title).filter_by(id=id).first()
            if result is None:
                return None
            return result[0] or "New Chat"

    def get_chat_titles_by_user_id(
        self, user_id: str, db: Optional[Session] = None
    ) -> list[str]:
        with get_db_context(db) as db:
            rows = db.query(Chat.title).filter_by(user_id=user_id).all()
            return [title for (title,) in rows if isinstance(title, str)]

    def get_messages_map_by_chat_id(self, id: str) -> Optional[dict]:
        chat = self.get_chat_by_id(id)
        if chat is None:
            return None

        return chat.chat.get("history", {}).get("messages", {}) or {}

    def get_message_by_id_and_message_id(
        self, id: str, message_id: str
    ) -> Optional[dict]:
        chat = self.get_chat_by_id(id)
        if chat is None:
            return None

        return chat.chat.get("history", {}).get("messages", {}).get(message_id, {})

    def upsert_message_to_chat_by_id_and_message_id(
        self,
        id: str,
        message_id: str,
        message: dict,
        db: Optional[Session] = None,
        append: Optional[dict[str, object]] = None,
    ) -> Optional[ChatModel]:
        # Sanitize message content for null characters before upserting
        if isinstance(message.get("content"), str):
            message["content"] = sanitize_text_for_db(message["content"])

        session_context = nullcontext(db) if db is not None else get_db()
        try:
            # A chat is stored as one JSON document. Lock its row before reading so
            # concurrent workers merge against the latest committed document.
            with session_context as session:
                chat_item = (
                    session.query(Chat)
                    .filter(Chat.id == id)
                    .with_for_update()
                    .populate_existing()
                    .first()
                )
                if chat_item is None:
                    return None

                # JSON columns do not track nested in-place changes. Work on a
                # detached copy so assigning it below is seen as a real update.
                chat = deepcopy(chat_item.chat or {})
                history = chat.setdefault("history", {})
                messages = history.setdefault("messages", {})

                if message_id in messages:
                    messages[message_id] = {
                        **messages[message_id],
                        **message,
                    }
                else:
                    messages[message_id] = message

                if append:
                    saved_message = messages[message_id]
                    for field, value in append.items():
                        current_value = saved_message.get(field)
                        if isinstance(value, str):
                            saved_message[field] = (
                                current_value if isinstance(current_value, str) else ""
                            ) + value
                        elif isinstance(value, list):
                            saved_message[field] = (
                                current_value if isinstance(current_value, list) else []
                            ) + value

                history["currentId"] = message_id
                chat["history"] = history

                clean_chat = self._clean_null_bytes(chat)
                chat_item.chat = clean_chat
                chat_item.title = (
                    self._clean_null_bytes(clean_chat["title"])
                    if "title" in clean_chat
                    else "New Chat"
                )
                chat_item.updated_at = int(time.time())

                # Keep the normalized message row in the same transaction as the
                # legacy chat JSON. This avoids either representation committing
                # alone when a worker fails midway through an update.
                ChatMessages.upsert_message(
                    message_id=message_id,
                    chat_id=id,
                    user_id=chat_item.user_id,
                    data=messages[message_id],
                    db=session,
                    commit=False,
                )

                session.commit()
                session.refresh(chat_item)
                return ChatModel.model_validate(chat_item)
        except Exception:
            if db is not None:
                db.rollback()
            log.exception("Failed to upsert message %s in chat %s", message_id, id)
            return None

    def add_message_status_to_chat_by_id_and_message_id(
        self, id: str, message_id: str, status: dict
    ) -> Optional[ChatModel]:
        return self.upsert_message_to_chat_by_id_and_message_id(
            id, message_id, {}, append={"statusHistory": [status]}
        )

    def add_message_files_by_id_and_message_id(
        self, id: str, message_id: str, files: list[dict]
    ) -> list[dict]:
        chat = self.upsert_message_to_chat_by_id_and_message_id(
            id, message_id, {}, append={"files": files}
        )
        if chat is None:
            return None
        return (
            chat.chat.get("history", {})
            .get("messages", {})
            .get(message_id, {})
            .get("files", [])
        )

    def insert_shared_chat_by_chat_id(
        self, chat_id: str, db: Optional[Session] = None
    ) -> Optional[ChatModel]:
        with get_db_context(db) as db:
            # Get the existing chat to share
            chat = db.get(Chat, chat_id)
            # Check if chat exists
            if not chat:
                return None
            # Check if the chat is already shared
            if chat.share_id:
                return self.get_chat_by_share_id(chat.share_id, db=db)
            # Create a new chat with the same data, but with a new ID
            shared_chat = ChatModel(
                **{
                    "id": str(uuid.uuid4()),
                    "user_id": f"shared-{chat_id}",
                    "title": chat.title,
                    "chat": chat.chat,
                    "meta": chat.meta,
                    "pinned": chat.pinned,
                    "folder_id": chat.folder_id,
                    "created_at": chat.created_at,
                    "updated_at": int(time.time()),
                }
            )
            shared_result = Chat(**shared_chat.model_dump())
            db.add(shared_result)
            db.commit()
            db.refresh(shared_result)

            # Update the original chat with the share_id
            result = (
                db.query(Chat)
                .filter_by(id=chat_id)
                .update({"share_id": shared_chat.id})
            )
            db.commit()
            return shared_chat if (shared_result and result) else None

    def save_shared_chat_snapshot(
        self, chat_id: str, user_id: str, share_id: str, expected_share_id: Optional[str],
        payload: dict, metadata: dict, db: Optional[Session] = None,
    ) -> Optional[tuple[ChatModel, dict]]:
        """Commit an explicit read-only snapshot without changing native history."""
        with get_db_context(db) as db:
            _begin_sqlite_write(db)
            source = db.query(Chat).filter_by(id=chat_id, user_id=user_id).populate_existing().with_for_update().first()
            if source is None or source.share_id != expected_share_id:
                return None
            shared = db.get(Chat, share_id)
            if shared is not None and shared.user_id != f"shared-{chat_id}":
                return None
            replaced_metadata = deepcopy(shared.meta or {}) if shared is not None else {}
            if shared is None:
                shared = Chat(id=share_id, user_id=f"shared-{chat_id}", created_at=source.created_at)
                db.add(shared)
            shared.title, shared.chat, shared.meta = source.title, deepcopy(payload), deepcopy(metadata)
            shared.pinned, shared.folder_id, shared.project_id = False, None, None
            shared.updated_at = int(time.time())
            source.share_id = share_id
            db.flush()
            assets = metadata.get("shared_snapshot", {}).get("assets", {})
            # Retention links live on the immutable snapshot, never on its source.
            db.query(ChatFile).filter_by(chat_id=share_id).delete(synchronize_session=False)
            file_ids = {asset.get("file_id") for asset in assets.values() if asset.get("kind") == "stored_file"}
            records = db.query(FileRecord).filter(FileRecord.id.in_(file_ids)).with_for_update().all()
            if {file.id for file in records} != file_ids:
                raise ValueError("Snapshot attachment is no longer available")
            for file in records:
                if file.user_id not in {user_id, f"shared-{chat_id}"}:
                    raise ValueError("Snapshot attachment ownership changed")
                db.add(ChatFile(id=str(uuid.uuid4()), user_id=shared.user_id, chat_id=share_id,
                               message_id=None, file_id=file.id,
                               created_at=shared.updated_at, updated_at=shared.updated_at))
                if file.user_id == shared.user_id:
                    file_meta = deepcopy(file.meta or {})
                    file_meta["data"] = {**file_meta.get("data", {}), "chat_id": share_id}
                    file.meta = file_meta
            db.commit()
            db.refresh(shared)
            return ChatModel.model_validate(shared), replaced_metadata

    def update_shared_chat_by_chat_id(
        self, chat_id: str, db: Optional[Session] = None
    ) -> Optional[ChatModel]:
        try:
            with get_db_context(db) as db:
                chat = db.get(Chat, chat_id)
                shared_chat = (
                    db.query(Chat).filter_by(user_id=f"shared-{chat_id}").first()
                )

                if shared_chat is None:
                    return self.insert_shared_chat_by_chat_id(chat_id, db=db)

                shared_chat.title = chat.title
                shared_chat.chat = chat.chat
                shared_chat.meta = chat.meta
                shared_chat.pinned = chat.pinned
                shared_chat.folder_id = chat.folder_id
                shared_chat.updated_at = int(time.time())
                db.commit()
                db.refresh(shared_chat)

                return ChatModel.model_validate(shared_chat)
        except Exception:
            return None

    def delete_shared_chat_by_chat_id(
        self, chat_id: str, db: Optional[Session] = None
    ) -> bool:
        try:
            with get_db_context(db) as db:
                _begin_sqlite_write(db)
                source = db.query(Chat).filter_by(id=chat_id).populate_existing().with_for_update().first()
                shared_ids = [row.id for row in db.query(Chat.id).filter_by(user_id=f"shared-{chat_id}")]
                if source is not None:
                    source.share_id = None
                    db.flush()
                if shared_ids:
                    self._delete_chat_rows(db, shared_ids)
                else:
                    db.commit()
                return True
        except Exception:
            return False

    def unshare_all_chats_by_user_id(
        self, user_id: str, db: Optional[Session] = None
    ) -> bool:
        try:
            with get_db_context(db) as db:
                chat_ids = [
                    chat.id
                    for chat in db.query(Chat.id).filter(Chat.user_id == user_id).all()
                ]
                if not chat_ids:
                    return True

                for offset in range(0, len(chat_ids), 500):
                    batch_chat_ids = chat_ids[offset : offset + 500]
                    shared_user_ids = [
                        f"shared-{chat_id}" for chat_id in batch_chat_ids
                    ]
                    shared_chat_ids = [
                        chat.id
                        for chat in db.query(Chat.id)
                        .filter(Chat.user_id.in_(shared_user_ids))
                        .all()
                    ]

                    db.query(Chat).filter(
                        Chat.id.in_(batch_chat_ids),
                        Chat.user_id == user_id,
                        Chat.share_id.isnot(None),
                    ).update(
                        {"share_id": None},
                        synchronize_session=False,
                    )

                    db.flush()
                    if shared_chat_ids:
                        self._delete_chat_rows(db, shared_chat_ids)
                db.commit()
                return True
        except Exception:
            log.exception("Failed to unshare all chats for user")
            return False

    def unarchive_all_chats_by_user_id(
        self, user_id: str, db: Optional[Session] = None
    ) -> bool:
        try:
            with get_db_context(db) as db:
                db.query(Chat).filter_by(user_id=user_id).update({"archived": False})
                db.commit()
                return True
        except Exception:
            return False

    def update_chat_share_id_by_id(
        self, id: str, share_id: Optional[str], db: Optional[Session] = None
    ) -> Optional[ChatModel]:
        try:
            with get_db_context(db) as db:
                chat = db.get(Chat, id)
                chat.share_id = share_id
                db.commit()
                db.refresh(chat)
                return ChatModel.model_validate(chat)
        except Exception:
            return None

    def toggle_chat_pinned_by_id(
        self, id: str, db: Optional[Session] = None
    ) -> Optional[ChatModel]:
        try:
            with get_db_context(db) as db:
                chat = db.get(Chat, id)
                chat.pinned = not chat.pinned
                chat.updated_at = int(time.time())
                db.commit()
                db.refresh(chat)
                return ChatModel.model_validate(chat)
        except Exception:
            return None

    def toggle_chat_archive_by_id(
        self, id: str, db: Optional[Session] = None
    ) -> Optional[ChatModel]:
        try:
            with get_db_context(db) as db:
                chat = db.query(Chat).filter_by(id=id).with_for_update().first()
                if chat is None:
                    return None
                if chat.folder_id is not None:
                    self._release_folder_sessions(db, chat.user_id, {chat.id: chat.folder_id})
                chat.archived = not chat.archived
                chat.folder_id = None
                chat.updated_at = int(time.time())
                db.commit()
                db.refresh(chat)
                return ChatModel.model_validate(chat)
        except Exception:
            log.exception("Could not toggle archive for chat %s", id)
            return None

    def archive_all_chats_by_user_id(
        self, user_id: str, db: Optional[Session] = None
    ) -> bool:
        try:
            with get_db_context(db) as db:
                filed = dict(db.query(Chat.id, Chat.folder_id).filter(
                    Chat.user_id == user_id, Chat.folder_id.is_not(None),
                ).order_by(Chat.id).with_for_update())
                self._release_folder_sessions(db, user_id, filed)
                # Archived chats leave their folders, so deleting a folder cannot delete them.
                db.query(Chat).filter_by(user_id=user_id).update(
                    {"archived": True, "folder_id": None}
                )
                db.commit()
                return True
        except Exception:
            log.exception("Could not archive chats for user %s", user_id)
            return False

    def _release_folder_sessions(
        self, db: Session, user_id: str, folders: dict[str, str],
        released_roots: Optional[dict[str, Optional[str]]] = None,
        target_folder_id: Optional[str] = None,
    ) -> None:
        """Detach chats leaving a folder from its shared root, without copying files.

        ``folders`` maps chat id to the folder it is leaving. Afterwards each
        chat runs in ``target_folder_id``'s root, or its private directory when
        that is ``None``, and keeps the old folder and native roots as
        read-only history, exactly like a manual move.
        """
        if not folders:
            return
        from open_webui.utils.agent_workspace import normalize_workspace_root

        if released_roots is None:
            from open_webui.models.folders import Folder, FolderModel, folder_workspace_bindings

            # Read through this transaction's session; Folders may open another.
            owned = [FolderModel.model_validate(item) for item in db.query(Folder).filter_by(user_id=user_id)]
            try:
                bindings = folder_workspace_bindings(owned)
            except (TypeError, ValueError):
                bindings = {}  # Unreadable metadata names no root to retain.
            released_roots = {folder_id: binding.root for folder_id, binding in bindings.items()}
        for session in db.query(AgentSession).filter(
            AgentSession.user_id == user_id, AgentSession.chat_id.in_(list(folders)),
        ).order_by(AgentSession.id).with_for_update():
            state = dict(session.context_state or {})
            roots = list(state.get("workspace_roots") or [])
            for root in (state.get("workspace_root"), released_roots.get(folders[session.chat_id])):
                try:
                    if root:
                        roots.append(normalize_workspace_root(root))
                except ValueError:
                    continue
            state["workspace_roots"] = list(dict.fromkeys(roots))
            state["workspace_folder_selected"] = True
            if target_folder_id is None:
                state.pop("workspace_folder_id", None)
            else:
                state["workspace_folder_id"] = target_folder_id
            state.pop("workspace_imported_root", None)
            session.context_state = state
            session.context_version += 1
            session.updated_at = int(time.time() * 1000)

    def get_archived_chat_list_by_user_id(
        self,
        user_id: str,
        filter: Optional[dict] = None,
        skip: int = 0,
        limit: int = 50,
        db: Optional[Session] = None,
    ) -> list[ChatTitleIdResponse]:

        with get_db_context(db) as db:
            query = db.query(Chat).filter_by(user_id=user_id, archived=True)

            if filter:
                query_key = filter.get("query")
                if query_key:
                    query = query.filter(Chat.title.ilike(f"%{query_key}%"))

                order_by = filter.get("order_by")
                direction = filter.get("direction")

                if order_by and direction:
                    if not getattr(Chat, order_by, None):
                        raise ValueError("Invalid order_by field")

                    if direction.lower() == "asc":
                        query = query.order_by(getattr(Chat, order_by).asc(), Chat.id)
                    elif direction.lower() == "desc":
                        query = query.order_by(getattr(Chat, order_by).desc(), Chat.id)
                    else:
                        raise ValueError("Invalid direction for ordering")
            else:
                query = query.order_by(Chat.updated_at.desc(), Chat.id)

            query = query.with_entities(
                Chat.id, Chat.title, Chat.updated_at, Chat.created_at
            )

            if skip:
                query = query.offset(skip)
            if limit:
                query = query.limit(limit)

            all_chats = query.all()
            return [
                ChatTitleIdResponse.model_validate(
                    {
                        "id": chat[0],
                        "title": chat[1],
                        "updated_at": chat[2],
                        "created_at": chat[3],
                    }
                )
                for chat in all_chats
            ]

    def count_archived_chats_by_user_id(
        self, user_id: str, db: Optional[Session] = None
    ) -> int:
        with get_db_context(db) as db:
            return db.query(Chat).filter_by(user_id=user_id, archived=True).count()

    def get_shared_chat_list_by_user_id(
        self,
        user_id: str,
        filter: Optional[dict] = None,
        skip: int = 0,
        limit: int = 50,
        db: Optional[Session] = None,
    ) -> list[SharedChatResponse]:

        with get_db_context(db) as db:
            query = (
                db.query(Chat)
                .filter_by(user_id=user_id)
                .filter(Chat.share_id.isnot(None))
            )

            if filter:
                query_key = filter.get("query")
                if query_key:
                    query = query.filter(Chat.title.ilike(f"%{query_key}%"))

                order_by = filter.get("order_by")
                direction = filter.get("direction")

                if order_by and direction:
                    if not getattr(Chat, order_by, None):
                        raise ValueError("Invalid order_by field")

                    if direction.lower() == "asc":
                        query = query.order_by(getattr(Chat, order_by).asc(), Chat.id)
                    elif direction.lower() == "desc":
                        query = query.order_by(getattr(Chat, order_by).desc(), Chat.id)
                    else:
                        raise ValueError("Invalid direction for ordering")
            else:
                query = query.order_by(Chat.updated_at.desc(), Chat.id)

            # Select only the columns needed for SharedChatResponse
            # to avoid loading the heavy chat JSON blob
            query = query.with_entities(
                Chat.id,
                Chat.title,
                Chat.share_id,
                Chat.updated_at,
                Chat.created_at,
            )

            if skip:
                query = query.offset(skip)
            if limit:
                query = query.limit(limit)

            all_chats = query.all()
            return [
                SharedChatResponse.model_validate(
                    {
                        "id": chat[0],
                        "title": chat[1],
                        "share_id": chat[2],
                        "updated_at": chat[3],
                        "created_at": chat[4],
                    }
                )
                for chat in all_chats
            ]

    def get_chat_list_by_user_id(
        self,
        user_id: str,
        include_archived: bool = False,
        filter: Optional[dict] = None,
        skip: int = 0,
        limit: int = 50,
        db: Optional[Session] = None,
        title_only: bool = False,
    ) -> list[ChatModel] | list[ChatTitleIdResponse]:
        with get_db_context(db) as db:
            query = db.query(Chat).filter_by(user_id=user_id)
            if filter and "project_id" in filter:
                project_id = filter.get("project_id")
                query = query.filter(Chat.project_id.is_(None) if project_id is None else Chat.project_id == project_id)
            if not include_archived:
                query = query.filter_by(archived=False)

            order_by, direction = "updated_at", "desc"
            if filter:
                query_key = filter.get("query")
                if query_key:
                    query = query.filter(Chat.title.ilike(f"%{query_key}%"))

                order_by = filter.get("order_by") or order_by
                direction = filter.get("direction") or direction

            if order_by not in {"updated_at", "created_at", "title"}:
                raise ValueError("Invalid order_by field")
            if direction.lower() not in {"asc", "desc"}:
                raise ValueError("Invalid direction for ordering")
            column = getattr(Chat, order_by)
            query = query.order_by(column.asc() if direction.lower() == "asc" else column.desc(), Chat.id)
            if title_only:
                query = query.with_entities(Chat.id, Chat.title, Chat.updated_at, Chat.created_at)

            if skip:
                query = query.offset(skip)
            if limit:
                query = query.limit(limit)

            all_chats = query.all()
            if title_only:
                return [ChatTitleIdResponse.model_validate(chat._mapping) for chat in all_chats]
            return [ChatModel.model_validate(chat) for chat in all_chats]

    def get_chat_titles_by_ids_and_user_id(
        self, ids: list[str], user_id: str, db: Optional[Session] = None
    ) -> list[ChatTitleIdResponse]:
        with get_db_context(db) as db:
            rows = db.execute(select(
                Chat.id, Chat.title, Chat.updated_at, Chat.created_at,
            ).where(Chat.id.in_(ids), Chat.user_id == user_id))
            return [ChatTitleIdResponse.model_validate(row._mapping) for row in rows]

    def get_chat_title_id_list_by_user_id(
        self,
        user_id: str,
        include_archived: bool = False,
        include_folders: bool = False,
        include_pinned: bool = False,
        skip: Optional[int] = None,
        limit: Optional[int] = None,
        db: Optional[Session] = None,
    ) -> list[ChatTitleIdResponse]:
        with get_db_context(db) as db:
            query = db.query(Chat).filter_by(user_id=user_id)

            if not include_folders:
                query = query.filter_by(folder_id=None)

            if not include_pinned:
                query = query.filter(or_(Chat.pinned == False, Chat.pinned == None))

            if not include_archived:
                query = query.filter_by(archived=False)

            query = query.order_by(Chat.updated_at.desc(), Chat.id).with_entities(
                Chat.id, Chat.title, Chat.updated_at, Chat.created_at
            )

            if skip:
                query = query.offset(skip)
            if limit:
                query = query.limit(limit)

            all_chats = query.all()

            # result has to be destructured from sqlalchemy `row` and mapped to a dict since the `ChatModel`is not the returned dataclass.
            return [
                ChatTitleIdResponse.model_validate(
                    {
                        "id": chat[0],
                        "title": chat[1],
                        "updated_at": chat[2],
                        "created_at": chat[3],
                    }
                )
                for chat in all_chats
            ]

    def get_chat_list_by_chat_ids(
        self,
        chat_ids: list[str],
        skip: int = 0,
        limit: int = 50,
        db: Optional[Session] = None,
    ) -> list[ChatModel]:
        with get_db_context(db) as db:
            all_chats = (
                db.query(Chat)
                .filter(Chat.id.in_(chat_ids))
                .filter_by(archived=False)
                .order_by(Chat.updated_at.desc())
                .all()
            )
            return [ChatModel.model_validate(chat) for chat in all_chats]

    def get_existing_chat_ids(
        self,
        chat_ids: list[str],
        user_id: Optional[str] = None,
        db: Optional[Session] = None,
    ) -> list[str]:
        """Return existing chat IDs, optionally restricted to one owner."""
        unique_ids = list(dict.fromkeys(chat_ids))
        if not unique_ids:
            return []

        with get_db_context(db) as db:
            query = db.query(Chat.id).filter(Chat.id.in_(unique_ids))
            if user_id is not None:
                query = query.filter(Chat.user_id == user_id)

            existing_ids = {row[0] for row in query.all()}
            return [chat_id for chat_id in unique_ids if chat_id in existing_ids]

    def get_chat_by_id(
        self, id: str, db: Optional[Session] = None
    ) -> Optional[ChatModel]:
        try:
            with get_db_context(db) as db:
                chat_item = db.get(Chat, id)
                if chat_item is None:
                    return None

                if self._sanitize_chat_row(chat_item):
                    db.commit()
                    db.refresh(chat_item)

                return ChatModel.model_validate(chat_item)
        except Exception:
            return None

    def get_chat_by_share_id(
        self, id: str, db: Optional[Session] = None
    ) -> Optional[ChatModel]:
        try:
            with get_db_context(db) as db:
                # it is possible that the shared link was deleted. hence,
                # we check if the chat is still shared by checking if a chat with the share_id exists
                chat = db.query(Chat).filter_by(share_id=id).first()

                if chat:
                    return self.get_chat_by_id(id, db=db)
                else:
                    return None
        except Exception:
            return None

    def get_shared_chat_metadata_by_share_id(
        self, id: str, db: Optional[Session] = None,
    ) -> Optional[ChatModel]:
        """Authorize assets without deserializing the shared transcript again."""
        with get_db_context(db) as db:
            source = db.query(Chat.id).filter_by(share_id=id).first()
            if source is None:
                return None
            return self.get_chat_metadata_by_id_and_user_id(id, f"shared-{source.id}", db=db)

    def get_chat_by_id_and_user_id(
        self, id: str, user_id: str, db: Optional[Session] = None, *, max_payload_chars: Optional[int] = None
    ) -> Optional[ChatModel]:
        try:
            with get_db_context(db) as db:
                if max_payload_chars is not None:
                    # Inspect size in SQL before the ORM deserializes an old transcript.
                    size = db.query(func.length(Chat.chat.cast(Text))).filter(Chat.id == id, Chat.user_id == user_id).scalar()
                    if size is not None and size > max_payload_chars:
                        raise ValueError("Conversation is too large to preview")
                chat = db.query(Chat).filter_by(id=id, user_id=user_id).first()
                if chat is None:
                    return None
                return ChatModel.model_validate(chat)
        except ValueError:
            if max_payload_chars is not None:
                raise
            return None
        except Exception:
            return None

    def get_chat_owner_id(
        self, id: str, db: Optional[Session] = None
    ) -> Optional[str]:
        """Read a route's owner without loading its conversation contents."""
        with get_db_context(db) as db:
            return db.query(Chat.user_id).filter(Chat.id == id).scalar()

    def get_chat_location_by_id_and_user_id(
        self, id: str, user_id: str, db: Optional[Session] = None
    ) -> Optional[ChatLocationResponse]:
        """Locate an owned sidebar entry without reading its transcript."""
        with get_db_context(db) as db:
            row = db.execute(
                select(Chat.id, Chat.title, Chat.created_at, Chat.updated_at,
                       Chat.folder_id, Chat.pinned, Chat.archived)
                .where(Chat.id == id, Chat.user_id == user_id)
                .execution_options(autoflush=False)
            ).mappings().one_or_none()
            if row is None:
                return None
            return ChatLocationResponse.model_validate({**row, "pinned": bool(row["pinned"])})

    def get_chat_metadata_by_id_and_user_id(
        self, id: str, user_id: str, db: Optional[Session] = None
    ) -> Optional[ChatModel]:
        """Read owned chat metadata without loading or modifying its transcript."""
        payload_fields = (
            "title",
            "models",
            "model",
            "model_id",
            "agentPreset",
            "params",
            "wangh_surface",
            "wanghSurface",
            "harness_session_id",
            "dsh_session_id",
        )
        statement = (
            select(
                Chat.id,
                Chat.user_id,
                Chat.title,
                Chat.created_at,
                Chat.updated_at,
                Chat.share_id,
                Chat.archived,
                Chat.pinned,
                Chat.meta,
                Chat.folder_id,
                Chat.project_id,
                AgentSession.harness_session_id.label("native_session_id"),
                AgentSession.model_id.label("native_model_id"),
                AgentSession.context_state.label("native_context"),
                *(case(
                    (AgentSession.harness_session_id.is_(None), Chat.chat[key]),
                ).label(f"payload_{key}") for key in payload_fields),
            )
            .select_from(Chat)
            .outerjoin(AgentSession, and_(
                AgentSession.chat_id == Chat.id, AgentSession.user_id == Chat.user_id,
            ))
            .where(Chat.id == id, Chat.user_id == user_id)
            .execution_options(autoflush=False)
        )
        with get_db_context(db) as db:
            row = db.execute(statement).mappings().one_or_none()
            if row is None:
                return None
            metadata = dict(row)
            payload = {key: metadata.pop(f"payload_{key}") for key in payload_fields}
            session_id = metadata.pop("native_session_id")
            model_id = metadata.pop("native_model_id")
            context = metadata.pop("native_context") or {}
            if session_id:
                payload = {
                    "title": metadata["title"],
                    "models": [model_id] if model_id else [],
                    "wangh_surface": "dsh",
                    "harness_session_id": session_id,
                    "agentPreset": context.get("agent_preset"),
                }
            metadata["chat"] = {
                key: value for key, value in payload.items() if value is not None
            }
            return ChatModel.model_validate(metadata)

    def is_chat_owner(
        self, id: str, user_id: str, db: Optional[Session] = None
    ) -> bool:
        """
        Lightweight ownership check — uses EXISTS subquery instead of loading
        the full Chat row (which includes the potentially large JSON blob).
        """
        try:
            with get_db_context(db) as db:
                return db.query(
                    exists().where(and_(Chat.id == id, Chat.user_id == user_id))
                ).scalar()
        except Exception:
            return False

    def get_chat_folder_id(
        self, id: str, user_id: str, db: Optional[Session] = None
    ) -> Optional[str]:
        """
        Fetch only the folder_id column for a chat, without loading the full
        JSON blob. Returns None if chat doesn't exist or doesn't belong to user.
        """
        try:
            with get_db_context(db) as db:
                result = (
                    db.query(Chat.folder_id).filter_by(id=id, user_id=user_id).first()
                )
                return result[0] if result else None
        except Exception:
            return None

    def get_chats(
        self, skip: int = 0, limit: int = 50, db: Optional[Session] = None
    ) -> list[ChatModel]:
        with get_db_context(db) as db:
            all_chats = (
                db.query(Chat)
                # .limit(limit).offset(skip)
                .order_by(Chat.updated_at.desc())
            )
            return [ChatModel.model_validate(chat) for chat in all_chats]

    def get_chats_by_user_id(
        self,
        user_id: str,
        filter: Optional[dict] = None,
        skip: Optional[int] = None,
        limit: Optional[int] = None,
        db: Optional[Session] = None,
    ) -> ChatListResponse:
        with get_db_context(db) as db:
            query = db.query(Chat).filter_by(user_id=user_id)

            if filter:
                if filter.get("updated_at"):
                    query = query.filter(Chat.updated_at > filter.get("updated_at"))

                order_by = filter.get("order_by")
                direction = filter.get("direction")

                if order_by and direction:
                    if hasattr(Chat, order_by):
                        if direction.lower() == "asc":
                            query = query.order_by(
                                getattr(Chat, order_by).asc(), Chat.id
                            )
                        elif direction.lower() == "desc":
                            query = query.order_by(
                                getattr(Chat, order_by).desc(), Chat.id
                            )
                else:
                    query = query.order_by(Chat.updated_at.desc(), Chat.id)

            else:
                query = query.order_by(Chat.updated_at.desc(), Chat.id)

            total = query.count()

            if skip is not None:
                query = query.offset(skip)
            if limit is not None:
                query = query.limit(limit)

            all_chats = query.all()

            return ChatListResponse(
                **{
                    "items": [ChatModel.model_validate(chat) for chat in all_chats],
                    "total": total,
                }
            )

    def get_pinned_chats_by_user_id(
        self, user_id: str, db: Optional[Session] = None
    ) -> list[ChatTitleIdResponse]:
        with get_db_context(db) as db:
            all_chats = (
                db.query(Chat)
                .filter_by(user_id=user_id, pinned=True, archived=False)
                .order_by(Chat.updated_at.desc())
                .with_entities(Chat.id, Chat.title, Chat.updated_at, Chat.created_at)
            )
            return [
                ChatTitleIdResponse.model_validate(
                    {
                        "id": chat[0],
                        "title": chat[1],
                        "updated_at": chat[2],
                        "created_at": chat[3],
                    }
                )
                for chat in all_chats
            ]

    def get_archived_chats_by_user_id(
        self, user_id: str, db: Optional[Session] = None
    ) -> list[ChatModel]:
        with get_db_context(db) as db:
            all_chats = (
                db.query(Chat)
                .filter_by(user_id=user_id, archived=True)
                .order_by(Chat.updated_at.desc())
            )
            return [ChatModel.model_validate(chat) for chat in all_chats]

    def get_harness_search_sessions(
        self, user_id: str, *, archived: bool | None = False, search_text: str = ""
    ) -> list[dict]:
        with get_db() as db:
            parsed = parse_chat_search(search_text)
            if archived is not None and not parsed.values("archived:"):
                parsed = parse_chat_search(search_text + f" archived:{str(archived).lower()}")
            rows = _chat_search_scope(db, user_id, parsed, include_archived=archived is None).with_entities(
                Chat.id, AgentSession.harness_session_id, AgentSession.context_state,
                Chat.chat["wangh_surface"].as_string(), Chat.chat["wanghSurface"].as_string(),
                Chat.chat["harness_session_id"].as_string(), Chat.chat["dsh_session_id"].as_string(),
            ).join(AgentSession, and_(
                AgentSession.chat_id == Chat.id, AgentSession.user_id == Chat.user_id
            ))
            rows = rows.all()
            return [
                {"chat_id": chat_id, "session_id": session_id, "context_state": state}
                for chat_id, session_id, state, surface, camel_surface, harness_id, dsh_id in rows
                if has_explicit_dsh_binding({
                    "wangh_surface": surface, "wanghSurface": camel_surface,
                    "harness_session_id": harness_id, "dsh_session_id": dsh_id,
                })
            ]

    def get_chats_by_user_id_and_search_text(
        self,
        user_id: str,
        search_text: str,
        include_archived: bool = False,
        skip: int = 0,
        limit: Optional[int] = 60,
        db: Optional[Session] = None,
        matched_chat_ids: Optional[list[str]] = None,
        matched_term_ids: Optional[dict[str, list[str]]] = None,
        matched_phrase_ids: Optional[list[str]] = None,
        ids_only: bool = False,
    ) -> list[ChatModel] | list[ChatTitleIdResponse] | list[str]:
        parsed = parse_chat_search(search_text)
        with get_db_context(db) as db:
            query = _chat_search_scope(db, user_id, parsed, include_archived)
            dialect = db.bind.dialect.name
            if parsed.phrase:
                def content_match(value, key):
                    pattern = f"%{literal_like(value.lower())}%"
                    return or_(
                        Chat.title.ilike(pattern, escape="\\"),
                        text(_search_content_sql(dialect, key)).bindparams(**{key: pattern}),
                    )

                phrase_match = or_(content_match(parsed.phrase, "search_phrase"), _search_id_match(dialect, matched_phrase_ids or [], "phrase_ids"))
                term_matches = [
                    or_(
                        content_match(term, f"search_term_{index}"),
                        _search_id_match(dialect, (matched_term_ids or {}).get(term, []), f"term_ids_{index}"),
                    )
                    for index, term in enumerate(parsed.terms)
                ]
                query = query.filter(or_(and_(*term_matches), _search_id_match(dialect, matched_chat_ids or [], "matched_ids")))
                query = query.order_by(case((phrase_match, 0), else_=1))
            query = query.order_by(Chat.updated_at.desc(), Chat.id)
            if ids_only:
                return [row.id for row in query.with_entities(Chat.id).offset(skip).limit(limit).all()]
            if not parsed.phrase:
                return [ChatTitleIdResponse(
                    id=row.id, title=row.title, created_at=row.created_at, updated_at=row.updated_at,
                ) for row in query.with_entities(Chat.id, Chat.title, Chat.created_at, Chat.updated_at).offset(skip).limit(limit)]
            return [ChatModel.model_validate(chat) for chat in query.offset(skip).limit(limit).all()]

    def get_search_result_page(self, user_id: str, search_text: str, chat_ids: list[str]) -> list[ChatModel]:
        if not chat_ids:
            return []
        with get_db() as db:
            query = _chat_search_scope(db, user_id, parse_chat_search(search_text))
            records = {chat.id: ChatModel.model_validate(chat) for chat in query.filter(Chat.id.in_(chat_ids))}
            return [records[chat_id] for chat_id in chat_ids if chat_id in records]

    def get_search_message_contents(
        self, user_id: str, chat_ids: list[str], search_text: str, db: Optional[Session] = None
    ) -> dict[str, object]:
        parsed = parse_chat_search(search_text)
        if not chat_ids or not parsed.terms:
            return {}
        with get_db_context(db) as db:
            content = literal_column(_search_message_text_sql(db.bind.dialect.name, "chat_message.content"))
            ranked = db.query(
                ChatMessage.chat_id, ChatMessage.content,
                func.row_number().over(
                    partition_by=ChatMessage.chat_id, order_by=ChatMessage.created_at.desc()
                ).label("position"),
            ).filter(
                ChatMessage.user_id == user_id, ChatMessage.chat_id.in_(chat_ids),
                or_(*(content.ilike(f"%{literal_like(term)}%", escape="\\") for term in parsed.terms)),
            ).subquery()
            return {row.chat_id: row.content for row in db.query(ranked).filter(ranked.c.position == 1)}


    def get_chats_by_folder_id_and_user_id(
        self,
        folder_id: str,
        user_id: str,
        skip: int = 0,
        limit: int = 60,
        db: Optional[Session] = None,
    ) -> list[ChatModel]:
        with get_db_context(db) as db:
            query = db.query(Chat).filter_by(folder_id=folder_id, user_id=user_id)
            query = query.filter(or_(Chat.pinned == False, Chat.pinned == None))
            query = query.filter_by(archived=False)

            query = query.order_by(Chat.updated_at.desc(), Chat.id)

            if skip:
                query = query.offset(skip)
            if limit:
                query = query.limit(limit)

            all_chats = query.all()
            return [ChatModel.model_validate(chat) for chat in all_chats]

    def count_chats_by_folder_id(self, user_id: str, db: Optional[Session] = None) -> dict[str, int]:
        """Count each folder's sidebar conversations (same filter as the folder list)."""
        with get_db_context(db) as db:
            rows = (
                db.query(Chat.folder_id, func.count(Chat.id))
                .filter(Chat.user_id == user_id, Chat.folder_id.isnot(None))
                .filter(or_(Chat.pinned == False, Chat.pinned == None))
                .filter_by(archived=False)
                .group_by(Chat.folder_id)
                .all()
            )
            return {folder_id: count for folder_id, count in rows}

    def get_chats_by_folder_ids_and_user_id(
        self, folder_ids: list[str], user_id: str, db: Optional[Session] = None
    ) -> list[ChatModel]:
        with get_db_context(db) as db:
            query = db.query(Chat).filter(
                Chat.folder_id.in_(folder_ids), Chat.user_id == user_id
            )
            query = query.filter(or_(Chat.pinned == False, Chat.pinned == None))
            query = query.filter_by(archived=False)

            query = query.order_by(Chat.updated_at.desc())

            all_chats = query.all()
            return [ChatModel.model_validate(chat) for chat in all_chats]

    def update_chat_folder_id_by_id_and_user_id(
        self,
        id: str,
        user_id: str,
        folder_id: Optional[str],
        db: Optional[Session] = None,
        *,
        workspace_roots: Optional[list[str]] = None,
        workspace_imported_root: Optional[str] = None,
        workspace_private_root: Optional[str] = None,
        replace_private_root: bool = False,
    ) -> Optional[ChatModel]:
        """Move one owned chat; ``None`` only when the caller does not own it.

        History roots are merged under the session lock, so a concurrent
        release cannot drop an address another move recorded. Database
        errors propagate instead of reading as a missing conversation.
        """
        from open_webui.utils.agent_workspace import normalize_workspace_root

        def valid(roots):
            for root in roots:
                try:
                    yield normalize_workspace_root(root)
                except ValueError:
                    continue  # A stale invalid entry must not block every move.

        with get_db_context(db) as db:
            chat = db.query(Chat).filter(Chat.id == id, Chat.user_id == user_id).with_for_update().first()
            if chat is None:
                return None
            chat.folder_id = folder_id
            chat.updated_at = int(time.time())
            chat.pinned = False
            if folder_id is not None:
                chat.archived = False

            session = db.query(AgentSession).filter(
                AgentSession.chat_id == id, AgentSession.user_id == user_id,
            ).with_for_update().first()
            if session is not None:
                state = dict(session.context_state or {})
                if workspace_roots is not None:
                    current = state.get("workspace_roots")
                    state["workspace_roots"] = list(dict.fromkeys(valid([
                        *(current if isinstance(current, list) else []), *workspace_roots,
                    ])))
                if workspace_private_root is not None and (
                    replace_private_root or not state.get("workspace_private_root")
                ):
                    # A chat's private directory never changes once assigned,
                    # except to drop one inherited from another conversation.
                    state["workspace_private_root"] = normalize_workspace_root(workspace_private_root)
                if workspace_imported_root is not None:
                    state["workspace_imported_root"] = normalize_workspace_root(workspace_imported_root)
                elif folder_id != state.get("workspace_folder_id"):
                    state.pop("workspace_imported_root", None)
                state["workspace_folder_selected"] = True
                if folder_id is None:
                    state.pop("workspace_folder_id", None)
                else:
                    state["workspace_folder_id"] = folder_id
                session.context_state = state
                session.context_version += 1
                session.updated_at = int(time.time() * 1000)
            db.commit()
            db.refresh(chat)
            return ChatModel.model_validate(chat)

    def get_chat_tags_by_id_and_user_id(
        self, id: str, user_id: str, db: Optional[Session] = None
    ) -> list[TagModel]:
        with get_db_context(db) as db:
            chat = db.get(Chat, id)
            tag_ids = chat.meta.get("tags", [])
            return Tags.get_tags_by_ids_and_user_id(tag_ids, user_id, db=db)

    def get_chat_list_by_user_id_and_tag_name(
        self,
        user_id: str,
        tag_name: str,
        skip: int = 0,
        limit: int = 50,
        db: Optional[Session] = None,
    ) -> list[ChatModel]:
        with get_db_context(db) as db:
            query = db.query(Chat).filter_by(user_id=user_id)
            tag_id = tag_name.replace(" ", "_").lower()

            log.info(f"DB dialect name: {db.bind.dialect.name}")
            if db.bind.dialect.name == "sqlite":
                # SQLite JSON1 querying for tags within the meta JSON field
                query = query.filter(
                    text(
                        f"EXISTS (SELECT 1 FROM json_each(Chat.meta, '$.tags') WHERE json_each.value = :tag_id)"
                    )
                ).params(tag_id=tag_id)
            elif db.bind.dialect.name == "postgresql":
                # PostgreSQL JSON query for tags within the meta JSON field (for `json` type)
                query = query.filter(
                    text(
                        "EXISTS (SELECT 1 FROM json_array_elements_text(Chat.meta->'tags') elem WHERE elem = :tag_id)"
                    )
                ).params(tag_id=tag_id)
            else:
                raise NotImplementedError(
                    f"Unsupported dialect: {db.bind.dialect.name}"
                )

            all_chats = query.all()
            log.debug(f"all_chats: {all_chats}")
            return [ChatModel.model_validate(chat) for chat in all_chats]

    def add_chat_tag_by_id_and_user_id_and_tag_name(
        self, id: str, user_id: str, tag_name: str, db: Optional[Session] = None
    ) -> Optional[ChatModel]:
        tag_id = tag_name.replace(" ", "_").lower()
        Tags.ensure_tags_exist([tag_name], user_id, db=db)
        try:
            with get_db_context(db) as db:
                chat = db.get(Chat, id)
                if tag_id not in chat.meta.get("tags", []):
                    chat.meta = {
                        **chat.meta,
                        "tags": list(set(chat.meta.get("tags", []) + [tag_id])),
                    }
                db.commit()
                db.refresh(chat)
                return ChatModel.model_validate(chat)
        except Exception:
            return None

    def count_chats_by_tag_name_and_user_id(
        self, tag_name: str, user_id: str, db: Optional[Session] = None
    ) -> int:
        with get_db_context(db) as db:
            query = db.query(Chat).filter_by(user_id=user_id, archived=False)
            tag_id = tag_name.replace(" ", "_").lower()

            if db.bind.dialect.name == "sqlite":
                query = query.filter(
                    text(
                        "EXISTS (SELECT 1 FROM json_each(Chat.meta, '$.tags') WHERE json_each.value = :tag_id)"
                    )
                ).params(tag_id=tag_id)
            elif db.bind.dialect.name == "postgresql":
                query = query.filter(
                    text(
                        "EXISTS (SELECT 1 FROM json_array_elements_text(Chat.meta->'tags') elem WHERE elem = :tag_id)"
                    )
                ).params(tag_id=tag_id)
            else:
                raise NotImplementedError(
                    f"Unsupported dialect: {db.bind.dialect.name}"
                )

            return query.count()

    def delete_orphan_tags_for_user(
        self,
        tag_ids: list[str],
        user_id: str,
        threshold: int = 0,
        db: Optional[Session] = None,
    ) -> None:
        """Delete tag rows from *tag_ids* that appear in at most *threshold*
        non-archived chats for *user_id*.  One query to find orphans, one to
        delete them.

        Use threshold=0 after a tag is already removed from a chat's meta.
        Use threshold=1 when the chat itself is about to be deleted (the
        referencing chat still exists at query time).
        """
        if not tag_ids:
            return
        with get_db_context(db) as db:
            orphans = []
            for tag_id in tag_ids:
                count = self.count_chats_by_tag_name_and_user_id(tag_id, user_id, db=db)
                if count <= threshold:
                    orphans.append(tag_id)
            Tags.delete_tags_by_ids_and_user_id(orphans, user_id, db=db)

    def count_chats_by_folder_id_and_user_id(
        self, folder_id: str, user_id: str, db: Optional[Session] = None
    ) -> int:
        with get_db_context(db) as db:
            query = db.query(Chat).filter_by(user_id=user_id)

            query = query.filter_by(folder_id=folder_id)
            count = query.count()

            log.info(f"Count of chats for folder '{folder_id}': {count}")
            return count

    def delete_tag_by_id_and_user_id_and_tag_name(
        self, id: str, user_id: str, tag_name: str, db: Optional[Session] = None
    ) -> bool:
        try:
            with get_db_context(db) as db:
                chat = db.get(Chat, id)
                tags = chat.meta.get("tags", [])
                tag_id = tag_name.replace(" ", "_").lower()

                tags = [tag for tag in tags if tag != tag_id]
                chat.meta = {
                    **chat.meta,
                    "tags": list(set(tags)),
                }
                db.commit()
                return True
        except Exception:
            return False

    def delete_all_tags_by_id_and_user_id(
        self, id: str, user_id: str, db: Optional[Session] = None
    ) -> bool:
        try:
            with get_db_context(db) as db:
                chat = db.get(Chat, id)
                chat.meta = {
                    **chat.meta,
                    "tags": [],
                }
                db.commit()

                return True
        except Exception:
            return False

    def delete_chat_by_id(self, id: str, db: Optional[Session] = None) -> bool:
        return self.delete_chat_by_id_result(id, db=db) == "deleted"

    def delete_chat_by_id_result(
        self, id: str, db: Optional[Session] = None
    ) -> str:
        try:
            with get_db_context(db) as db:
                if not db.query(Chat.id).filter_by(id=id).first():
                    return "missing"
                self._delete_chat_rows(db, [id])
                return "deleted"
        except Exception:
            log.exception("Could not delete chat %s", id)
            return "failed"

    def delete_chat_by_id_and_user_id(
        self, id: str, user_id: str, db: Optional[Session] = None
    ) -> bool:
        return self.delete_chat_by_id_and_user_id_result(id, user_id, db=db) == "deleted"

    def delete_chat_by_id_and_user_id_result(
        self, id: str, user_id: str, db: Optional[Session] = None
    ) -> str:
        try:
            with get_db_context(db) as db:
                if not db.query(Chat.id).filter_by(id=id, user_id=user_id).first():
                    return "missing"
                self._delete_chat_rows(db, [id])
                return "deleted"
        except Exception:
            log.exception("Could not delete chat %s", id)
            return "failed"

    def _delete_chat_rows(self, db: Session, chat_ids: list[str]) -> None:
        from open_webui.models.cleanup import enqueue_conversation_workspaces, remove_unreferenced_files

        if not chat_ids:
            return
        rows = db.query(
            Chat.id, Chat.user_id, Chat.project_id, AgentSession.context_state,
            AgentSession.harness_session_id,
        ).outerjoin(AgentSession, and_(AgentSession.chat_id == Chat.id, AgentSession.user_id == Chat.user_id)).filter(
            or_(Chat.id.in_(chat_ids), Chat.user_id.in_([f"shared-{id}" for id in chat_ids]))
        ).order_by(Chat.id).with_for_update(of=Chat).all()
        from open_webui.models.library import detach_paper_chats
        from open_webui.models.users import detach_writing_chats

        detach_paper_chats(db, rows)
        detach_writing_chats(db, rows)
        enqueue_conversation_workspaces(db, rows)
        ids = list({row.id for row in rows})
        retained = db.query(ChatFile.file_id, ChatFile.user_id, FileRecord.user_id.label("file_owner")).join(
            FileRecord, FileRecord.id == ChatFile.file_id,
        ).filter(ChatFile.chat_id.in_(ids)).distinct()
        # A share retains owner originals but does not own their lifetime.
        # Only its copied artifacts may be deleted when that link is revoked.
        file_ids = [row.file_id for row in retained
                    if not row.user_id.startswith("shared-") or row.file_owner == row.user_id]
        # Native upload receipts can exist before a prompt creates a ChatFile.
        # Capture their ownership before chat deletion cascades to the sessions.
        for row in rows:
            if row.harness_session_id and not row.user_id.startswith("shared-"):
                file_ids.extend(record.id for record in db.query(FileRecord.id).filter(
                    FileRecord.user_id == row.user_id,
                    FileRecord.meta["data"]["native_session_id"].as_string() == row.harness_session_id,
                ))
        for offset in range(0, len(ids), 500):
            batch = ids[offset:offset + 500]
            db.query(ChatFile).filter(ChatFile.chat_id.in_(batch)).delete(synchronize_session=False)
            db.query(ChatMessage).filter(ChatMessage.chat_id.in_(batch)).delete(synchronize_session=False)
            db.query(Chat).filter(Chat.id.in_(batch)).delete(synchronize_session=False)
        remove_unreferenced_files(db, file_ids=file_ids, chat_ids=ids)
        from open_webui.models.user_memory import delete_memories_for_chats  # user-memory hook

        delete_memories_for_chats(db, ids)  # user-memory hook
        db.commit()

    def delete_expired_empty_draft_chats(
        self,
        *,
        before_seconds: int,
        limit: int = 128,
        db: Optional[Session] = None,
    ) -> int:
        """Remove only abandoned, never-used browser draft rows.

        A draft id is an internal namespace, not a general chat id.  Keep the
        predicate deliberately narrow so a materialized DSH conversation (or
        an imported chat that happens to contain a similar string) is never
        removed by housekeeping.
        """

        draft_id = re.compile(r"^draft-[0-9a-f]{32}$")
        with get_db_context(db) as db:
            candidates = (
                db.query(Chat)
                .filter(
                    Chat.id.like("draft-%"),
                    Chat.title == "New Chat",
                    Chat.updated_at < int(before_seconds),
                    Chat.share_id.is_(None),
                    Chat.folder_id.is_(None),
                    Chat.project_id.is_(None),
                )
                .order_by(Chat.updated_at.asc(), Chat.id.asc())
                .limit(max(1, int(limit)))
                .all()
            )
            removed = 0
            for item in candidates:
                if draft_id.fullmatch(str(item.id)) is None:
                    continue
                payload = item.chat if isinstance(item.chat, dict) else {}
                history = payload.get("history")
                history_messages = history.get("messages") if isinstance(history, dict) else None
                if history_messages:
                    continue
                if payload.get("messages") or payload.get("files"):
                    continue
                if db.query(ChatMessage.id).filter(ChatMessage.chat_id == item.id).first():
                    continue
                if db.query(ChatFile.id).filter(ChatFile.chat_id == item.id).first():
                    continue
                db.query(ChatMessage).filter(ChatMessage.chat_id == item.id).delete(
                    synchronize_session=False
                )
                db.query(ChatFile).filter(ChatFile.chat_id == item.id).delete(
                    synchronize_session=False
                )
                db.delete(item)
                removed += 1
            if removed:
                db.commit()
            return removed

    def delete_chats_by_user_id(
        self, user_id: str, db: Optional[Session] = None
    ) -> bool:
        return self.delete_chats_by_user_id_result(user_id, db=db) is not None

    def delete_chats_by_user_id_result(
        self, user_id: str, db: Optional[Session] = None
    ) -> list[str] | None:
        try:
            with get_db_context(db) as db:
                ids = [row.id for row in db.query(Chat.id).filter_by(user_id=user_id)]
                self._delete_chat_rows(db, ids)
                return ids
        except Exception:
            log.exception("Could not delete chats for user %s", user_id)
            return None

    def delete_and_list_chats_by_user_id(
        self, user_id: str, db: Optional[Session] = None
    ) -> list[str] | None:
        return self.delete_chats_by_user_id_result(user_id, db=db)

    def delete_chats_by_user_id_and_folder_id(
        self, user_id: str, folder_id: str, db: Optional[Session] = None
    ) -> bool:
        try:
            with get_db_context(db) as db:
                ids = [row.id for row in db.query(Chat.id).filter_by(user_id=user_id, folder_id=folder_id)]
                self._delete_chat_rows(db, ids)
                return True
        except Exception:
            log.exception("Could not delete chats for folder %s", folder_id)
            return False

    def move_chats_by_user_id_and_folder_id(
        self,
        user_id: str,
        folder_id: str,
        new_folder_id: Optional[str],
        db: Optional[Session] = None,
        *,
        released_root: Optional[str] = None,
    ) -> bool:
        try:
            with get_db_context(db) as db:
                ids = [row.id for row in db.query(Chat.id).filter_by(user_id=user_id, folder_id=folder_id)]
                db.query(Chat).filter_by(user_id=user_id, folder_id=folder_id).update(
                    {"folder_id": new_folder_id}
                )
                if ids:
                    # Released chats run in their new folder's root, or their
                    # own directories at the top level; the old folder root
                    # stays readable for their history. Chat.folder_id is
                    # authoritative, so a stale session folder never survives.
                    self._release_folder_sessions(
                        db, user_id, dict.fromkeys(ids, folder_id), {folder_id: released_root},
                        target_folder_id=new_folder_id,
                    )
                db.commit()

                return True
        except Exception:
            log.exception("Could not release chats from folder %s", folder_id)
            return False

    def delete_shared_chats_by_user_id(
        self, user_id: str, db: Optional[Session] = None
    ) -> bool:
        try:
            with get_db_context(db) as db:
                chats_by_user = db.query(Chat.id).filter_by(user_id=user_id).all()
                shared_chat_ids = [f"shared-{chat.id}" for chat in chats_by_user]

                ids = [row.id for row in db.query(Chat.id).filter(Chat.user_id.in_(shared_chat_ids))]
                self._delete_chat_rows(db, ids)

                return True
        except Exception:
            return False

    def insert_chat_files(
        self,
        chat_id: str,
        message_id: str,
        file_ids: list[str],
        user_id: str,
        db: Optional[Session] = None,
    ) -> Optional[list[ChatFileModel]]:
        if not file_ids:
            return None

        try:
            with get_db_context(db) as db:
                existing = {
                    row.file_id
                    for row in db.query(ChatFile.file_id).filter_by(chat_id=chat_id)
                }
                file_ids = [
                    file_id for file_id in dict.fromkeys(file_ids)
                    if file_id and file_id not in existing
                ]
                if not file_ids:
                    return []
                now = int(time.time())

                chat_files = [
                    ChatFileModel(
                        id=str(uuid.uuid4()),
                        user_id=user_id,
                        chat_id=chat_id,
                        message_id=message_id,
                        file_id=file_id,
                        created_at=now,
                        updated_at=now,
                    )
                    for file_id in file_ids
                ]

                results = [
                    ChatFile(**chat_file.model_dump()) for chat_file in chat_files
                ]

                db.add_all(results)
                db.commit()

                return chat_files
        except Exception:
            return None

    def get_chat_files_by_chat_id_and_message_id(
        self, chat_id: str, message_id: str, db: Optional[Session] = None
    ) -> list[ChatFileModel]:
        with get_db_context(db) as db:
            all_chat_files = (
                db.query(ChatFile)
                .filter_by(chat_id=chat_id, message_id=message_id)
                .order_by(ChatFile.created_at.asc())
                .all()
            )
            return [
                ChatFileModel.model_validate(chat_file) for chat_file in all_chat_files
            ]

    def delete_chat_file(
        self, chat_id: str, file_id: str, db: Optional[Session] = None
    ) -> bool:
        try:
            with get_db_context(db) as db:
                db.query(ChatFile).filter_by(chat_id=chat_id, file_id=file_id).delete()
                db.commit()
                return True
        except Exception:
            return False

    def get_shared_chats_by_file_id(
        self, file_id: str, db: Optional[Session] = None
    ) -> list[ChatModel]:
        with get_db_context(db) as db:
            # Join Chat and ChatFile tables to get shared chats associated with the file_id
            all_chats = (
                db.query(Chat)
                .join(ChatFile, Chat.id == ChatFile.chat_id)
                .filter(ChatFile.file_id == file_id, Chat.share_id.isnot(None))
                .all()
            )

            result = []
            for chat in all_chats:
                # Native sharing grants only the frozen asset manifest through
                # the share route, not every later upload linked to its source.
                if has_explicit_dsh_binding(chat.chat):
                    continue
                snapshot_version = db.query(Chat.meta["shared_snapshot"]["version"].as_integer()).filter_by(id=chat.share_id).scalar()
                if snapshot_version is not None:
                    continue
                result.append(ChatModel.model_validate(chat))
            return result


Chats = ChatTable()
