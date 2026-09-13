import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from open_webui import tasks as task_module


def test_local_task_metadata_tracks_owner_and_item():
    async def run_test():
        started = asyncio.Event()

        async def run_forever():
            started.set()
            await asyncio.Event().wait()

        task_id, task = await task_module.create_task(
            None,
            run_forever(),
            id="chat-1",
            user_id="user-1",
        )
        await started.wait()

        assert await task_module.get_task_metadata(None, task_id) == {
            "item_id": "chat-1",
            "user_id": "user-1",
        }

        await task_module.stop_task(None, task_id)
        assert task.cancelled()

        for _ in range(10):
            if task_id not in task_module.task_metadata:
                break
            await asyncio.sleep(0)

        assert task_id not in task_module.tasks
        assert task_id not in task_module.task_metadata
        assert "chat-1" not in task_module.item_tasks

    asyncio.run(run_test())


def test_task_without_item_does_not_leave_none_index():
    async def run_test():
        task_id, task = await task_module.create_task(None, asyncio.sleep(0))
        await task

        for _ in range(10):
            if task_id not in task_module.tasks:
                break
            await asyncio.sleep(0)

        assert task_id not in task_module.tasks
        assert task_id not in task_module.task_metadata
        assert None not in task_module.item_tasks

    asyncio.run(run_test())


def test_legacy_redis_task_metadata_remains_readable():
    assert task_module._decode_task_metadata("chat-1") == {
        "item_id": "chat-1",
        "user_id": None,
    }


def test_owned_redis_task_metadata_round_trips():
    assert task_module._decode_task_metadata(
        '{"item_id": "chat-1", "user_id": "user-1"}'
    ) == {"item_id": "chat-1", "user_id": "user-1"}


def test_redis_task_registration_has_expiring_lease():
    pipeline = MagicMock()
    pipeline.execute = AsyncMock(return_value=[True, 1, 1])
    redis = MagicMock()
    redis.pipeline.return_value = pipeline

    asyncio.run(task_module.redis_save_task(redis, "task-1", "chat-1", "user-1"))

    pipeline.set.assert_called_once_with(
        task_module._task_lease_key("task-1"),
        "1",
        ex=task_module.REDIS_TASK_LEASE_SECONDS,
    )


def test_redis_heartbeat_cannot_recreate_a_deleted_lease():
    pipeline = MagicMock()
    pipeline.execute = AsyncMock(return_value=[False])
    redis = MagicMock()
    redis.pipeline.return_value = pipeline

    task_module.task_metadata["task-1"] = {
        "item_id": "chat-1",
        "user_id": "user-1",
    }
    try:
        asyncio.run(task_module.redis_refresh_task_leases(redis))
    finally:
        task_module.task_metadata.pop("task-1", None)

    pipeline.set.assert_called_once_with(
        task_module._task_lease_key("task-1"),
        "1",
        ex=task_module.REDIS_TASK_LEASE_SECONDS,
        xx=True,
    )
    pipeline.hset.assert_not_called()
    pipeline.sadd.assert_not_called()


def test_stale_redis_task_is_removed_when_lease_expires():
    redis = MagicMock()
    redis.hget = AsyncMock(return_value='{"item_id": "chat-1", "user_id": "user-1"}')
    redis.exists = AsyncMock(return_value=False)
    cleanup = AsyncMock()

    with patch.object(task_module, "redis_cleanup_task", cleanup):
        result = asyncio.run(task_module.redis_get_task_metadata(redis, "task-1"))

    assert result is None
    cleanup.assert_awaited_once_with(redis, "task-1", "chat-1")


def test_redis_cleanup_only_removes_its_item_member():
    pipeline = MagicMock()
    pipeline.execute = AsyncMock(return_value=[1, 1, 1])
    redis = MagicMock()
    redis.pipeline.return_value = pipeline

    asyncio.run(task_module.redis_cleanup_task(redis, "task-1", "chat-1"))

    pipeline.srem.assert_called_once_with(
        f"{task_module.REDIS_ITEM_TASKS_KEY}:chat-1", "task-1"
    )
    pipeline.delete.assert_called_once_with(task_module._task_lease_key("task-1"))
    pipeline.scard.assert_not_called()


def test_stop_during_redis_registration_cannot_start_coroutine():
    async def run_test():
        started = asyncio.Event()
        redis = MagicMock()
        cleanup = AsyncMock()

        async def user_coroutine():
            started.set()

        coroutine = user_coroutine()
        existing_task_ids = set(task_module.tasks)

        async def cancel_while_registering(*_args):
            task_id = next(iter(set(task_module.tasks) - existing_task_ids))
            assert task_id in task_module.task_metadata
            assert task_id in task_module.item_tasks["chat-race"]
            task_module.tasks[task_id].cancel()
            await asyncio.sleep(0)
            assert not started.is_set()

        with (
            patch.object(
                task_module,
                "redis_save_task",
                AsyncMock(side_effect=cancel_while_registering),
            ),
            patch.object(task_module, "redis_cleanup_task", cleanup),
        ):
            task_id, task = await task_module.create_task(
                redis,
                coroutine,
                id="chat-race",
                user_id="user-1",
            )
            assert task.cancelled()

            for _ in range(10):
                if task_id not in task_module.tasks:
                    break
                await asyncio.sleep(0)

        assert not started.is_set()
        assert coroutine.cr_frame is None
        assert task_id not in task_module.tasks
        assert task_id not in task_module.task_metadata
        assert "chat-race" not in task_module.item_tasks
        cleanup.assert_awaited_once_with(redis, task_id, "chat-race")

    asyncio.run(run_test())


def test_registration_cleanup_failure_preserves_original_exception():
    async def run_test():
        redis = MagicMock()

        async def user_coroutine():
            await asyncio.sleep(0)

        coroutine = user_coroutine()
        original_task_ids = set(task_module.tasks)

        with patch.object(
            task_module,
            "redis_save_task",
            AsyncMock(side_effect=RuntimeError("register-error")),
        ), patch.object(
            task_module,
            "redis_cleanup_task",
            AsyncMock(side_effect=RuntimeError("cleanup-error")),
        ) as cleanup:
            with pytest.raises(RuntimeError, match="register-error"):
                await task_module.create_task(
                    redis,
                    coroutine,
                    id="chat-failed",
                    user_id="user-1",
                )

        assert coroutine.cr_frame is None
        assert set(task_module.tasks) == original_task_ids
        assert "chat-failed" not in task_module.item_tasks
        cleanup.assert_awaited_once()

    asyncio.run(run_test())


def test_active_chat_checks_merge_native_and_live_tasks_without_serial_waits(monkeypatch):
    from open_webui.models.agents import Agents

    monkeypatch.setattr(Agents, "active_chat_ids", lambda ids: ["native"])

    async def run_test():
        started = set()
        all_started = asyncio.Event()

        async def lookup(_redis, chat_id):
            started.add(chat_id)
            if started == {"live", "idle"}:
                all_started.set()
            await asyncio.wait_for(all_started.wait(), timeout=1)
            return ["task"] if chat_id == "live" else []

        monkeypatch.setattr(task_module, "list_task_ids_by_item_id", lookup)
        assert await task_module.get_active_chat_ids(None, ["native", "live", "idle", "live"]) == ["native", "live"]

    asyncio.run(run_test())
