"""Bounded, resumable recycle-bin maintenance through the storage manager."""

import asyncio
import logging
import hashlib
import time
from pathlib import PurePosixPath
from types import SimpleNamespace

from sqlalchemy import JSON, literal, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from open_webui.internal.db import get_db
from open_webui.models.agents import AgentSession
from open_webui.models.chats import Chat, ChatFile
from open_webui.models.cleanup import CleanupJob
from open_webui.models.files import File
from open_webui.models.storage import StorageLedger, StorageObject, STORAGE_DELETED
from open_webui.models.users import User
from open_webui.utils.agent_terminal import _maintenance_connections, maintain_agent_terminal_trash
from open_webui.utils.agent_workspace import (
    AGENT_CONVERSATION_WORKSPACE_DIRECTORY,
    AGENT_WORKSPACE_ROOT,
    conversation_execution_root,
    conversation_workspace_path,
    normalize_workspace_root,
)

log = logging.getLogger(__name__)
TRASH_JOB_PREFIX = "trash-retention:"
TRASH_SWEEP_INTERVAL = 24 * 60 * 60


def _owner_exists(user_id: str) -> bool:
    with get_db() as db:
        return db.query(User.id).filter_by(id=user_id).first() is not None


def schedule_trash_retention_jobs() -> None:
    """One durable, daily cursor per owner; conflicts preserve existing leases."""
    now = int(time.time())
    with get_db() as db:
        insert = sqlite_insert if db.get_bind().dialect.name == "sqlite" else pg_insert
        statement = insert(CleanupJob).from_select(
            ["id", "kind", "payload", "created_at", "available_at", "attempts", "lease_until"],
            select(
                literal(TRASH_JOB_PREFIX) + User.id, literal("trash-retention"),
                literal({}, type_=JSON), literal(now), literal(now), literal(0), literal(0),
            ).where(User.id.is_not(None)),
        ).on_conflict_do_nothing(index_elements=["id"])
        db.execute(statement)
        db.commit()


def _live_references(user_id: str):
    """Use the same workspace, upload and branch associations as the file UI."""
    with get_db() as db:
        if db.query(User.id).filter_by(id=user_id).first() is None:
            return None
        rows = db.query(
            Chat.id, Chat.project_id, AgentSession.harness_session_id,
            AgentSession.context_state, AgentSession.status, AgentSession.current_run_id,
        ).outerjoin(AgentSession, (AgentSession.chat_id == Chat.id) & (AgentSession.user_id == user_id)).filter(
            Chat.user_id == user_id,
        ).all()
        live_chats = {row.id for row in rows}
        linked_files = {
            row.file_id for row in db.query(ChatFile.file_id).join(Chat, Chat.id == ChatFile.chat_id).filter(Chat.user_id == user_id)
        }
        protected = set()
        roots = set()
        sessions = []
        private = PurePosixPath(AGENT_WORKSPACE_ROOT, AGENT_CONVERSATION_WORKSPACE_DIRECTORY)
        for row in rows:
            state = row.context_state or {}
            root = conversation_workspace_path(row.project_id, user_id, row.id, workspace_root=state.get("workspace_root"))
            roots.add(root)
            # A moved or branched chat runs in its own private directory.
            execution = conversation_execution_root(row.project_id, user_id, row.id, state)
            roots.add(execution)
            if state.get("workspace_private_root"):
                private_root = normalize_workspace_root(state["workspace_private_root"])
                roots.add(private_root)
                protected.add(private_root)
            if PurePosixPath(execution).is_relative_to(private):
                protected.add(execution)
            # Private branches share the original directory. A running session
            # may not have flushed its newest attachment references yet.
            if PurePosixPath(root).is_relative_to(private) or row.current_run_id or row.status in {"running", "queued"}:
                protected.add(root)
            if row.harness_session_id:
                sessions.append({"chat_id": row.id, "session_id": row.harness_session_id,
                                 "context_state": {**state, "workspace_root": root}})

        def remember(root, path):
            if isinstance(root, str) and isinstance(path, str):
                protected.add(normalize_workspace_root(str(PurePosixPath(root, path))))

        for record in db.query(File.id, File.meta, File.path).filter(File.user_id == user_id).yield_per(128):
            metadata = record.meta or {}
            data = metadata.get("data") or {}
            linked = record.id in linked_files or data.get("chat_id") in live_chats
            if linked:
                for key in ("workspace", "library"):
                    location = metadata.get(key) or {}
                    remember(location.get("root"), location.get("path"))
                if record.path and record.path.startswith(AGENT_WORKSPACE_ROOT + "/"):
                    protected.add(normalize_workspace_root(record.path))
            for destination, entry in (data.get("destinations") or {}).items():
                chat_id, _, root = destination.partition(":")
                if root and (linked or chat_id in live_chats):
                    remember(root, entry.get("path"))
        return protected, roots, sessions


ORPHAN_GRACE_MS = 7 * 24 * 60 * 60 * 1000


def _live_workspace_roots(user_id: str) -> set[PurePosixPath] | None:
    """Every directory a chat, branch, folder, project or file record may still use."""
    from open_webui.models.folders import Folders, folder_workspace_bindings
    from open_webui.utils.agent_workspace import general_workspace_path, project_workspace_path

    live: set[str] = {general_workspace_path(user_id)}

    def add(value):
        if isinstance(value, str) and value:
            try:
                live.add(normalize_workspace_root(value))
            except ValueError:
                pass

    with get_db() as db:
        if db.query(User.id).filter_by(id=user_id).first() is None:
            return None
        sessions = db.query(AgentSession.chat_id, AgentSession.project_id, AgentSession.context_state).filter(
            AgentSession.user_id == user_id).all()
        for chat in db.query(Chat.id, Chat.project_id).filter(Chat.user_id == user_id):
            try:
                add(conversation_workspace_path(chat.project_id, user_id, chat.id))
            except ValueError:
                return None
        for row in sessions:
            state = {} if row.context_state is None else row.context_state
            if not isinstance(state, dict):
                return None  # An unreadable session may name any directory.
            add(state.get("workspace_root"))
            add(state.get("workspace_private_root"))
            add(state.get("workspace_imported_root"))
            for root in state.get("workspace_roots") or []:
                add(root)
            if row.chat_id:
                try:
                    add(conversation_execution_root(row.project_id, user_id, row.chat_id, state))
                except ValueError:
                    return None
        for record in db.query(File.meta).filter(File.user_id == user_id).yield_per(128):
            metadata = record.meta or {}
            for key in ("workspace", "library"):
                add((metadata.get(key) or {}).get("root"))
            for destination in ((metadata.get("data") or {}).get("destinations") or {}):
                add(destination.partition(":")[2])
    for binding in folder_workspace_bindings(Folders.get_folders_by_user_id(user_id) or []).values():
        add(binding.root)
        if binding.project_id is not None:
            add(project_workspace_path(binding.project_id))
    return {PurePosixPath(root) for root in live}


def _orphan_directories(entries: list[dict], live: set[PurePosixPath], now_ms: int) -> list[str]:
    """Pick listed directories that no live root equals, contains or lies inside."""
    orphans = []
    for entry in entries:
        path, modified = entry.get("path"), entry.get("modified")
        if not isinstance(path, str) or not isinstance(modified, int) or now_ms - modified < ORPHAN_GRACE_MS:
            continue
        target = PurePosixPath(AGENT_WORKSPACE_ROOT, path)
        if any(root == target or root.is_relative_to(target) or target.is_relative_to(root) for root in live):
            continue
        orphans.append(path)
    return orphans


async def _recycle_orphans(user_id: str, connections) -> None:
    from open_webui.utils.agent_terminal import maintain_agent_terminal_orphans

    for connection in connections:
        listing = await maintain_agent_terminal_orphans(connection, user_id, "list")
        entries = listing.get("entries")
        if not isinstance(entries, list) or not entries:
            continue
        # Read the live set after listing so a directory created meanwhile is either
        # too recent to qualify or already referenced.
        live = await asyncio.to_thread(_live_workspace_roots, user_id)
        if live is None:
            return
        orphans = _orphan_directories(entries, live, int(time.time() * 1000))[:32]
        if orphans:
            await maintain_agent_terminal_orphans(connection, user_id, "recycle", paths=orphans)


async def _unreferenced_entries(user_id: str, entries: list[dict], references) -> list[dict]:
    from open_webui.routers.chats import _search_harness_chats

    protected, roots, sessions = references
    protected = [PurePosixPath(path) for path in protected]
    roots = [PurePosixPath(path) for path in roots]
    eligible = []
    for entry in entries:
        if entry.get("purged"):
            eligible.append(entry)
            continue
        target = PurePosixPath(normalize_workspace_root(str(PurePosixPath(AGENT_WORKSPACE_ROOT, entry["original_path"]))))
        if any(target.is_relative_to(path) or path.is_relative_to(target) for path in protected) or any(
            root.is_relative_to(target) for root in roots
        ):
            continue
        partial = set()
        # Reuse the owner-scoped native search index for references in project
        # chats. Incomplete searches retain the bytes for the next daily pass.
        matched = await asyncio.wait_for(_search_harness_chats(
            user_id, target.name, archived=None, workspace_path=str(target),
            sessions=sessions, partial=partial,
        ), timeout=30)
        if not matched and not partial:
            eligible.append(entry)
    return eligible


def _record_purged(user_id: str, trash_ids: list[str]) -> None:
    if not trash_ids:
        return
    with get_db() as db:
        workspaces = [row.workspace_id for row in db.query(StorageObject.workspace_id).filter(
            StorageObject.user_id == user_id, StorageObject.status == STORAGE_DELETED,
            StorageObject.metadata_json["trash_id"].as_string().in_(trash_ids),
        ).distinct()]
    for workspace_id in workspaces:
        StorageLedger.purge_deleted(user_id=user_id, workspace_id=workspace_id, trash_ids=trash_ids)


async def process_trash_retention(app, job: dict) -> None:
    user_id = job["id"].removeprefix(TRASH_JOB_PREFIX)
    if not await asyncio.to_thread(_owner_exists, user_id):
        job["repeat_after"] = None
        return
    references = None
    connections = _maintenance_connections(SimpleNamespace(app=app))
    if not connections:
        raise RuntimeError("No storage manager is configured for trash retention")
    cursors = dict(job["payload"].get("cursors") or {})
    if not cursors:
        # Once per daily pass: unused directories enter the recycle bin, whose
        # 30-day retention below owns their final deletion.
        try:
            await _recycle_orphans(user_id, connections)
        except Exception as error:
            # An older storage manager or an offline volume keeps its files.
            log.warning("Skipped unused workspace recycling for %s: %s", user_id, error)
    has_more = False
    for connection in connections:
        identity = hashlib.sha256(f"{connection[0]}:{connection[2]}".encode()).hexdigest()
        if cursors.get(identity) == "done":
            continue
        page = await maintain_agent_terminal_trash(connection, user_id, "list", after=cursors.get(identity, ""))
        entries = page.get("entries")
        if not isinstance(entries, list) or len(entries) > 32:
            raise RuntimeError("Invalid recycle bin page")
        eligible = []
        if entries:
            if references is None:
                references = await asyncio.to_thread(_live_references, user_id)
            if references is None:
                job["repeat_after"] = None
                return
            eligible = await _unreferenced_entries(user_id, entries, references)
        if eligible:
            result = await maintain_agent_terminal_trash(connection, user_id, "purge", entries=eligible)
            completed = result.get("completed")
            allowed = {entry["trash_id"] for entry in eligible}
            if not isinstance(completed, list) or any(value not in allowed for value in completed):
                raise RuntimeError("Invalid recycle bin cleanup result")
            await asyncio.to_thread(_record_purged, user_id, completed)
            await maintain_agent_terminal_trash(connection, user_id, "ack", entries=[{"trash_id": value} for value in completed])
        cursor = page.get("cursor")
        if cursor and cursor <= cursors.get(identity, ""):
            raise RuntimeError("Recycle bin scan did not advance")
        cursors[identity] = cursor or "done"
        has_more |= bool(cursor)
    job["payload"] = {"cursors": cursors} if has_more else {}
    job["repeat_after"] = 2 if has_more else TRASH_SWEEP_INTERVAL
