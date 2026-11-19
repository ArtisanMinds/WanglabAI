"""Retry physical deletion after the owning database transaction commits."""

import asyncio
import json
import logging
import time
import uuid
from types import SimpleNamespace

from sqlalchemy import Text

from open_webui.internal.db import get_db
from open_webui.utils.agent_workspace import conversation_execution_root
from open_webui.models.cleanup import CleanupJob

log = logging.getLogger(__name__)


def _claim_jobs() -> list[dict]:
    now = int(time.time())
    token = str(uuid.uuid4())
    with get_db() as db:
        due = db.query(CleanupJob).filter(
            CleanupJob.available_at <= now, CleanupJob.lease_until <= now,
        ).order_by(CleanupJob.available_at, CleanupJob.id)
        rows = due.filter(CleanupJob.kind != "trash-retention").limit(32).with_for_update(skip_locked=True).all()
        if len(rows) < 32:
            rows.extend(due.filter(CleanupJob.kind == "trash-retention").limit(
                min(4, 32 - len(rows))
            ).with_for_update(skip_locked=True).all())
        claimed = []
        for row in rows:
            updated = db.query(CleanupJob).filter(
                CleanupJob.id == row.id, CleanupJob.lease_until <= now,
            ).update({"lease_token": token, "lease_until": now + 900, "attempts": CleanupJob.attempts + 1}, synchronize_session=False)
            if updated:
                claimed.append({"id": row.id, "kind": row.kind, "payload": row.payload, "token": token})
        db.commit()
        return claimed


def _finish_job(job: dict, success: bool) -> None:
    with get_db() as db:
        query = db.query(CleanupJob).filter_by(id=job["id"], lease_token=job["token"])
        if success and job.get("repeat_after") is not None:
            query.update({"payload": job["payload"], "available_at": int(time.time()) + job["repeat_after"],
                          "lease_until": 0, "lease_token": None, "attempts": 0}, synchronize_session=False)
        elif success:
            query.delete(synchronize_session=False)
        else:
            query.update({"available_at": int(time.time()) + 60, "lease_until": 0, "lease_token": None}, synchronize_session=False)
        db.commit()


def _remove_file(path: str) -> None:
    from open_webui.models.files import File
    from open_webui.storage.provider import Storage

    with get_db() as db:
        if db.query(File.id).filter_by(path=path).first():
            return
    Storage.delete_file(path)


def _workspace_is_referenced(user_id: str, root: str) -> bool:
    from open_webui.models.agents import AgentSession

    with get_db() as db:
        # PostgreSQL JSON extraction validates unrelated escaped strings too.
        # Restrict by the ordinary owner column and use the existing Python
        # JSON decoder on raw text instead of evaluating JSON in SQL.
        rows = db.query(AgentSession.context_state.cast(Text), AgentSession.chat_id,
                        AgentSession.project_id).filter(
            AgentSession.user_id == user_id,
        )
        for raw_state, chat_id, project_id in rows:
            try:
                state = json.loads(raw_state)
            except (TypeError, ValueError, RecursionError):
                return True  # An unreadable owned row may still reference it.
            if not isinstance(state, dict):
                return True
            if state.get("workspace_private_root") == root:
                return True
            previous = state.get("workspace_roots")
            if isinstance(previous, list) and root in previous:
                return True
            workspace_root = state.get("workspace_root")
            if workspace_root is None:
                continue
            if not isinstance(workspace_root, str):
                return True
            try:
                workspace_root.encode("utf-8")
            except UnicodeEncodeError:
                return True
            if workspace_root == root:
                return True
            # Moved and branched chats run in their own directory.
            try:
                if chat_id and conversation_execution_root(project_id, user_id, chat_id, state) == root:
                    return True
            except ValueError:
                return True
        return False


async def _process_job(app, job: dict) -> None:
    payload = job["payload"]
    if job["kind"] == "trash-retention":
        from open_webui.utils.trash_retention import process_trash_retention
        await asyncio.wait_for(process_trash_retention(app, job), timeout=600)
        return
    if job["kind"] == "file":
        await asyncio.to_thread(_remove_file, payload["path"])
        return
    from open_webui.utils.agent_terminal import purge_agent_terminal_user

    user_id = payload["user_id"]
    if job["kind"] == "user":
        from open_webui.models.users import Users
        if await asyncio.to_thread(Users.get_user_by_id, user_id):
            return
        root = None
    elif job["kind"] == "workspace":
        root = payload["root"]
        if await asyncio.to_thread(_workspace_is_referenced, user_id, root):
            return
    else:
        raise ValueError("Unknown file cleanup job")
    result = await purge_agent_terminal_user(SimpleNamespace(app=app), user_id, workspace_root=root)
    if not result:
        raise RuntimeError("No workspace cleanup connection is configured")


def reconcile_retired_uploads(*, apply: bool = False, limit: int = 128) -> dict:
    """Retire old native upload receipts after their owning session is gone.

    Unsubmitted browser drafts, workspace copies and uncertain fork originals
    stay available. Only ownership metadata is read, never message bodies.
    """
    from sqlalchemy import select
    from open_webui.models.agents import AgentSession
    from open_webui.models.chats import Chat, ChatFile
    from open_webui.models.cleanup import remove_unreferenced_files
    from open_webui.models.files import File

    cutoff = int(time.time()) - 7 * 24 * 60 * 60
    with get_db() as db:
        chats = {row.id: row for row in db.query(Chat.id, Chat.user_id, Chat.meta)}
        uncertain = {row.user_id for row in chats.values()
                     if (row.meta or {}).get("fork_source_chat_id")
                     and row.meta["fork_source_chat_id"] not in chats}
        native = File.meta["data"]["native_session_id"].as_string()
        linked = select(ChatFile.id).join(Chat, Chat.id == ChatFile.chat_id).where(
            ChatFile.file_id == File.id).exists()
        metadata_linked = select(Chat.id).where(
            Chat.id == File.meta["data"]["chat_id"].as_string()).exists()
        session_linked = select(AgentSession.id).where(
            AgentSession.user_id == File.user_id, AgentSession.harness_session_id == native).exists()
        candidates = [row.id for row in db.query(File.id).filter(
            native.isnot(None), native != "", ~linked, ~metadata_linked, ~session_linked,
            File.meta["data"]["wangh_draft_attachment"].as_boolean().is_(True),
            File.meta["data"]["destinations"].as_string().is_(None),
            File.meta["library"].as_string().is_(None),
            File.meta["workspace"].as_string().is_(None),
            File.created_at < cutoff, (File.updated_at.is_(None) | (File.updated_at < cutoff)),
            ~File.user_id.in_(uncertain),
        ).order_by(File.id).limit(limit).with_for_update(skip_locked=True)]
        removed = remove_unreferenced_files(db, file_ids=candidates) if apply else 0
        if apply:
            db.commit()
        return {"candidates": len(candidates), "removed": removed,
                "uncertain_fork_owners": len(uncertain)}


async def periodic_file_cleanup(app) -> None:
    """Database leases coordinate cleanup across WebUI processes and restarts."""
    semaphore = asyncio.Semaphore(4)
    next_retention_schedule = 0.0
    next_upload_reconcile = 0.0

    async def process(job):
        async with semaphore:
            try:
                await _process_job(app, job)
            except asyncio.CancelledError:
                await asyncio.to_thread(_finish_job, job, False)
                raise
            except Exception:
                log.exception("File cleanup job %s (%s) will retry", job["id"], job["kind"])
                await asyncio.to_thread(_finish_job, job, False)
            else:
                await asyncio.to_thread(_finish_job, job, True)

    while True:
        try:
            if time.monotonic() >= next_upload_reconcile:
                await asyncio.to_thread(reconcile_retired_uploads, apply=True)
                next_upload_reconcile = time.monotonic() + 3600
            if time.monotonic() >= next_retention_schedule:
                from open_webui.utils.trash_retention import schedule_trash_retention_jobs
                try:
                    await asyncio.to_thread(schedule_trash_retention_jobs)
                except Exception:
                    log.exception("Could not schedule recycle bin maintenance")
                    next_retention_schedule = time.monotonic() + 60
                else:
                    next_retention_schedule = time.monotonic() + 3600
            jobs = await asyncio.to_thread(_claim_jobs)
            if jobs:
                await asyncio.gather(*(process(job) for job in jobs))
            else:
                await asyncio.sleep(2)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Could not poll file cleanup jobs")
            await asyncio.sleep(5)
