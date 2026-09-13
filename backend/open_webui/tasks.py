# tasks.py
import asyncio
import json
import logging
import time
from typing import Dict, List, Optional
from uuid import uuid4

from redis.asyncio import Redis

from open_webui.env import REDIS_KEY_PREFIX

log = logging.getLogger(__name__)

# A dictionary to keep track of active tasks
tasks: Dict[str, asyncio.Task] = {}
item_tasks = {}
task_metadata: Dict[str, dict] = {}


REDIS_TASKS_KEY = f"{REDIS_KEY_PREFIX}:tasks"
REDIS_ITEM_TASKS_KEY = f"{REDIS_KEY_PREFIX}:tasks:item"
REDIS_TASK_LEASE_KEY = f"{REDIS_KEY_PREFIX}:tasks:lease"
REDIS_PUBSUB_CHANNEL = f"{REDIS_KEY_PREFIX}:tasks:commands"
REDIS_TASK_CANCEL_TIMEOUT_SECONDS = 3.0
REDIS_TASK_CANCEL_POLL_INTERVAL_SECONDS = 0.05
REDIS_TASK_LEASE_SECONDS = 60
REDIS_TASK_HEARTBEAT_SECONDS = 15


async def redis_task_command_listener(app):
    redis: Redis = app.state.redis
    pubsub = redis.pubsub()
    await pubsub.subscribe(REDIS_PUBSUB_CHANNEL)

    async for message in pubsub.listen():
        if message["type"] != "message":
            continue
        try:
            command = json.loads(message["data"])
            if command.get("action") == "stop":
                task_id = command.get("task_id")
                local_task = tasks.get(task_id)
                if local_task:
                    log.info("Cancelling distributed task %s", task_id)
                    local_task.cancel()
        except Exception as e:
            log.exception(f"Error handling distributed task command: {e}")


async def redis_task_heartbeat(redis: Redis):
    while True:
        try:
            await redis_refresh_task_leases(redis)
            await redis_prune_stale_tasks(redis)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Failed to refresh Redis task leases")

        await asyncio.sleep(REDIS_TASK_HEARTBEAT_SECONDS)


### ------------------------------
### REDIS-ENABLED HANDLERS
### ------------------------------


def _task_lease_key(task_id: str) -> str:
    return f"{REDIS_TASK_LEASE_KEY}:{task_id}"


def _encode_task_metadata(item_id: Optional[str], user_id: Optional[str]) -> str:
    return json.dumps({"item_id": item_id, "user_id": user_id})


def _decode_task_metadata(value) -> Optional[dict]:
    if value is None:
        return None
    if isinstance(value, bytes):
        value = value.decode()

    try:
        metadata = json.loads(value)
    except (TypeError, json.JSONDecodeError):
        metadata = None

    if isinstance(metadata, dict):
        return {
            "item_id": metadata.get("item_id") or None,
            "user_id": metadata.get("user_id") or None,
        }

    # Records created before task ownership was added stored only item_id.
    return {"item_id": value or None, "user_id": None}


async def redis_refresh_task_leases(redis: Redis):
    local_task_ids = list(task_metadata)
    if not local_task_ids:
        return

    pipe = redis.pipeline()
    for task_id in local_task_ids:
        # XX prevents a heartbeat snapshot from resurrecting a task whose
        # cleanup deleted its lease while this batch was being prepared.
        pipe.set(
            _task_lease_key(task_id),
            "1",
            ex=REDIS_TASK_LEASE_SECONDS,
            xx=True,
        )
    await pipe.execute()


async def redis_save_task(
    redis: Redis,
    task_id: str,
    item_id: Optional[str],
    user_id: Optional[str],
):
    pipe = redis.pipeline()
    pipe.set(
        _task_lease_key(task_id),
        "1",
        ex=REDIS_TASK_LEASE_SECONDS,
    )
    pipe.hset(
        REDIS_TASKS_KEY,
        task_id,
        _encode_task_metadata(item_id, user_id),
    )
    if item_id:
        pipe.sadd(f"{REDIS_ITEM_TASKS_KEY}:{item_id}", task_id)
    await pipe.execute()


async def redis_cleanup_task(redis: Redis, task_id: str, item_id: Optional[str]):
    pipe = redis.pipeline()
    pipe.hdel(REDIS_TASKS_KEY, task_id)
    if item_id:
        pipe.srem(f"{REDIS_ITEM_TASKS_KEY}:{item_id}", task_id)
    pipe.delete(_task_lease_key(task_id))
    await pipe.execute()


async def redis_list_tasks(redis: Redis) -> List[str]:
    active_task_ids = []
    for task_id in await redis.hkeys(REDIS_TASKS_KEY):
        if isinstance(task_id, bytes):
            task_id = task_id.decode()
        if await redis_get_task_metadata(redis, task_id) is not None:
            active_task_ids.append(task_id)
    return active_task_ids


async def redis_get_task_metadata(redis: Redis, task_id: str) -> Optional[dict]:
    metadata = _decode_task_metadata(await redis.hget(REDIS_TASKS_KEY, task_id))
    if metadata is None:
        return None

    if not await redis.exists(_task_lease_key(task_id)):
        await redis_cleanup_task(redis, task_id, metadata.get("item_id"))
        return None

    return metadata


async def redis_list_item_tasks(redis: Redis, item_id: str) -> List[str]:
    item_key = f"{REDIS_ITEM_TASKS_KEY}:{item_id}"
    active_task_ids = []
    for task_id in await redis.smembers(item_key):
        if isinstance(task_id, bytes):
            task_id = task_id.decode()
        if await redis_get_task_metadata(redis, task_id) is not None:
            active_task_ids.append(task_id)
        else:
            await redis.srem(item_key, task_id)
    return active_task_ids


async def redis_prune_stale_tasks(redis: Redis):
    await redis_list_tasks(redis)


async def redis_send_command(redis: Redis, command: dict):
    command_json = json.dumps(command)
    # RedisCluster doesn't expose publish() directly, but the
    # PUBLISH command broadcasts across all cluster nodes server-side.
    if hasattr(redis, "nodes_manager"):
        return await redis.execute_command(
            "PUBLISH", REDIS_PUBSUB_CHANNEL, command_json
        )
    return await redis.publish(REDIS_PUBSUB_CHANNEL, command_json)


async def cleanup_task(redis, task_id: str, id=None):
    """
    Remove a completed or canceled task from the global `tasks` dictionary.
    """
    tasks.pop(task_id, None)  # Remove the task if it exists
    task_metadata.pop(task_id, None)

    # If an ID is provided, remove the task from the item_tasks dictionary
    if id is not None and task_id in item_tasks.get(id, []):
        item_tasks[id].remove(task_id)
        if not item_tasks[id]:  # If no tasks left for this ID, remove the entry
            item_tasks.pop(id, None)

    if redis:
        try:
            await redis_cleanup_task(redis, task_id, id)
        except Exception:
            # The local lease is no longer refreshed, so another worker will
            # remove the Redis record after it expires.
            log.exception("Failed to clean up Redis task %s", task_id)


def _close_coroutine(coroutine):
    close = getattr(coroutine, "close", None)
    if callable(close):
        close()


async def create_task(redis, coroutine, id=None, user_id=None):
    """
    Create a new asyncio task and add it to the global task dictionary.
    """
    task_id = str(uuid4())  # Generate a unique ID for the task

    start = asyncio.Event()
    coroutine_started = False

    async def run_after_registration():
        nonlocal coroutine_started
        await start.wait()
        coroutine_started = True
        return await coroutine

    try:
        gated_coroutine = run_after_registration()
        task = asyncio.create_task(gated_coroutine)
    except BaseException:
        if "gated_coroutine" in locals():
            gated_coroutine.close()
        _close_coroutine(coroutine)
        raise

    # A task cancelled before its runner executes never enters the coroutine
    # body, so release the wrapped coroutine from the done callback as well.
    task.add_done_callback(
        lambda t: _close_coroutine(coroutine) if not coroutine_started else None
    )

    # Publish local ownership before the Redis record becomes visible. A stop
    # command received during registration can now cancel this gated task.
    tasks[task_id] = task
    task_metadata[task_id] = {"item_id": id, "user_id": user_id}

    # If an ID is provided, associate the task with that ID
    if id is not None:
        if item_tasks.get(id):
            item_tasks[id].append(task_id)
        else:
            item_tasks[id] = [task_id]

    if redis:
        try:
            await redis_save_task(redis, task_id, id, user_id)
        except BaseException:
            # A Redis Cluster pipeline can partially apply before raising.
            # Remove every possible fragment without replacing the original
            # registration exception with a cleanup failure.
            try:
                await redis_cleanup_task(redis, task_id, id)
            except BaseException:
                log.exception(
                    "Failed to clean up partially registered Redis task %s",
                    task_id,
                )

            task.cancel()
            try:
                await task
            except BaseException:
                pass
            await cleanup_task(None, task_id, id)
            _close_coroutine(coroutine)
            raise

    # Install cleanup before releasing the user coroutine. add_done_callback
    # also schedules cleanup if a stop command already cancelled the gate.
    task.add_done_callback(
        lambda t: asyncio.create_task(cleanup_task(redis, task_id, id))
    )
    start.set()

    return task_id, task


async def list_tasks(redis):
    """
    List all currently active task IDs.
    """
    if redis:
        return await redis_list_tasks(redis)
    return list(tasks.keys())


async def get_task_metadata(redis, task_id: str) -> Optional[dict]:
    if redis:
        return await redis_get_task_metadata(redis, task_id)
    if task_id not in tasks:
        return None
    return task_metadata.get(task_id, {"item_id": None, "user_id": None})


async def list_task_ids_by_item_id(redis, id):
    """
    List all tasks associated with a specific ID.
    """
    if redis:
        return await redis_list_item_tasks(redis, id)
    return item_tasks.get(id, [])


async def stop_task(redis, task_id: str):
    """
    Cancel a running task and remove it from the global task list.
    """
    if redis:
        if await redis_get_task_metadata(redis, task_id) is None:
            return {"status": False, "message": f"Task with ID {task_id} not found."}

        # Every worker receives the command; only the worker owning the task
        # cancels it. Do not report success until its cleanup removes the
        # shared task record.
        subscriber_count = await redis_send_command(
            redis,
            {
                "action": "stop",
                "task_id": task_id,
            },
        )
        if not subscriber_count:
            return {
                "status": False,
                "message": "No task worker received the stop signal.",
            }

        deadline = time.monotonic() + REDIS_TASK_CANCEL_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            if not await redis.hexists(REDIS_TASKS_KEY, task_id):
                return {
                    "status": True,
                    "message": f"Task {task_id} successfully cancelled.",
                }
            await asyncio.sleep(REDIS_TASK_CANCEL_POLL_INTERVAL_SECONDS)

        return {
            "status": False,
            "message": f"Timed out waiting for task {task_id} to stop.",
        }

    task = tasks.pop(task_id, None)
    if not task:
        return {"status": False, "message": f"Task with ID {task_id} not found."}

    task.cancel()  # Request task cancellation
    try:
        await task  # Wait for the task to handle the cancellation
    except asyncio.CancelledError:
        # Task successfully canceled
        return {"status": True, "message": f"Task {task_id} successfully stopped."}

    if task.cancelled() or task.done():
        return {"status": True, "message": f"Task {task_id} successfully cancelled."}

    return {"status": True, "message": f"Cancellation requested for {task_id}."}


async def stop_item_tasks(redis: Redis, item_id: str):
    """
    Stop all tasks associated with a specific item ID.
    """
    task_ids = await list_task_ids_by_item_id(redis, item_id)
    if not task_ids:
        return {"status": True, "message": f"No tasks found for item {item_id}."}

    for task_id in task_ids:
        result = await stop_task(redis, task_id)
        if not result["status"]:
            return result  # Return the first failure

    return {"status": True, "message": f"All tasks for item {item_id} stopped."}


async def has_active_tasks(redis, chat_id: str) -> bool:
    """Check if a chat has any active tasks."""
    task_ids = await list_task_ids_by_item_id(redis, chat_id)
    if task_ids:
        return True
    from open_webui.models.agents import Agents

    return Agents.has_active_run_for_chat(chat_id)


async def get_active_chat_ids(redis, chat_ids: List[str]) -> List[str]:
    """Filter a list of chat_ids to only those with active tasks."""
    from open_webui.models.agents import Agents

    chat_ids = list(dict.fromkeys(chat_ids))
    if not chat_ids:
        return []
    active = set(await asyncio.to_thread(Agents.active_chat_ids, chat_ids))
    pending = [chat_id for chat_id in chat_ids if chat_id not in active]
    for offset in range(0, len(pending), 32):
        batch = pending[offset:offset + 32]
        tasks_by_chat = await asyncio.gather(*(list_task_ids_by_item_id(redis, chat_id) for chat_id in batch))
        active.update(chat_id for chat_id, task_ids in zip(batch, tasks_by_chat) if task_ids)
    return [chat_id for chat_id in chat_ids if chat_id in active]
