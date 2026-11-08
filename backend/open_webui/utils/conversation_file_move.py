"""Move a conversation's private files into the folder it joins.

Ownership rules (see wangh/deploy/audits/2026-11-06-chat-move-files.md):

* ``.wangh/chats/<sha>`` belongs to exactly one conversation.
* A folder or project root belongs to the folder; every chat in it shares it.

Moving a chat from no folder into a folder moves the top-level entries of its
private directory into the folder root (collisions become ``name (2)``).
Moving between folders, or out of a folder, moves nothing. Each moved entry is
recorded as ``workspace_moves`` in the session state so history links that name
the old absolute path still open the file at its new address.
"""

import asyncio
import json
import logging
import time
import uuid
from pathlib import PurePosixPath

from fastapi import HTTPException, Request
from sqlalchemy import and_, or_

from open_webui.models.agents import AgentSession, Agents
from open_webui.models.chats import Chat
from open_webui.utils.agent_workspace import (
    AGENT_CONVERSATION_WORKSPACE_DIRECTORY,
    AGENT_WORKSPACE_ATTACHMENTS_DIRECTORY,
    AGENT_WORKSPACE_ROOT,
    WORKSPACE_MOVES_KEY,
    conversation_execution_root,
    conversation_private_workspace_root,
    conversation_workspace_path,
    unique_entry_name,
    workspace_move_entries,
)

log = logging.getLogger(__name__)

MIGRATED_KEY = "workspace_files_migrated"
LEASE_KEY = "workspace_files_move_lease"
LEASE_SECONDS = 15 * 60
MIGRATION_RETRY_SECONDS = 60
_CHAT_ROOT_PREFIX = f"{AGENT_WORKSPACE_ROOT}/{AGENT_CONVERSATION_WORKSPACE_DIRECTORY}/"
_background: set[asyncio.Task] = set()
_running: set[tuple[str, str]] = set()
_next_attempt: dict[tuple[str, str], float] = {}


def _db():
    # Resolved at call time so tests that patch agent_files.get_db apply here.
    from open_webui.routers import agent_files

    return agent_files.get_db()


def _state(value) -> dict:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = None
    return dict(value) if isinstance(value, dict) else {}


def owned_private_root(user_id: str, chat_id: str, state: object) -> str | None:
    """Return the private directory only this conversation owns, or ``None``.

    Branches made before 0.9 could inherit their parent's private root; such
    a directory is never moved on the child's behalf, and a parent's
    directory is not moved while another unfiled chat still runs in it.
    """
    state = _state(state)
    try:
        root = conversation_private_workspace_root(user_id, chat_id, state)
    except ValueError:
        return None
    if not root.startswith(_CHAT_ROOT_PREFIX):
        return None
    own = conversation_workspace_path(None, user_id, chat_id)
    with _db() as db:
        rows = db.query(Chat.folder_id, Chat.project_id, AgentSession.chat_id, AgentSession.context_state).join(
            Chat, and_(Chat.id == AgentSession.chat_id, Chat.user_id == user_id),
        ).filter(
            AgentSession.user_id == user_id, AgentSession.chat_id != chat_id,
            or_(AgentSession.context_state["workspace_private_root"].as_string() == root,
                AgentSession.context_state["workspace_root"].as_string() == root),
        ).all()
    for row in rows:
        other = _state(row.context_state)
        if row.folder_id is None:
            try:
                if conversation_execution_root(row.project_id, user_id, row.chat_id, other) == root:
                    return None
            except ValueError:
                continue
        if root != own:
            return None
    return root


def _update_session(user_id: str, chat_id: str, update) -> object:
    with _db() as db:
        session = db.query(AgentSession).filter(
            AgentSession.user_id == user_id, AgentSession.chat_id == chat_id,
        ).with_for_update().first()
        if session is None:
            return None
        state = dict(session.context_state or {})
        result = update(state)
        if state != (session.context_state or {}):
            session.context_state = state
            session.updated_at = int(time.time() * 1000)
        db.commit()
        return result


def claim_file_move(user_id: str, chat_id: str, token: str, *, skip_migrated: bool = False) -> str:
    """Take this chat's move lease: ``claimed``, ``busy``, ``migrated`` or ``missing``."""
    def claim(state):
        if skip_migrated and state.get(MIGRATED_KEY) is True:
            return "migrated"
        lease = state.get(LEASE_KEY)
        now = time.time()
        if isinstance(lease, dict) and lease.get("token") != token and float(lease.get("until") or 0) > now:
            return "busy"
        state[LEASE_KEY] = {"token": token, "until": now + LEASE_SECONDS}
        return "claimed"

    return _update_session(user_id, chat_id, claim) or "missing"


def release_file_move(user_id: str, chat_id: str, token: str, moves: list[dict], *,
                      source_root: str | None, migrated: bool) -> None:
    """Record moved entries, optionally mark the chat migrated, and drop the lease.

    Other sessions whose native cwd is the moved directory (older branches)
    receive the same records, so their copied history links resolve too.
    """
    def merge(state):
        current = [{"from": a, "to": b, "root": c} for a, b, c in workspace_move_entries(state)]
        by_source = {item["from"]: item for item in [*current, *moves]}
        if moves:
            state[WORKSPACE_MOVES_KEY] = list(by_source.values())
        return state

    with _db() as db:
        filters = [AgentSession.chat_id == chat_id]
        if moves and source_root:
            filters.append(AgentSession.context_state["workspace_root"].as_string() == source_root)
        for session in db.query(AgentSession).filter(
            AgentSession.user_id == user_id, or_(*filters),
        ).order_by(AgentSession.id).with_for_update().all():
            state = merge(dict(session.context_state or {}))
            if session.chat_id == chat_id:
                if migrated:
                    state[MIGRATED_KEY] = True
                lease = state.get(LEASE_KEY)
                if isinstance(lease, dict) and lease.get("token") == token:
                    state.pop(LEASE_KEY, None)
            if state != (session.context_state or {}):
                session.context_state = state
                if moves:
                    session.context_version = (session.context_version or 0) + 1
                session.updated_at = int(time.time() * 1000)
        db.commit()


def _format_bytes(value: int) -> str:
    size = float(max(0, value))
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


async def move_conversation_files(request: Request, user, *, source_root: str, target, moves: list[dict],
                                  names: set[str] | None = None) -> None:
    """Move top-level entries of ``source_root`` into ``target.root``.

    ``moves`` receives one ``{from, to, root}`` record per moved entry as it
    happens, so a caller can persist partial progress when a later entry
    fails. Entries already moved are no longer in the source and are not
    moved again on retry. ``.attachments`` is merged into the folder root,
    where folder uploads are stored.
    """
    from open_webui.models.storage import StorageLedger
    from open_webui.routers import agent_files

    user_id = str(user.id)
    if source_root == target.root or PurePosixPath(target.root).is_relative_to(source_root):
        raise HTTPException(status_code=409, detail="A conversation directory cannot move into itself")
    source = agent_files.WorkspaceScope(user_id, None, None, source_root)
    listing = await agent_files._list(request, user, ".", source)
    plan = []  # (relative source, entry name, type, size)
    for item in listing["entries"]:
        name = item["name"]
        if names is not None and name not in names:
            continue
        if name == AGENT_WORKSPACE_ATTACHMENTS_DIRECTORY and item["type"] == "directory":
            attachments = await agent_files._list(request, user, name, source)
            plan.extend((child["path"], child["name"], child["type"], child.get("size") or 0)
                for child in attachments["entries"])
        else:
            plan.append((item["path"], name, item["type"], item.get("size") or 0))
    if not plan:
        return
    await agent_files._ensure_workspace_root(request, user, target)
    try:
        source_storage, target_storage = await asyncio.gather(
            agent_files._storage(request, user, source), agent_files._storage(request, user, target))
    except HTTPException as error:
        if error.status_code not in {404, 405}:
            raise
        source_storage = target_storage = None  # Older executors still enforce quota per move.
    if source_storage and target_storage and target_storage["quota_bytes"] > 0 and not source_storage["quota_bytes"]:
        directories = source_storage.get("directories") or {}
        needed = sum(size for relative, _name, kind, size in plan if kind != "directory" and "/" not in relative)
        needed += sum(int(directories.get(relative) or 0) for relative, _name, kind, _size in plan
            if kind == "directory" and "/" not in relative)
        if any("/" in relative for relative, *_rest in plan):
            needed += int(directories.get(AGENT_WORKSPACE_ATTACHMENTS_DIRECTORY) or 0)
        available = max(0, target_storage["quota_bytes"] - target_storage["quota_used_bytes"])
        if needed > available:
            raise HTTPException(status_code=413, detail=(
                f"Not enough folder storage to move this conversation's files "
                f"({_format_bytes(needed)} needed, {_format_bytes(available)} available)"))
    taken = {item["name"] for item in (await agent_files._list(request, user, ".", target))["entries"]}
    for relative, name, kind, size in plan:
        destination = unique_entry_name(name, taken)
        for _attempt in range(20):
            body = {"source": source.terminal_path(relative), "destination": target.terminal_path(destination)}
            proxied = agent_files._request_with(request, method="POST", body=json.dumps(body).encode("utf-8"))
            try:
                await agent_files._proxy_json(proxied, user, "files/move")
            except HTTPException as error:
                if error.status_code == 404:
                    destination = None  # Moved meanwhile; nothing left to move.
                    break
                if error.status_code == 409:
                    taken.add(destination)
                    destination = unique_entry_name(name, taken)
                    continue
                if error.status_code in {413, 507}:
                    raise HTTPException(status_code=413, detail=(
                        f"Not enough folder storage to move '{name}'; {len(moves)} of {len(plan)} "
                        "entries were moved. Free space in the folder and try again.")) from error
                raise HTTPException(status_code=error.status_code if error.status_code < 500 else 502, detail=(
                    f"Could not move '{name}' into the folder ({error.detail}); {len(moves)} of "
                    f"{len(plan)} entries were moved. Try again.")) from error
            break
        else:
            raise HTTPException(status_code=409, detail=f"Could not find a free name for '{name}' in the folder")
        if destination is None:
            continue
        taken.add(destination)
        moves.append({"from": body["source"], "to": body["destination"], "root": target.root})
        await asyncio.to_thread(agent_files.move_file_locations, user_id, source_root, relative,
            target.root, destination)
        if target.project_id is not None:
            await asyncio.to_thread(StorageLedger.observe_file, user_id=user_id,
                workspace_id=target.storage_id, path=target.ledger_path(destination),
                size_bytes=0 if kind == "directory" else int(size),
                object_type="directory" if kind == "directory" else "file",
                metadata={"source": "chat.move"})


async def move_chat_files_into_folder(request: Request, user, *, chat_id: str, state: dict, target,
                                      names: set[str] | None = None) -> list[dict]:
    """Rule 1: merge one unfiled chat's private files into its new folder."""
    user_id = str(user.id)
    root = await asyncio.to_thread(owned_private_root, user_id, chat_id, state)
    token = uuid.uuid4().hex
    claimed = await asyncio.to_thread(claim_file_move, user_id, chat_id, token)
    if claimed == "busy":
        raise HTTPException(status_code=409, detail=(
            "This conversation's files are being moved into its folder. Try again in a moment."))
    moves: list[dict] = []
    done = False
    try:
        if root is not None:
            await move_conversation_files(request, user, source_root=root, target=target, moves=moves, names=names)
        done = True
    finally:
        if claimed == "claimed":
            await asyncio.to_thread(release_file_move, user_id, chat_id, token, moves,
                source_root=root, migrated=done and names is None)
    return moves


def _folder_chats_to_migrate(user_id: str, folder_id: str) -> list[tuple[str, dict]]:
    with _db() as db:
        rows = db.query(Chat.id, AgentSession.context_state).join(
            AgentSession, and_(AgentSession.chat_id == Chat.id, AgentSession.user_id == user_id),
        ).filter(Chat.user_id == user_id, Chat.folder_id == folder_id).order_by(Chat.id).all()
    return [(row.id, state) for row in rows
            if (state := _state(row.context_state)).get(MIGRATED_KEY) is not True]


async def migrate_folder_conversation_files(request: Request, user, folder_id: str) -> dict:
    """Move files left in private dirs by chats filed before 0.9 (idempotent).

    Every chat is guarded by its own database lease, so several workers can
    start this at once; a chat with a running turn is left for a later pass.
    """
    from open_webui.routers import agent_files

    user_id = str(user.id)
    pending = await asyncio.to_thread(_folder_chats_to_migrate, user_id, folder_id)
    result = {"migrated": 0, "moved": 0, "skipped": 0, "failed": 0}
    if not pending:
        return result
    target = await asyncio.to_thread(agent_files._folder_workspace_scope, user, folder_id)
    active = await asyncio.to_thread(Agents.active_chat_ids, [chat_id for chat_id, _ in pending])
    for chat_id, state in pending:
        if chat_id in active:
            result["skipped"] += 1
            continue
        token = uuid.uuid4().hex
        claimed = await asyncio.to_thread(claim_file_move, user_id, chat_id, token, skip_migrated=True)
        if claimed != "claimed":
            result["skipped"] += claimed == "busy"
            continue
        # Chats filed by the earlier import scheme already have copies here.
        imported = state.get("workspace_imported_root") == target.root
        root = None if imported else await asyncio.to_thread(owned_private_root, user_id, chat_id, state)
        moves: list[dict] = []
        done = False
        try:
            if root is not None:
                await move_conversation_files(request, user, source_root=root, target=target, moves=moves)
            done = True
        except HTTPException as error:
            result["failed"] += 1
            log.warning("Could not move files of chat %s into folder %s: %s", chat_id, folder_id, error.detail)
            if error.status_code >= 500:
                break  # The executor is unreachable; a later pass retries.
        finally:
            await asyncio.to_thread(release_file_move, user_id, chat_id, token, moves,
                source_root=root, migrated=done)
        result["migrated"] += done
        result["moved"] += len(moves)
    return result


def schedule_folder_file_migration(request: Request, user, folder_id: str | None) -> None:
    """Start the legacy migration for one folder in the background, at most once a minute."""
    if not folder_id:
        return
    key = (str(user.id), str(folder_id))
    now = time.monotonic()
    if key in _running or _next_attempt.get(key, 0) > now:
        return
    _running.add(key)
    _next_attempt[key] = now + MIGRATION_RETRY_SECONDS

    async def run():
        try:
            result = await migrate_folder_conversation_files(request, user, str(folder_id))
            if result["moved"] or result["failed"]:
                log.info("Folder %s file migration: %s", folder_id, result)
        except Exception:
            log.exception("Folder %s file migration failed", folder_id)
        finally:
            _running.discard(key)

    try:
        task = asyncio.get_running_loop().create_task(run())
    except RuntimeError:
        _running.discard(key)
        return
    _background.add(task)
    task.add_done_callback(_background.discard)
