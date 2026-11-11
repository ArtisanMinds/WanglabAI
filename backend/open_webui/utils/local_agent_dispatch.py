"""Low-latency in-process dispatcher for the single-image Wanglab profile.

Durable PostgreSQL run state remains the recovery boundary while a candidate
WebUI executes newly-created runs directly on its own event loop. This removes
the Node worker -> internal HTTP round trip from the hot path while the DSH
runtime still reaches the user's isolated Agent container for workspace,
terminal, and credential separation.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from contextlib import suppress
from typing import Any

from fastapi import Request

from open_webui.env import (
    AGENT_RUNTIME_LEASE_MS,
    AGENT_RUNTIME_LOCAL_CONCURRENCY,
    AGENT_RUNTIME_MAX_ATTEMPTS,
)
from open_webui.models.agents import Agents
from open_webui.utils.agent_runtime import (
    attach_run_metadata,
    finish_agent_run,
)
from open_webui.utils.agent_events import publish_agent_event

log = logging.getLogger(__name__)

_CANCEL_POLL_SECONDS = 0.5
_HEARTBEAT_MIN_SECONDS = 5.0


def _enabled() -> bool:
    return os.environ.get("AGENT_RUNTIME_LOCAL_DISPATCH", "false").lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _local_request(app: Any, run_id: str) -> Request:
    """Create the small ASGI request context expected by the run callback."""
    path = f"/internal/v1/runs/{run_id}/execute"
    return Request(
        {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": path,
            "raw_path": path.encode("ascii"),
            "query_string": b"",
            "headers": [],
            "client": ("127.0.0.1", 0),
            "server": ("127.0.0.1", 8080),
            "root_path": "",
            "app": app,
        }
    )


async def _report_run_activity(app: Any, run: Any, *, force: bool = False) -> None:
    """Advance the run's executor idle clock (OpenWebUI owns idle lifetime).

    An active run therefore keeps both its DSH session and its executor alive,
    and the final report at completion is what both idle timers count from.
    """
    try:
        from open_webui.models.users import Users
        from open_webui.utils.agent_terminal import touch_agent_runtime_activity
        from open_webui.utils.harness_runtime import (
            _terminal_context_for_run,
            connection_for_run,
        )
        from open_webui.env import AGENT_TERMINAL_POLICY_ID

        user = await asyncio.to_thread(Users.get_user_by_id, run.user_id)
        if user is None:
            return
        connection = connection_for_run(_local_request(app, run.id), user, run)
        config = connection.get("config") if isinstance(connection.get("config"), dict) else {}
        await touch_agent_runtime_activity(
            connection,
            user_id=run.user_id,
            policy_id=str(config.get("agent_policy_id") or AGENT_TERMINAL_POLICY_ID or "default"),
            context_id=_terminal_context_for_run(run),
            force=force,
        )
    except Exception:
        log.debug("Run activity report failed for %s", getattr(run, "id", None), exc_info=True)


class LocalAgentDispatcher:
    """Process-local run dispatcher with durable lease semantics."""

    def __init__(self, app: Any) -> None:
        self.app = app
        self.queue: asyncio.Queue[str] = asyncio.Queue()
        self.task: asyncio.Task | None = None
        self.recovery_task: asyncio.Task | None = None
        self.heartbeat_tasks: set[asyncio.Task] = set()
        self.cancel_watch_tasks: set[asyncio.Task] = set()
        self.activity_tasks: set[asyncio.Task] = set()
        self.pending: set[str] = set()
        self.running: dict[str, asyncio.Task] = {}
        self.semaphore = asyncio.Semaphore(max(1, AGENT_RUNTIME_LOCAL_CONCURRENCY))
        self.worker_id = f"local:{os.getpid()}"
        self.stopping = False

    async def start(self) -> None:
        if not _enabled() or self.task is not None:
            return
        self.stopping = False
        self.task = asyncio.create_task(self._run_loop(), name="wangh-local-dispatch")
        self.recovery_task = asyncio.create_task(
            self._recovery_loop(), name="wangh-local-recovery"
        )
        log.info(
            "WangH local dispatcher enabled (concurrency=%s)",
            AGENT_RUNTIME_LOCAL_CONCURRENCY,
        )

    async def stop(self) -> None:
        if self.task is None:
            return
        self.stopping = True
        tasks = [
            self.task,
            self.recovery_task,
            *self.heartbeat_tasks,
            *self.cancel_watch_tasks,
            *self.running.values(),
        ]
        for task in tasks:
            if task is not None:
                task.cancel()
        for task in tasks:
            if task is not None:
                with suppress(asyncio.CancelledError, Exception):
                    await task
        self.task = None
        self.recovery_task = None
        self.heartbeat_tasks.clear()
        self.cancel_watch_tasks.clear()
        self.pending.clear()

    async def enqueue(self, run_id: str) -> None:
        if self.task is None or self.stopping or not run_id:
            return
        if run_id in self.pending or run_id in self.running:
            return
        self.pending.add(run_id)
        await self.queue.put(run_id)

    async def _recovery_loop(self) -> None:
        # The Redis worker is intentionally disabled in the low-latency profile,
        # so recover queued/expired leases directly from the durable database.
        while not self.stopping:
            cursor: str | None = None
            try:
                while not self.stopping:
                    run_ids, next_cursor, has_more = await asyncio.to_thread(
                        Agents.recover_expired_runs,
                        AGENT_RUNTIME_MAX_ATTEMPTS,
                        cursor=cursor,
                        limit=200,
                    )
                    for run_id in run_ids:
                        await self.enqueue(run_id)
                    if not has_more:
                        break
                    cursor = next_cursor
            except asyncio.CancelledError:
                raise
            except Exception:
                log.warning("WangH local run recovery failed", exc_info=True)
            await asyncio.sleep(1.0)

    async def _run_loop(self) -> None:
        while not self.stopping:
            run_id = await self.queue.get()
            self.pending.discard(run_id)
            task = asyncio.create_task(
                self._execute(run_id), name=f"wangh-run-{run_id}"
            )
            self.running[run_id] = task
            task.add_done_callback(
                lambda completed, item=run_id: self._run_done(item, completed)
            )

    def _run_done(self, run_id: str, task: asyncio.Task) -> None:
        """Remove a finished run and consume unexpected worker exceptions."""
        self.running.pop(run_id, None)
        if task.cancelled():
            return
        try:
            error = task.exception()
        except asyncio.CancelledError:
            return
        if error is not None:
            log.error(
                "WangH local Agent worker %s crashed",
                run_id,
                exc_info=(type(error), error, error.__traceback__),
            )

    async def _heartbeat(
        self,
        run_id: str,
        owner: str,
        generation: int,
        execution_task: asyncio.Task,
        run: Any = None,
    ) -> None:
        interval = max(
            _HEARTBEAT_MIN_SECONDS,
            min(AGENT_RUNTIME_LEASE_MS / 3000.0, 20.0),
        )
        while not self.stopping:
            await asyncio.sleep(interval)
            ok = await asyncio.to_thread(
                Agents.heartbeat_run,
                run_id,
                owner,
                generation,
                AGENT_RUNTIME_LEASE_MS,
            )
            if not ok:
                log.warning("WangH local lease lost for run %s", run_id)
                execution_task.cancel()
                return
            if run is not None:
                await _report_run_activity(self.app, run)

    async def _watch_cancellation(
        self, run_id: str, execution_task: asyncio.Task
    ) -> None:
        """Cancel the local execution when the durable run is cancelled.

        Redis cancellation notifications are unavailable in a single-image
        local profile (and can be lost during a broker restart).  The run row
        is the source of truth, so poll it while the callback is executing.
        Cancelling the Python task lets ``HarnessRunExecutor`` send DSH's
        ``session.cancel`` RPC and perform its normal credential cleanup.
        """
        try:
            while not self.stopping and not execution_task.done():
                await asyncio.sleep(_CANCEL_POLL_SECONDS)
                try:
                    run = await asyncio.to_thread(Agents.get_run, run_id)
                except Exception:
                    # Keep polling after a transient database/pool failure;
                    # cancellation must converge even if one read is lost.
                    log.debug(
                        "WangH local cancellation check failed for %s",
                        run_id,
                        exc_info=True,
                    )
                    continue
                if run is None:
                    execution_task.cancel()
                    return
                if run.cancel_requested or run.status in {"cancelling", "cancelled"}:
                    execution_task.cancel()
                    return
        except asyncio.CancelledError:
            raise

    async def _execute(self, run_id: str) -> None:
        async with self.semaphore:
            owner = f"{self.worker_id}:{run_id}"
            run = await asyncio.to_thread(
                Agents.claim_run,
                run_id,
                owner,
                AGENT_RUNTIME_LEASE_MS,
                AGENT_RUNTIME_MAX_ATTEMPTS,
            )
            if run is None:
                return
            running = await asyncio.to_thread(
                Agents.mark_run_running,
                run.id,
                owner,
                int(run.lease_generation),
                AGENT_RUNTIME_LEASE_MS,
            )
            if running is None:
                return
            # Wake an API stream that was accepted while the durable run was
            # still queued.  The stream re-reads PostgreSQL after the hint;
            # this only removes the local status-poll interval.
            await publish_agent_event(running.id)

            metadata = {
                "agent_run_id": running.id,
                "agent_turn": running.current_turn,
                "agent_step": running.current_step,
            }
            attach_run_metadata(metadata, running)
            execution_task = asyncio.current_task()
            if execution_task is None:
                raise RuntimeError("WangH local execution task is unavailable")
            heartbeat = asyncio.create_task(
                self._heartbeat(
                    running.id,
                    owner,
                    int(running.lease_generation),
                    execution_task,
                    running,
                ),
                name=f"wangh-heartbeat-{running.id}",
            )
            self.heartbeat_tasks.add(heartbeat)
            cancel_watch = asyncio.create_task(
                self._watch_cancellation(running.id, execution_task),
                name=f"wangh-cancel-watch-{running.id}",
            )
            self.cancel_watch_tasks.add(cancel_watch)
            request = _local_request(self.app, running.id)
            try:
                callback = getattr(self.app.state, "agent_execute_run", None)
                if callback is None:
                    raise RuntimeError("WangH Agent execution callback is unavailable")
                await callback(request, running)
            except asyncio.CancelledError:
                current = None
                with suppress(Exception):
                    current = await asyncio.to_thread(Agents.get_run, running.id)
                if not self.stopping or (
                    current is not None
                    and (
                        current.cancel_requested
                        or current.status in {"cancelling", "cancelled"}
                    )
                ):
                    with suppress(Exception):
                        await asyncio.to_thread(
                            finish_agent_run,
                            metadata,
                            "cancelled",
                        )
                elif self.stopping:
                    # A deployment restart is not a user cancellation. Expire
                    # the lease so the next process immediately applies the
                    # normal replay/tool-safety recovery rules.
                    with suppress(Exception):
                        await asyncio.to_thread(
                            Agents.expire_run_lease,
                            running.id,
                            owner,
                            int(running.lease_generation),
                        )
                raise
            except Exception as error:
                log.exception("WangH local Agent run %s failed", running.id)
                with suppress(Exception):
                    await asyncio.to_thread(
                        finish_agent_run,
                        metadata,
                        "failed",
                        error={"message": str(error)},
                    )
            else:
                # The executor records the native turn end on the run's payload metadata.
                metadata["agent_finished_at"] = getattr(request.state, "metadata", {}).get("agent_finished_at")
                with suppress(Exception):
                    await asyncio.to_thread(finish_agent_run, metadata, "completed")
                # Wake edit/prompt waiters now instead of after their poll timeout.
                with suppress(Exception):
                    await publish_agent_event(running.id)
            finally:
                report = asyncio.create_task(
                    _report_run_activity(self.app, running, force=True),
                    name=f"wangh-activity-{running.id}",
                )
                self.activity_tasks.add(report)
                report.add_done_callback(self.activity_tasks.discard)
                heartbeat.cancel()
                self.heartbeat_tasks.discard(heartbeat)
                with suppress(asyncio.CancelledError, Exception):
                    await heartbeat
                cancel_watch.cancel()
                self.cancel_watch_tasks.discard(cancel_watch)
                with suppress(asyncio.CancelledError, Exception):
                    await cancel_watch
                with suppress(Exception):
                    # Keep this import lazy so dispatcher coordination tests do
                    # not initialize the entire WebUI configuration database.
                    from open_webui.utils.harness_runtime import (
                        cleanup_harness_run_relay_resources,
                    )

                    await cleanup_harness_run_relay_resources(
                        request=request,
                        run_id=running.id,
                    )


async def start_local_agent_dispatcher(app: Any) -> LocalAgentDispatcher | None:
    if not _enabled():
        return None
    dispatcher = LocalAgentDispatcher(app)
    await dispatcher.start()
    return dispatcher


async def enqueue_local_agent_run(app: Any, run_id: str) -> None:
    dispatcher = getattr(app.state, "local_agent_dispatcher", None)
    if dispatcher is not None:
        await dispatcher.enqueue(run_id)


async def stop_local_agent_dispatcher(app: Any) -> None:
    dispatcher = getattr(app.state, "local_agent_dispatcher", None)
    if dispatcher is not None:
        await dispatcher.stop()
        app.state.local_agent_dispatcher = None
