import asyncio
from unittest.mock import AsyncMock
import pytest
from open_webui.utils.dsh_workspace_cache import WorkspaceListingCache


@pytest.mark.asyncio
async def test_scoped_cache_coalesces_and_expires_without_cancelled_reader_damage():
    now = [0.0]
    cache = WorkspaceListingCache(clock=lambda: now[0])
    entered, release = asyncio.Event(), asyncio.Event()
    async def produce():
        entered.set()
        await release.wait()
        return 200, b'listing'
    producer = AsyncMock(side_effect=produce)
    first = asyncio.create_task(cache.read(('account-session', 'executor', '/root'), producer))
    await entered.wait()
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    second = asyncio.create_task(cache.read(('account-session', 'executor', '/root'), producer))
    release.set()
    assert await second == (200, b'listing')
    assert await cache.read(('account-session', 'executor', '/root'), producer) == (200, b'listing')
    producer.assert_awaited_once()
    await cache.read(('other-account', 'executor', '/root'), producer)
    await cache.read(('account-session', 'new-executor', '/root'), producer)
    assert producer.await_count == 3
    now[0] = 2
    await cache.read(('account-session', 'executor', '/root'), producer)
    assert producer.await_count == 4


@pytest.mark.asyncio
async def test_mutation_discards_old_inflight_results_and_cache_stays_bounded():
    cache = WorkspaceListingCache(max_entries=2)
    entered, release = asyncio.Event(), asyncio.Event()
    async def old():
        entered.set()
        await release.wait()
        return 200, b'old'
    request = asyncio.create_task(cache.read(('mine', 'route'), old))
    await entered.wait()
    cache.invalidate('mine')
    fresh = AsyncMock(return_value=(200, b'new'))
    assert await cache.read(('mine', 'route'), fresh) == (200, b'new')
    release.set()
    assert await request == (200, b'old')
    assert await cache.read(('mine', 'route'), fresh) == (200, b'new')
    fresh.assert_awaited_once()
    for index in range(10):
        await cache.read(('mine', index), fresh)
    assert len(cache.values) == 2
    assert not cache.pending


def test_mutation_wakes_only_retained_observers_in_its_namespace():
    cache = WorkspaceListingCache()
    first, peer, other = asyncio.Event(), asyncio.Event(), asyncio.Event()
    stop_first = cache.observe('mine', first)
    stop_peer = cache.observe('mine', peer)
    stop_other = cache.observe('other', other)
    stop_first()
    cache.invalidate('mine')
    assert not first.is_set()
    assert peer.is_set()
    assert not other.is_set()
    stop_first()
    stop_peer()
    stop_other()
    assert not cache.observers
