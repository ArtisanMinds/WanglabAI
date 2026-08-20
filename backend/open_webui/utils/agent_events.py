"""Best-effort in-process wakeups for durable Agent event consumers.

The PostgreSQL event log remains the source of truth.  This small side channel
only tells consumers that a new row may be available, which removes the
polling interval when the executor and response stream share a WebUI process.
Consumers still use a bounded timeout and query the durable log after every
wakeup, so a process boundary, missed notification, or restart cannot lose an
event.
"""

from __future__ import annotations

import asyncio
import weakref

# Conditions are loop-local.  A weak registry avoids retaining one entry for
# every historical run while still allowing a publisher to wake an active
# stream immediately.
_conditions: weakref.WeakValueDictionary[tuple[int, str], asyncio.Condition] = (
    weakref.WeakValueDictionary()
)


def _condition(run_id: str) -> asyncio.Condition:
    loop = asyncio.get_running_loop()
    key = (id(loop), str(run_id))
    condition = _conditions.get(key)
    if condition is None:
        condition = asyncio.Condition()
        _conditions[key] = condition
    return condition


async def publish_agent_event(run_id: str) -> None:
    """Wake local consumers after an event has been durably committed."""

    if not run_id:
        return
    condition = _condition(run_id)
    async with condition:
        condition.notify_all()


async def wait_for_agent_event(run_id: str, timeout: float) -> bool:
    """Wait for a local hint, returning ``False`` when the fallback expires."""

    if not run_id:
        await asyncio.sleep(max(0.0, timeout))
        return False
    condition = _condition(run_id)
    try:
        async with condition:
            await asyncio.wait_for(condition.wait(), timeout=max(0.0, timeout))
        return True
    except asyncio.TimeoutError:
        return False
