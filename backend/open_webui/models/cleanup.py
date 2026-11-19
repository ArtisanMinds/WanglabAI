"""Durable cleanup work committed with the records that relinquish files."""

import time
import uuid

from sqlalchemy import BigInteger, Column, Index, JSON, String, or_, select

from open_webui.internal.db import Base


class CleanupJob(Base):
    __tablename__ = "file_cleanup_job"

    id = Column(String, primary_key=True)
    kind = Column(String, nullable=False)
    payload = Column(JSON, nullable=False)
    created_at = Column(BigInteger, nullable=False)
    available_at = Column(BigInteger, nullable=False)
    attempts = Column(BigInteger, nullable=False, default=0)
    lease_until = Column(BigInteger, nullable=False, default=0)
    lease_token = Column(String, nullable=True)

    __table_args__ = (Index("ix_file_cleanup_due", "available_at", "lease_until"),)


def enqueue_cleanup(db, kind: str, payload: dict, *, delay: int = 0) -> None:
    now = int(time.time())
    db.add(CleanupJob(
        id=str(uuid.uuid4()), kind=kind, payload=payload,
        created_at=now, available_at=now + delay, attempts=0, lease_until=0,
    ))


def remove_unreferenced_files(db, *, file_ids=(), chat_ids=(), user_id=None) -> int:
    """Drop file records only after their final surviving chat link is gone."""
    from open_webui.models.chats import Chat, ChatFile
    from open_webui.models.files import File
    from open_webui.models.agents import AgentSession

    candidates = []
    if file_ids:
        candidates.append(File.id.in_(file_ids))
    if chat_ids:
        candidates.append(File.meta["data"]["chat_id"].as_string().in_(chat_ids))
    if user_id is not None:
        candidates.append(File.user_id == user_id)
    if not candidates:
        return 0
    linked = select(ChatFile.id).join(Chat, Chat.id == ChatFile.chat_id).where(ChatFile.file_id == File.id).exists()
    metadata_linked = select(Chat.id).where(Chat.id == File.meta["data"]["chat_id"].as_string()).exists()
    native_linked = select(AgentSession.id).where(
        AgentSession.user_id == File.user_id,
        AgentSession.harness_session_id == File.meta["data"]["native_session_id"].as_string(),
    ).exists()
    records = db.query(File.id, File.path).filter(
        or_(*candidates), ~linked, ~metadata_linked, ~native_linked,
    ).with_for_update().all()
    for record in records:
        if record.path:
            enqueue_cleanup(db, "file", {"path": record.path})
    ids = [record.id for record in records]
    for offset in range(0, len(ids), 500):
        db.query(File).filter(File.id.in_(ids[offset:offset + 500])).delete(synchronize_session=False)
    return len(records)


def enqueue_conversation_workspaces(db, chats) -> None:
    """Only private conversation roots may be removed with a chat."""
    from open_webui.models.agents import AgentSession
    from open_webui.utils.agent_workspace import (
        AGENT_CONVERSATION_WORKSPACE_DIRECTORY, AGENT_WORKSPACE_ROOT,
        conversation_execution_root, conversation_workspace_path, normalize_workspace_root,
    )

    removed_ids = {row.id for row in chats}
    owners = {row.user_id for row in chats if not row.user_id.startswith("shared-")}
    if not owners:
        return
    retained_roots = set()
    for row in db.query(AgentSession.user_id, AgentSession.chat_id, AgentSession.project_id,
                        AgentSession.context_state).filter(
        AgentSession.user_id.in_(owners),
        or_(AgentSession.chat_id.is_(None), ~AgentSession.chat_id.in_(removed_ids)),
    ):
        state = row.context_state or {}
        retained_roots.add((row.user_id, state.get("workspace_root")))
        retained_roots.add((row.user_id, state.get("workspace_private_root")))
        previous = state.get("workspace_roots")
        if isinstance(previous, list):
            retained_roots.update((row.user_id, root) for root in previous if isinstance(root, str))
        if row.chat_id:
            # A moved or branched chat runs in its own directory; keep it too.
            try:
                retained_roots.add((row.user_id, conversation_execution_root(
                    row.project_id, row.user_id, row.chat_id, state)))
            except ValueError:
                continue
    queued = set()
    prefix = f"{AGENT_WORKSPACE_ROOT}/{AGENT_CONVERSATION_WORKSPACE_DIRECTORY}/"
    for chat in chats:
        if chat.user_id not in owners:
            continue
        state = chat.context_state or {}
        try:
            roots = {
                conversation_workspace_path(chat.project_id, chat.user_id, chat.id,
                    workspace_root=state.get("workspace_root")),
                conversation_execution_root(chat.project_id, chat.user_id, chat.id, state),
            }
            if state.get("workspace_private_root"):
                roots.add(normalize_workspace_root(state["workspace_private_root"]))
            for root in state.get("workspace_roots") or []:
                try:
                    roots.add(normalize_workspace_root(root))
                except ValueError:
                    continue
        except ValueError:
            continue
        for root in sorted(roots):
            identity = (chat.user_id, root)
            if not root.startswith(prefix) or identity in retained_roots or identity in queued:
                continue
            queued.add(identity)
            enqueue_cleanup(db, "workspace", {"user_id": chat.user_id, "root": root}, delay=5)
