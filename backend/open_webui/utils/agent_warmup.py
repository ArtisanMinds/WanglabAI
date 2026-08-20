"""Best-effort authentication-time warmup for the isolated WangH runtime.

The control plane and the per-user Agent intentionally remain separate
containers. Provisioning the latter on the first prompt made the cold-start
cost visible to users, though, so authentication registers the same warmup
used by the UI shell before returning its response. The response does not wait
for Docker, but the first run can await the already-running task. One task is
shared per user and a successful result is remembered for a short TTL.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from open_webui.env import (
    AGENT_RUNTIME_PREWARM_ON_AUTH,
    AGENT_RUNTIME_PREWARM_SUCCESS_TTL_SECONDS,
    AGENT_RUNTIME_PREWARM_TIMEOUT_SECONDS,
)

log = logging.getLogger(__name__)

_state_lock = asyncio.Lock()
_inflight: dict[str, asyncio.Task[bool]] = {}
_successful_until: dict[str, float] = {}


async def _warm(request: Any, user: Any) -> bool:
    """Run the canonical router warmup with a bounded background lifetime."""

    # Import lazily: auths.py is imported while the application routers are
    # assembled, so importing the agents router at module import time would
    # introduce a circular dependency.
    from open_webui.routers.agents import warmup_agent_runtime

    started = time.monotonic()
    try:
        await asyncio.wait_for(
            warmup_agent_runtime(request, user),
            timeout=AGENT_RUNTIME_PREWARM_TIMEOUT_SECONDS,
        )
    except asyncio.CancelledError:
        raise
    except Exception:
        # Warmup must never make authentication fail.  The normal first-run
        # path will retry through the existing route resolver if this attempt
        # races a deployment restart or a transient Docker/API outage.
        log.info(
            "WangH authentication warmup failed for user %s after %.2fs",
            getattr(user, "id", "unknown"),
            time.monotonic() - started,
            exc_info=True,
        )
        return False

    async with _state_lock:
        _successful_until[str(user.id)] = (
            time.monotonic() + AGENT_RUNTIME_PREWARM_SUCCESS_TTL_SECONDS
        )
    log.debug(
        "WangH authentication warmup completed for user %s in %.2fs",
        getattr(user, "id", "unknown"),
        time.monotonic() - started,
    )
    return True


async def _registered_warmup(request: Any, user: Any, user_id: str) -> bool:
    """Run one warmup and remove only its own registry entry."""

    task = asyncio.current_task()
    try:
        return await _warm(request, user)
    finally:
        async with _state_lock:
            if _inflight.get(user_id) is task:
                _inflight.pop(user_id, None)


async def _shared_warmup_task(request: Any, user: Any) -> asyncio.Task[bool] | None:
    """Return the user task shared by auth, the UI shell, and first chat.

    This function only creates a task. Callers decide whether to await it. The
    task is placed in the registry before this function returns, closing the
    window in which auth and the first run could independently provision the
    same user container.
    """

    if not AGENT_RUNTIME_PREWARM_ON_AUTH or user is None:
        return None
    user_id = str(getattr(user, "id", "") or "")
    if not user_id:
        return None

    async with _state_lock:
        now = time.monotonic()
        if _successful_until.get(user_id, 0.0) > now:
            return None
        task = _inflight.get(user_id)
        if task is None or task.done():
            task = asyncio.create_task(
                _registered_warmup(request, user, user_id),
                name=f"wangh-auth-warmup-{user_id}",
            )
            _inflight[user_id] = task
        return task


async def start_agent_runtime_warmup(request: Any, user: Any) -> None:
    """Register warmup during auth without waiting for container startup."""

    await _shared_warmup_task(request, user)


async def schedule_agent_runtime_warmup(request: Any, user: Any) -> None:
    """Deduplicate and await one warmup for explicit readiness callers."""

    task = await _shared_warmup_task(request, user)
    if task is None:
        return

    await asyncio.shield(task)


async def await_agent_runtime_warmup(user: Any) -> bool:
    """Wait for an existing auth warmup before executing the first run.

    Direct API clients may never visit an auth/session endpoint, so a missing
    task is deliberately a no-op. Their normal route resolver provisions the
    isolated runtime on demand. Failures also fall through to that resolver.
    """

    if not AGENT_RUNTIME_PREWARM_ON_AUTH or user is None:
        return True
    user_id = str(getattr(user, "id", "") or "")
    if not user_id:
        return True
    async with _state_lock:
        task = _inflight.get(user_id)
    if task is None:
        return True
    try:
        return bool(await asyncio.shield(task))
    except asyncio.CancelledError:
        raise
    except Exception:
        log.info("WangH shared authentication warmup failed", exc_info=True)
        return False


async def stop_agent_runtime_warmups() -> None:
    """Cancel outstanding tasks during application shutdown/tests."""

    async with _state_lock:
        tasks = list(_inflight.values())
        _inflight.clear()
        _successful_until.clear()
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
