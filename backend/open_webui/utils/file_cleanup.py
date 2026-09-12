"""Retry physical deletion after the owning database transaction commits."""

import asyncio
import logging
import time
import uuid
from types import SimpleNamespace

from open_webui.internal.db import get_db
from open_webui.models.cleanup import CleanupJob

log = logging.getLogger(__name__)


def _claim_jobs() -> list[dict]:
    now = int(time.time())
    token = str(uuid.uuid4())
    with get_db() as db:
        rows = db.query(CleanupJob).filter(
            CleanupJob.available_at <= now, CleanupJob.lease_until <= now,
        ).order_by(CleanupJob.available_at, CleanupJob.id).limit(32).with_for_update(skip_locked=True).all()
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
        if success:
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
        return db.query(AgentSession.id).filter(
            AgentSession.user_id == user_id,
            AgentSession.context_state["workspace_root"].as_string() == root,
        ).first() is not None


async def _process_job(app, job: dict) -> None:
    payload = job["payload"]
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


async def periodic_file_cleanup(app) -> None:
    """Database leases coordinate cleanup across WebUI processes and restarts."""
    semaphore = asyncio.Semaphore(4)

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
