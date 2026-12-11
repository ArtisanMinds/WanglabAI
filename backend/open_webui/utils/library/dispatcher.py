"""Wake durable Library tasks on demand, with bounded fair execution.

Job leases and guide checkpoints remain in the database across restarts.
No parser or model process is kept alive between tasks.
"""

import asyncio
from collections import Counter
import logging
import time

from sqlalchemy import and_, case, func, or_

from open_webui.internal.db import get_db
from open_webui.models.library import LibraryJob, LibraryPaper
from open_webui.models.users import Users
from open_webui.utils.library import graph_client
from open_webui.utils.library.service import GUIDE_CONCURRENCY, eligible_job_slots, recover_interrupted_jobs, scoped_jobs

log = logging.getLogger(__name__)


def pending_jobs(limit=3, active_ids=(), *, include_retry_at=False, available=None):
    now = int(time.time())
    with get_db() as db:
        recover_interrupted_jobs(db, now=now)
        slots = eligible_job_slots(db, now).subquery()
        local_graph = and_(LibraryJob.kind == "index", LibraryJob.model_id == graph_client.MODEL,
                           graph_client.configured())
        resource = case(
            (LibraryJob.kind == "guide", "guide"),
            (LibraryJob.kind == "embed", "embedding"),
            (LibraryJob.kind.in_(("parse", "render")), "cpu"),
            (local_graph, "graph"),
            (LibraryJob.kind.in_(("recognize", "translate", "index")), "model"),
            else_="other")
        scoped = scoped_jobs(db).add_columns(resource.label("resource")).cte()
        # Keep one writer and one embedding candidate per PDF. A queued source
        # update already excludes the embedding candidate in eligible_job_slots.
        candidates = db.query(scoped, func.row_number().over(
            partition_by=(scoped.c.document_id, scoped.c.kind == "embed"),
            order_by=(scoped.c.created_at, scoped.c.id)).label("document_position")).join(
                slots, slots.c.id == scoped.c.id).subquery()
        heads = db.query(candidates).filter(candidates.c.document_position == 1)
        if active_ids:
            heads = heads.filter(candidates.c.id.not_in(active_ids))
        if available is not None:
            heads = heads.filter(candidates.c.resource.in_(available))
        heads = heads.subquery()
        buckets = [scoped.c.scope, scoped.c.resource]
        head_buckets = [heads.c.scope, heads.c.resource]
        history = db.query(*buckets,
            func.count().filter(or_(
                and_(scoped.c.status == "running", scoped.c.lease_until >= now,
                     or_(scoped.c.resource != "guide", scoped.c.stage == "pages")),
                and_(scoped.c.status == "queued", scoped.c.id.in_(active_ids)),
            )).label("running"),
            func.max(scoped.c.updated_at).filter(scoped.c.status.in_(("completed", "failed"))).label("finished"),
        ).group_by(*buckets).subquery()
        position = func.row_number().over(partition_by=head_buckets, order_by=(heads.c.created_at, heads.c.id))
        load = position + func.coalesce(history.c.running, 0)
        last_served = func.coalesce(history.c.finished, 0)
        matches = [history.c.scope == heads.c.scope, history.c.resource == heads.c.resource]
        if available is None:
            rows = db.query(heads.c.id, heads.c.user_id, heads.c.resource, load.label("load"),
                last_served.label("last_served"), heads.c.created_at).outerjoin(history, and_(*matches)).subquery()
            rows = db.query(rows.c.id, rows.c.user_id).filter(
                (rows.c.resource != "guide") | (rows.c.load <= GUIDE_CONCURRENCY)).order_by(
                rows.c.load, rows.c.last_served, rows.c.created_at, rows.c.id).limit(limit).all()
        else:
            scored = db.query(heads, load.label("load"), last_served.label("last_served")).outerjoin(
                history, and_(*matches)).subquery()
            ranked = db.query(scored, func.row_number().over(partition_by=scored.c.resource,
                order_by=(scored.c.load, scored.c.last_served, scored.c.created_at, scored.c.id)).label("position")
                ).subquery()
            rows = db.query(ranked.c.id, ranked.c.user_id, ranked.c.resource).filter(
                case((ranked.c.resource == "guide", ranked.c.load), else_=ranked.c.position)
                <= case(available, value=ranked.c.resource, else_=0)).order_by(
                    ranked.c.resource, ranked.c.position).all()
        jobs = [row._asdict() for row in rows]
        retry_at = None
        if include_retry_at and len(jobs) < (limit if available is None else sum(available.values())):
            retry_at = db.query(func.min(LibraryJob.lease_until)).join(
                LibraryPaper, LibraryPaper.id == LibraryJob.paper_id).filter(
                LibraryJob.status == "queued", LibraryJob.lease_until > now,
                LibraryPaper.deleted_at.is_(None)).scalar()
        db.commit()
        return (jobs, retry_at) if include_retry_at else jobs


def unavailable_owner(job):
    with get_db() as db:
        db.query(LibraryJob).filter_by(id=job["id"], user_id=job["user_id"], status="queued").update({
            "status": "cancelled", "error": "owner_unavailable", "lease_until": 0, "updated_at": int(time.time()),
        }, synchronize_session=False)
        db.commit()


class LibraryDispatcher:
    def __init__(self, app, *, poll_seconds=10):
        self.app = app
        # Bound in-flight submissions to the local model services. Their own
        # schedulers enforce GPU capacity across batches and interactive requests.
        self.capacity = {"cpu": 1, "model": 2, "embedding": 3, "graph": 3,
                         "guide": GUIDE_CONCURRENCY, "other": 3}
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
        tasks = [self.task, *(task for _, task in self.active.values())]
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
            self.active.pop(job["id"], None)
            self.notify()

    async def _loop(self):
        while not self.stopping:
            self.wake.clear()
            try:
                running = Counter(resource for resource, _ in self.active.values())
                available = {resource: capacity - running[resource] for resource, capacity in self.capacity.items()
                             if resource != "guide" and running[resource] < capacity}
                if "guide" in self.capacity:
                    available["guide"] = self.capacity["guide"]
                timeout = self.poll_seconds
                if available:
                    jobs, retry_at = await asyncio.to_thread(pending_jobs, active_ids=tuple(self.active),
                                                             include_retry_at=True, available=available)
                    for job in jobs:
                        if not self.stopping:
                            self.active[job["id"]] = (job["resource"], asyncio.create_task(
                                self._execute(job), name=f"library-job:{job['id']}"))
                    if retry_at is not None:
                        timeout = min(timeout, max(0, retry_at - time.time()))
                await asyncio.wait_for(self.wake.wait(), timeout=timeout)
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
