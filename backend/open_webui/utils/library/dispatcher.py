"""Wake durable Library tasks on demand, with bounded fair execution.

The lifecycle follows the existing local-agent dispatcher. Job claims and
heartbeats remain in the database; a process restart never retries uncertain
paid work. No parser or model process is kept alive between tasks.
"""

import asyncio
import logging
import time

from sqlalchemy import case, func

from open_webui.internal.db import get_db
from open_webui.models.library import LibraryJob, LibraryPaper
from open_webui.models.users import Users

log = logging.getLogger(__name__)


def pending_jobs(limit=3, busy_users=()):
    now = int(time.time())
    with get_db() as db:
        db.query(LibraryJob).filter(LibraryJob.status == "running", LibraryJob.lease_until < now).update({
            "status": "failed", "error": "interrupted", "lease_token": None,
            "lease_until": 0, "updated_at": now,
        }, synchronize_session=False)
        running = db.query(LibraryJob.user_id).filter(
            LibraryJob.status == "running", LibraryJob.lease_until >= now,
        )
        candidates = db.query(
            LibraryJob.id.label("id"), LibraryJob.user_id.label("user_id"),
            LibraryJob.created_at.label("created_at"),
            func.row_number().over(partition_by=LibraryJob.user_id,
                order_by=(case((LibraryJob.kind == "parse", 0), (LibraryJob.kind == "recognize", 1),
                               (LibraryJob.kind == "embed", 2), else_=3),
                          LibraryJob.created_at, LibraryJob.id)).label("position"),
        ).join(LibraryPaper, LibraryPaper.id == LibraryJob.paper_id).filter(
            LibraryJob.status == "queued", LibraryPaper.deleted_at.is_(None),
            LibraryPaper.user_id == LibraryJob.user_id, ~LibraryJob.user_id.in_(running),
        )
        if busy_users:
            candidates = candidates.filter(~LibraryJob.user_id.in_(list(busy_users)))
        ranked = candidates.subquery()
        rows = db.query(ranked.c.id, ranked.c.user_id).filter(ranked.c.position == 1).order_by(
            ranked.c.created_at, ranked.c.id).limit(limit).all()
        db.commit()
        return [{"id": row.id, "user_id": row.user_id} for row in rows]


def unavailable_owner(job):
    with get_db() as db:
        db.query(LibraryJob).filter_by(id=job["id"], user_id=job["user_id"], status="queued").update({
            "status": "cancelled", "error": "owner_unavailable", "updated_at": int(time.time()),
        }, synchronize_session=False)
        db.commit()


class LibraryDispatcher:
    def __init__(self, app, *, concurrency=3, poll_seconds=10):
        self.app = app
        self.concurrency = max(1, min(4, concurrency))
        self.poll_seconds = poll_seconds
        self.wake = asyncio.Event()
        self.active = {}
        self.task = None
        self.stopping = False

    def notify(self):
        self.wake.set()

    async def start(self):
        if self.task is None:
            self.stopping = False
            self.task = asyncio.create_task(self._loop(), name="library-dispatch")
            self.notify()

    async def stop(self):
        self.stopping = True
        tasks = [self.task, *self.active.values()]
        for task in tasks:
            if task is not None:
                task.cancel()
        await asyncio.gather(*(task for task in tasks if task is not None), return_exceptions=True)
        self.active.clear()
        self.task = None

    async def _execute(self, job):
        try:
            user = await asyncio.to_thread(Users.get_user_by_id, job["user_id"])
            if user is None or user.role not in {"user", "admin"}:
                await asyncio.to_thread(unavailable_owner, job)
                return
            # Existing synthetic request context carries application/model config;
            # the job's authenticated owner supplies access and billing identity.
            from open_webui.utils.local_agent_dispatch import _local_request
            from open_webui.utils.library.jobs import run_job

            await run_job(_local_request(self.app, job["id"]), user, job["id"])
        except asyncio.CancelledError:
            raise
        except Exception as error:
            log.warning("Library dispatcher task %s failed (%s)", job["id"], type(error).__name__)
        finally:
            self.active.pop(job["user_id"], None)
            self.notify()

    async def _loop(self):
        while not self.stopping:
            self.wake.clear()
            try:
                capacity = self.concurrency - len(self.active)
                if capacity:
                    jobs = await asyncio.to_thread(pending_jobs, capacity, tuple(self.active))
                    for job in jobs:
                        if not self.stopping:
                            self.active[job["user_id"]] = asyncio.create_task(
                                self._execute(job), name=f"library-job:{job['id']}")
                await asyncio.wait_for(self.wake.wait(), timeout=self.poll_seconds)
            except asyncio.TimeoutError:
                continue
            except asyncio.CancelledError:
                raise
            except Exception as error:
                log.warning("Library dispatcher unavailable (%s)", type(error).__name__)
                await asyncio.sleep(min(5, self.poll_seconds))


async def start_library_dispatcher(app):
    if not getattr(app.state, "enable_library", False):
        return None
    dispatcher = getattr(app.state, "library_dispatcher", None)
    if dispatcher is None:
        dispatcher = LibraryDispatcher(app)
        app.state.library_dispatcher = dispatcher
    await dispatcher.start()
    return dispatcher


async def stop_library_dispatcher(app):
    dispatcher = getattr(app.state, "library_dispatcher", None)
    if dispatcher is not None:
        await dispatcher.stop()
        app.state.library_dispatcher = None
