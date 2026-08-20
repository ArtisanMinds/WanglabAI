import asyncio
import os

import pytest

os.environ.setdefault("ENABLE_DB_MIGRATIONS", "False")

from open_webui.utils import agent_api
from open_webui.utils.agent_events import publish_agent_event, wait_for_agent_event


class _Request:
    async def is_disconnected(self):
        return False


@pytest.mark.asyncio
async def test_event_signal_wakes_waiter_without_waiting_for_timeout():
    waiter = asyncio.create_task(wait_for_agent_event("run-fast", 1.0))
    await asyncio.sleep(0)
    started = asyncio.get_running_loop().time()
    await publish_agent_event("run-fast")

    assert await waiter is True
    assert asyncio.get_running_loop().time() - started < 0.2


@pytest.mark.asyncio
async def test_event_signal_has_bounded_polling_fallback():
    started = asyncio.get_running_loop().time()
    assert await wait_for_agent_event("run-timeout", 0.01) is False
    assert asyncio.get_running_loop().time() - started < 0.5


@pytest.mark.asyncio
async def test_api_wait_prefers_event_signal_over_poll_interval():
    waiter = asyncio.create_task(
        agent_api._wait_for_run_event(_Request(), "run-api", 1.0)
    )
    await asyncio.sleep(0)
    await publish_agent_event("run-api")

    await asyncio.wait_for(waiter, timeout=0.2)
