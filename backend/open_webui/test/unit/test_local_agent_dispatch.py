"""Unit coverage for the candidate in-process Agent dispatcher."""

from __future__ import annotations

import asyncio
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from open_webui.utils import local_agent_dispatch as dispatch_module


@pytest.mark.asyncio
async def test_dispatcher_runs_64_independent_sessions_concurrently(monkeypatch):
    limit = 64
    release = asyncio.Event()
    saturated = asyncio.Event()
    active = 0
    peak = 0

    def run(run_id):
        return SimpleNamespace(
            id=run_id,
            session_id=f"session-{run_id}",
            task_id=f"task-{run_id}",
            current_turn=1,
            current_step=0,
            lease_owner=f"owner-{run_id}",
            lease_generation=1,
        )

    async def execute_run(_request, _run):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        if active == limit:
            saturated.set()
        try:
            await release.wait()
        finally:
            active -= 1

    async def publish(_run_id):
        return None

    async def cleanup(**_kwargs):
        return None

    monkeypatch.setattr(dispatch_module, "AGENT_RUNTIME_LOCAL_CONCURRENCY", limit)
    monkeypatch.setattr(
        dispatch_module.Agents, "claim_run", lambda run_id, *_args: run(run_id)
    )
    monkeypatch.setattr(
        dispatch_module.Agents, "mark_run_running", lambda run_id, *_args: run(run_id)
    )
    monkeypatch.setattr(dispatch_module, "publish_agent_event", publish)
    monkeypatch.setattr(dispatch_module, "finish_agent_run", lambda *_args, **_kwargs: None)
    monkeypatch.setitem(
        sys.modules,
        "open_webui.utils.harness_runtime",
        SimpleNamespace(cleanup_harness_run_relay_resources=cleanup),
    )

    app = SimpleNamespace(state=SimpleNamespace(agent_execute_run=execute_run))
    dispatcher = dispatch_module.LocalAgentDispatcher(app)
    tasks = [
        asyncio.create_task(dispatcher._execute(f"run-{index}"))
        for index in range(limit + 16)
    ]
    try:
        await asyncio.wait_for(saturated.wait(), timeout=5)
        assert peak == limit
    finally:
        release.set()
        await asyncio.gather(*tasks)

    assert peak == limit
    assert active == 0


@pytest.mark.asyncio
async def test_cancel_watch_cancels_execution_from_durable_run(monkeypatch):
    dispatcher = dispatch_module.LocalAgentDispatcher(SimpleNamespace())
    dispatcher.stopping = False

    run = SimpleNamespace(cancel_requested=True, status="cancelling")
    monkeypatch.setattr(
        dispatch_module.Agents,
        "get_run",
        lambda run_id: run,
    )

    async def long_running():
        await asyncio.sleep(30)

    execution = asyncio.create_task(long_running())
    try:
        await dispatcher._watch_cancellation("run-1", execution)
        await asyncio.sleep(0)
        assert execution.cancelled()
    finally:
        execution.cancel()
        with pytest.raises(asyncio.CancelledError):
            await execution


@pytest.mark.asyncio
async def test_cancel_watch_retries_after_transient_database_failure(monkeypatch):
    dispatcher = dispatch_module.LocalAgentDispatcher(SimpleNamespace())
    dispatcher.stopping = False
    calls = 0

    def get_run(_run_id):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("temporary database outage")
        return SimpleNamespace(cancel_requested=True, status="cancelling")

    monkeypatch.setattr(dispatch_module.Agents, "get_run", get_run)
    monkeypatch.setattr(dispatch_module, "_CANCEL_POLL_SECONDS", 0)

    async def long_running():
        await asyncio.sleep(30)

    execution = asyncio.create_task(long_running())
    try:
        await dispatcher._watch_cancellation("run-2", execution)
        await asyncio.sleep(0)
        assert calls == 2
        assert execution.cancelled()
    finally:
        execution.cancel()
        with pytest.raises(asyncio.CancelledError):
            await execution


@pytest.mark.asyncio
async def test_heartbeat_cancels_execution_after_lease_loss(monkeypatch):
    dispatcher = dispatch_module.LocalAgentDispatcher(SimpleNamespace())
    dispatcher.stopping = False
    monkeypatch.setattr(dispatch_module, "AGENT_RUNTIME_LEASE_MS", 0)
    monkeypatch.setattr(dispatch_module, "_HEARTBEAT_MIN_SECONDS", 0)
    monkeypatch.setattr(
        dispatch_module.Agents,
        "heartbeat_run",
        lambda *_args: False,
    )

    async def long_running():
        await asyncio.sleep(30)

    execution = asyncio.create_task(long_running())
    heartbeat = asyncio.create_task(
        dispatcher._heartbeat("run-lease", "owner", 1, execution)
    )
    try:
        await heartbeat
        await asyncio.sleep(0)
        assert execution.cancelled()
    finally:
        execution.cancel()
        with pytest.raises(asyncio.CancelledError):
            await execution


@pytest.mark.asyncio
@pytest.mark.parametrize("stopping,cancel_requested,lookup_failed", [
    (False, False, False),
    (False, False, True),
    (True, False, False),
    (True, True, False),
])
async def test_native_stop_finishes_owned_run_but_shutdown_expires_lease(
    monkeypatch, stopping, cancel_requested, lookup_failed,
):
    async def execute(_request, _run):
        raise asyncio.CancelledError()

    dispatcher = dispatch_module.LocalAgentDispatcher(
        SimpleNamespace(state=SimpleNamespace(agent_execute_run=execute))
    )
    dispatcher.stopping = stopping
    owner = f"{dispatcher.worker_id}:run-stop"
    run = SimpleNamespace(
        id="run-stop", session_id="session-stop", task_id="task-stop",
        current_turn=2, current_step=1, lease_owner=owner, lease_generation=3,
        status="running", cancel_requested=cancel_requested,
    )
    monkeypatch.setattr(dispatch_module.Agents, "claim_run", Mock(return_value=run))
    monkeypatch.setattr(dispatch_module.Agents, "mark_run_running", Mock(return_value=run))
    monkeypatch.setattr(dispatch_module.Agents, "get_run", Mock(
        return_value=run,
        side_effect=RuntimeError("temporary database outage") if lookup_failed else None,
    ))
    finish = Mock()
    expire = Mock()
    cleanup = AsyncMock()
    monkeypatch.setattr(dispatch_module, "finish_agent_run", finish)
    monkeypatch.setattr(dispatch_module.Agents, "expire_run_lease", expire)
    monkeypatch.setattr(dispatch_module, "publish_agent_event", AsyncMock())
    monkeypatch.setitem(sys.modules, "open_webui.utils.harness_runtime", SimpleNamespace(
        cleanup_harness_run_relay_resources=cleanup,
    ))

    with pytest.raises(asyncio.CancelledError):
        await dispatcher._execute(run.id)

    if stopping and not cancel_requested:
        finish.assert_not_called()
        expire.assert_called_once_with(run.id, owner, 3)
    else:
        expire.assert_not_called()
        assert finish.call_count == 1
        metadata, status = finish.call_args.args
        assert status == "cancelled"
        assert metadata["agent_lease_owner"] == owner
        assert metadata["agent_lease_generation"] == 3
    assert not dispatcher.heartbeat_tasks
    assert not dispatcher.cancel_watch_tasks
    cleanup.assert_awaited_once()
