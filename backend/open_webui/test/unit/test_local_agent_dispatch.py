"""Unit coverage for the candidate in-process Agent dispatcher."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from open_webui.utils import local_agent_dispatch as dispatch_module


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
