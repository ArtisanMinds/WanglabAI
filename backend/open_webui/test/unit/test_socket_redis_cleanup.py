"""Redis ownership and heartbeat races use a local, Lua-capable fake server."""

import asyncio

import fakeredis
import pytest

from open_webui.socket import utils


@pytest.fixture
def redis(monkeypatch):
    client = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(utils, "get_redis_connection", lambda *args, **kwargs: client)
    return client


def test_stale_lock_owner_cannot_renew_or_release_replacement(redis):
    first = utils.RedisLock("", "cleanup", 30)
    second = utils.RedisLock("", "cleanup", 30)
    assert first.aquire_lock()
    redis.delete("cleanup")
    assert second.aquire_lock()
    assert not first.renew_lock()
    first.release_lock()
    assert redis.get("cleanup") == second.lock_id
    assert second.renew_lock()
    second.release_lock()
    assert redis.get("cleanup") is None


def test_cleanup_preserves_heartbeat_refreshed_after_scan(redis):
    pool = utils.RedisDict("sessions", "")
    pool["old"] = {"last_seen_at": 1}
    pool["refreshed"] = {"last_seen_at": 1}
    assert {key for batch in pool.scan_batches() for key, _ in batch} == {"old", "refreshed"}
    pool["refreshed"] = {"last_seen_at": 100}
    assert pool.expire_sessions(50, "old", "refreshed") == 1
    assert "old" not in pool
    assert pool["refreshed"] == {"last_seen_at": 100}
    redis.hset("sessions", "malformed", "invalid json")
    assert pool.expire_sessions(50, "malformed") == 0


def test_usage_cleanup_keeps_new_connections_and_refreshed_heartbeats(redis):
    pool = utils.RedisDict("usage", "")
    pool["model"] = {"old": {"updated_at": 1}, "live": {"updated_at": 1}}
    list(pool.scan_batches())
    pool["model"] = {"old": {"updated_at": 1}, "live": {"updated_at": 100}, "new": {"updated_at": 100}}
    assert pool.expire_usage(50, "model") == 1
    assert pool["model"] == {"live": {"updated_at": 100}, "new": {"updated_at": 100}}
    assert pool.expire_usage(150, "model") == 2
    assert "model" not in pool


@pytest.mark.asyncio
async def test_cleanup_retries_after_contention_and_lock_loss(monkeypatch):
    from open_webui.socket import main

    acquired = 0
    renewals = 0
    finished = asyncio.Event()

    def acquire():
        nonlocal acquired
        acquired += 1
        return acquired > 1

    def renew():
        nonlocal renewals
        renewals += 1
        return renewals > 1

    async def sleep(_delay):
        if not main.SESSION_POOL:
            finished.set()
        await real_sleep(0)

    real_sleep = asyncio.sleep
    monkeypatch.setattr(main, "SESSION_POOL", {"expired": {"last_seen_at": 1}})
    monkeypatch.setattr(main, "session_aquire_func", acquire)
    monkeypatch.setattr(main, "session_renew_func", renew)
    monkeypatch.setattr(main, "session_release_func", lambda: None)
    monkeypatch.setattr(main.asyncio, "sleep", sleep)
    task = asyncio.create_task(main.periodic_session_pool_cleanup())
    try:
        await asyncio.wait_for(finished.wait(), timeout=3)
        assert acquired >= 3
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
