import asyncio
import random

import socketio
import logging
import sys
import time
from typing import Dict, Set
from redis import asyncio as aioredis
import pycrdt as Y

from open_webui.models.users import Users, UserNameResponse
from open_webui.models.chats import Chats
from open_webui.utils.redis import (
    get_sentinels_from_env,
    get_sentinel_url_from_env,
)

from open_webui.config import (
    CORS_ALLOW_ORIGIN,
)

from open_webui.env import (
    VERSION,
    ENABLE_WEBSOCKET_SUPPORT,
    WEBSOCKET_MANAGER,
    WEBSOCKET_REDIS_URL,
    WEBSOCKET_REDIS_CLUSTER,
    WEBSOCKET_REDIS_LOCK_TIMEOUT,
    WEBSOCKET_SENTINEL_PORT,
    WEBSOCKET_SENTINEL_HOSTS,
    REDIS_KEY_PREFIX,
    WEBSOCKET_REDIS_OPTIONS,
    WEBSOCKET_SERVER_PING_TIMEOUT,
    WEBSOCKET_SERVER_PING_INTERVAL,
    WEBSOCKET_SERVER_LOGGING,
    WEBSOCKET_SERVER_ENGINEIO_LOGGING,
    WEBSOCKET_EVENT_CALLER_TIMEOUT,
)
from open_webui.utils.auth import get_verified_user_by_token
from open_webui.utils.chat_id import is_saved_chat_id
from open_webui.socket.utils import RedisDict, RedisLock, YdocManager
from open_webui.utils.redis import get_redis_connection
from open_webui.utils.access_control import has_permission


from open_webui.env import (
    GLOBAL_LOG_LEVEL,
)

logging.basicConfig(stream=sys.stdout, level=GLOBAL_LOG_LEVEL)
log = logging.getLogger(__name__)


REDIS = None

# Configure CORS for Socket.IO
SOCKETIO_CORS_ORIGINS = "*" if CORS_ALLOW_ORIGIN == ["*"] else CORS_ALLOW_ORIGIN

if WEBSOCKET_MANAGER == "redis":
    if WEBSOCKET_SENTINEL_HOSTS:
        mgr = socketio.AsyncRedisManager(
            get_sentinel_url_from_env(
                WEBSOCKET_REDIS_URL, WEBSOCKET_SENTINEL_HOSTS, WEBSOCKET_SENTINEL_PORT
            ),
            redis_options=WEBSOCKET_REDIS_OPTIONS,
        )
    else:
        mgr = socketio.AsyncRedisManager(
            WEBSOCKET_REDIS_URL, redis_options=WEBSOCKET_REDIS_OPTIONS
        )
    sio = socketio.AsyncServer(
        cors_allowed_origins=SOCKETIO_CORS_ORIGINS,
        async_mode="asgi",
        transports=(["websocket"] if ENABLE_WEBSOCKET_SUPPORT else ["polling"]),
        allow_upgrades=ENABLE_WEBSOCKET_SUPPORT,
        always_connect=True,
        client_manager=mgr,
        logger=WEBSOCKET_SERVER_LOGGING,
        ping_interval=WEBSOCKET_SERVER_PING_INTERVAL,
        ping_timeout=WEBSOCKET_SERVER_PING_TIMEOUT,
        engineio_logger=WEBSOCKET_SERVER_ENGINEIO_LOGGING,
    )
else:
    sio = socketio.AsyncServer(
        cors_allowed_origins=SOCKETIO_CORS_ORIGINS,
        async_mode="asgi",
        transports=(["websocket"] if ENABLE_WEBSOCKET_SUPPORT else ["polling"]),
        allow_upgrades=ENABLE_WEBSOCKET_SUPPORT,
        always_connect=True,
        logger=WEBSOCKET_SERVER_LOGGING,
        ping_interval=WEBSOCKET_SERVER_PING_INTERVAL,
        ping_timeout=WEBSOCKET_SERVER_PING_TIMEOUT,
        engineio_logger=WEBSOCKET_SERVER_ENGINEIO_LOGGING,
    )


# Timeout duration in seconds
TIMEOUT_DURATION = 3
SESSION_POOL_TIMEOUT = 120  # seconds without heartbeat before session is reaped

# Dictionary to maintain the user pool

if WEBSOCKET_MANAGER == "redis":
    log.debug("Using Redis to manage websockets.")
    REDIS = get_redis_connection(
        redis_url=WEBSOCKET_REDIS_URL,
        redis_sentinels=get_sentinels_from_env(
            WEBSOCKET_SENTINEL_HOSTS, WEBSOCKET_SENTINEL_PORT
        ),
        redis_cluster=WEBSOCKET_REDIS_CLUSTER,
        async_mode=True,
    )

    redis_sentinels = get_sentinels_from_env(
        WEBSOCKET_SENTINEL_HOSTS, WEBSOCKET_SENTINEL_PORT
    )

    MODELS = RedisDict(
        f"{REDIS_KEY_PREFIX}:models",
        redis_url=WEBSOCKET_REDIS_URL,
        redis_sentinels=redis_sentinels,
        redis_cluster=WEBSOCKET_REDIS_CLUSTER,
    )

    SESSION_POOL = RedisDict(
        f"{REDIS_KEY_PREFIX}:session_pool",
        redis_url=WEBSOCKET_REDIS_URL,
        redis_sentinels=redis_sentinels,
        redis_cluster=WEBSOCKET_REDIS_CLUSTER,
    )
    USAGE_POOL = RedisDict(
        f"{REDIS_KEY_PREFIX}:usage_pool",
        redis_url=WEBSOCKET_REDIS_URL,
        redis_sentinels=redis_sentinels,
        redis_cluster=WEBSOCKET_REDIS_CLUSTER,
    )

    clean_up_lock = RedisLock(
        redis_url=WEBSOCKET_REDIS_URL,
        lock_name=f"{REDIS_KEY_PREFIX}:usage_cleanup_lock",
        timeout_secs=WEBSOCKET_REDIS_LOCK_TIMEOUT,
        redis_sentinels=redis_sentinels,
        redis_cluster=WEBSOCKET_REDIS_CLUSTER,
    )
    aquire_func = clean_up_lock.aquire_lock
    renew_func = clean_up_lock.renew_lock
    release_func = clean_up_lock.release_lock

    session_cleanup_lock = RedisLock(
        redis_url=WEBSOCKET_REDIS_URL,
        lock_name=f"{REDIS_KEY_PREFIX}:session_cleanup_lock",
        timeout_secs=WEBSOCKET_REDIS_LOCK_TIMEOUT,
        redis_sentinels=redis_sentinels,
        redis_cluster=WEBSOCKET_REDIS_CLUSTER,
    )
    session_aquire_func = session_cleanup_lock.aquire_lock
    session_renew_func = session_cleanup_lock.renew_lock
    session_release_func = session_cleanup_lock.release_lock
else:
    MODELS = {}

    SESSION_POOL = {}
    USAGE_POOL = {}

    aquire_func = release_func = renew_func = lambda: True
    session_aquire_func = session_release_func = session_renew_func = lambda: True


YDOC_MANAGER = YdocManager(
    redis=REDIS,
    redis_key_prefix=f"{REDIS_KEY_PREFIX}:ydoc:documents",
)


async def _periodic_pool_cleanup(pool, acquire, renew, release, interval, cleanup):
    """Retry lock ownership indefinitely and keep Redis scans off the socket loop."""
    retry_delay = random.uniform(
        WEBSOCKET_REDIS_LOCK_TIMEOUT / 2, WEBSOCKET_REDIS_LOCK_TIMEOUT
    )
    renew_interval = max(WEBSOCKET_REDIS_LOCK_TIMEOUT / 2, 0.5)
    while True:
        try:
            if not await asyncio.to_thread(acquire):
                await asyncio.sleep(retry_delay)
                continue
            try:
                while await asyncio.to_thread(renew):
                    cutoff = int(time.time()) - interval
                    batches = (
                        pool.scan_batches()
                        if isinstance(pool, RedisDict)
                        else iter([list(pool.items())])
                    )
                    next_renewal = time.monotonic() + renew_interval
                    lock_lost = False
                    while (batch := await asyncio.to_thread(next, batches, None)) is not None:
                        if time.monotonic() >= next_renewal:
                            if not await asyncio.to_thread(renew):
                                lock_lost = True
                                break
                            next_renewal = time.monotonic() + renew_interval
                        await cleanup(batch, cutoff)
                        await asyncio.sleep(0)
                    if lock_lost:
                        break
                    next_cleanup = time.monotonic() + interval
                    while (remaining := next_cleanup - time.monotonic()) > 0:
                        await asyncio.sleep(min(renew_interval, remaining))
                        if not await asyncio.to_thread(renew):
                            lock_lost = True
                            break
                    if lock_lost:
                        break
            finally:
                await asyncio.to_thread(release)
        except Exception:
            log.exception("Socket pool cleanup failed; retrying after Redis recovers")
            await asyncio.sleep(retry_delay)


async def periodic_session_pool_cleanup():
    """Reap orphaned sessions while preserving concurrent heartbeats."""
    async def cleanup(batch, cutoff):
        expired = [
            sid for sid, entry in batch
            if entry and entry.get("last_seen_at", 0) < cutoff
        ]
        if isinstance(SESSION_POOL, RedisDict):
            await asyncio.to_thread(SESSION_POOL.expire_sessions, cutoff, *expired)
        else:
            for sid in expired:
                entry = SESSION_POOL.get(sid)
                if entry and entry.get("last_seen_at", 0) < cutoff:
                    SESSION_POOL.pop(sid, None)

    await _periodic_pool_cleanup(
        SESSION_POOL, session_aquire_func, session_renew_func, session_release_func,
        SESSION_POOL_TIMEOUT, cleanup,
    )


async def periodic_usage_pool_cleanup():
    """Expire stale model activity without dropping new connection updates."""
    async def cleanup(batch, cutoff):
        if isinstance(USAGE_POOL, RedisDict):
            await asyncio.to_thread(USAGE_POOL.expire_usage, cutoff, *(key for key, _ in batch))
        else:
            for model_id, _ in batch:
                connections = USAGE_POOL.get(model_id)
                if connections is None:
                    continue
                for sid, details in list(connections.items()):
                    if details["updated_at"] < cutoff:
                        del connections[sid]
                if not connections:
                    USAGE_POOL.pop(model_id, None)

    await _periodic_pool_cleanup(
        USAGE_POOL, aquire_func, renew_func, release_func, TIMEOUT_DURATION, cleanup,
    )


app = socketio.ASGIApp(
    sio,
    socketio_path="/ws/socket.io",
)


def get_models_in_use():
    # List models that are currently in use
    models_in_use = list(USAGE_POOL.keys())
    return models_in_use


def get_session_ids_from_room(room):
    """Get all session IDs from a specific room."""
    active_session_ids = sio.manager.get_participants(
        namespace="/",
        room=room,
    )
    return [session_id[0] for session_id in active_session_ids]


def get_user_ids_from_room(room):
    active_session_ids = get_session_ids_from_room(room)

    active_user_ids = list(
        set(
            [
                SESSION_POOL.get(session_id)["id"]
                for session_id in active_session_ids
                if SESSION_POOL.get(session_id) is not None
            ]
        )
    )
    return active_user_ids


async def emit_to_users(event: str, data: dict, user_ids: list[str]):
    """
    Send a message to specific users using their user:{id} rooms.

    Args:
        event (str): The event name to emit.
        data (dict): The payload/data to send.
        user_ids (list[str]): The target users' IDs.
    """
    try:
        for user_id in user_ids:
            await sio.emit(event, data, room=f"user:{user_id}")
    except Exception as e:
        log.debug(f"Failed to emit event {event} to users {user_ids}: {e}")


async def enter_room_for_users(room: str, user_ids: list[str]):
    """
    Make all sessions of a user join a specific room.
    Args:
        room (str): The room to join.
        user_ids (list[str]): The target user's IDs.
    """
    try:
        for user_id in user_ids:
            session_ids = get_session_ids_from_room(f"user:{user_id}")
            for sid in session_ids:
                await sio.enter_room(sid, room)
    except Exception as e:
        log.debug(f"Failed to make users {user_ids} join room {room}: {e}")


async def disconnect_user_sessions(user_id: str):
    """Disconnect every Socket.IO session of a user (OpenWebUI 977d638af).

    SESSION_POOL caches the user row at connection time.  After a role change
    or account deletion the client reconnects and re-authenticates through
    ``get_verified_user_by_token``; a demoted ``pending`` account is refused.
    With the Redis manager the disconnect is published to every worker.
    """
    try:
        session_ids = get_session_ids_from_room(f"user:{user_id}")
        for sid in session_ids:
            await sio.disconnect(sid)
        if session_ids:
            log.info(
                "Disconnected %s socket session(s) for user %s",
                len(session_ids),
                user_id,
            )
    except Exception as e:
        log.warning(f"Failed to disconnect sessions for user {user_id}: {e}")


@sio.on("usage")
async def usage(sid, data):
    if sid in SESSION_POOL:
        model_id = data["model"]
        # Record the timestamp for the last update
        current_time = int(time.time())

        # Store the new usage data and task
        USAGE_POOL[model_id] = {
            **(USAGE_POOL[model_id] if model_id in USAGE_POOL else {}),
            sid: {"updated_at": current_time},
        }


@sio.event
async def connect(sid, environ, auth):
    user = None
    if auth and "token" in auth:
        scope = (environ or {}).get("asgi.scope") or {}
        fastapi_app = scope.get("app")
        redis = getattr(getattr(fastapi_app, "state", None), "redis", None) or REDIS
        user = await get_verified_user_by_token(auth["token"], redis)

        if user:
            SESSION_POOL[sid] = {
                **user.model_dump(
                    exclude=[
                        "profile_image_url",
                        "profile_banner_image_url",
                        "date_of_birth",
                        "bio",
                        "gender",
                    ]
                ),
                "last_seen_at": int(time.time()),
            }
            await sio.enter_room(sid, f"user:{user.id}")


@sio.on("user-join")
async def user_join(sid, data):

    auth = data["auth"] if "auth" in data else None
    if not auth or "token" not in auth:
        return

    environ = sio.get_environ(sid) or {}
    scope = environ.get("asgi.scope") or {}
    fastapi_app = scope.get("app")
    redis = getattr(getattr(fastapi_app, "state", None), "redis", None) or REDIS
    user = await get_verified_user_by_token(auth["token"], redis)
    if not user:
        return

    SESSION_POOL[sid] = {
        **user.model_dump(
            exclude=[
                "profile_image_url",
                "profile_banner_image_url",
                "date_of_birth",
                "bio",
                "gender",
            ]
        ),
        "last_seen_at": int(time.time()),
    }

    await sio.enter_room(sid, f"user:{user.id}")

    return {"id": user.id, "name": user.name}


@sio.on("heartbeat")
async def heartbeat(sid, data):
    user = SESSION_POOL.get(sid)
    if user:
        SESSION_POOL[sid] = {**user, "last_seen_at": int(time.time())}
        await asyncio.to_thread(Users.update_last_active_by_id, user["id"])


# No WangH surface enables collaborative documents (RichTextInput's
# ``collaboration`` prop is never set).  The upstream handlers below have no
# per-document authorization and no size cap, so any verified user could read
# or append to any document room in shared Redis.  Refuse them until a real
# consumer with an access model exists.
YDOC_COLLABORATION_ENABLED = False


def _reject_ydoc_event(sid, event: str) -> bool:
    if YDOC_COLLABORATION_ENABLED:
        return False
    log.debug("Rejected %s from %s: collaborative documents are disabled", event, sid)
    return True


@sio.on("ydoc:document:join")
async def ydoc_document_join(sid, data):
    """Handle user joining a document"""
    if _reject_ydoc_event(sid, "ydoc:document:join"):
        return
    user = SESSION_POOL.get(sid)
    if not user:
        return

    try:
        document_id = data["document_id"]

        user_id = data.get("user_id", sid)
        user_name = data.get("user_name", "Anonymous")
        user_color = data.get("user_color", "#000000")

        log.info(f"User {user_id} joining document {document_id}")
        await YDOC_MANAGER.add_user(document_id=document_id, user_id=sid)

        # Join Socket.IO room
        await sio.enter_room(sid, f"doc_{document_id}")

        active_session_ids = get_session_ids_from_room(f"doc_{document_id}")

        # Get the Yjs document state
        ydoc = Y.Doc()
        updates = await YDOC_MANAGER.get_updates(document_id)
        for update in updates:
            ydoc.apply_update(bytes(update))

        # Encode the entire document state as an update
        state_update = ydoc.get_update()
        await sio.emit(
            "ydoc:document:state",
            {
                "document_id": document_id,
                "state": list(state_update),  # Convert bytes to list for JSON
                "sessions": active_session_ids,
            },
            room=sid,
        )

        # Notify other users about the new user
        await sio.emit(
            "ydoc:user:joined",
            {
                "document_id": document_id,
                "user_id": user_id,
                "user_name": user_name,
                "user_color": user_color,
            },
            room=f"doc_{document_id}",
            skip_sid=sid,
        )

        log.info(f"User {user_id} successfully joined document {document_id}")

    except Exception as e:
        log.error(f"Error in yjs_document_join: {e}")
        await sio.emit("error", {"message": "Failed to join document"}, room=sid)


@sio.on("ydoc:document:state")
async def yjs_document_state(sid, data):
    """Send the current state of the Yjs document to the user"""
    if _reject_ydoc_event(sid, "ydoc:document:state"):
        return
    try:
        document_id = data["document_id"]
        room = f"doc_{document_id}"

        active_session_ids = get_session_ids_from_room(room)

        if sid not in active_session_ids:
            log.warning(f"Session {sid} not in room {room}. Cannot send state.")
            return

        if not await YDOC_MANAGER.document_exists(document_id):
            log.warning(f"Document {document_id} not found")
            return

        # Get the Yjs document state
        ydoc = Y.Doc()
        updates = await YDOC_MANAGER.get_updates(document_id)
        for update in updates:
            ydoc.apply_update(bytes(update))

        # Encode the entire document state as an update
        state_update = ydoc.get_update()

        await sio.emit(
            "ydoc:document:state",
            {
                "document_id": document_id,
                "state": list(state_update),  # Convert bytes to list for JSON
                "sessions": active_session_ids,
            },
            room=sid,
        )
    except Exception as e:
        log.error(f"Error in yjs_document_state: {e}")


@sio.on("ydoc:document:update")
async def yjs_document_update(sid, data):
    """Handle Yjs document updates"""
    if _reject_ydoc_event(sid, "ydoc:document:update"):
        return
    user = SESSION_POOL.get(sid)
    if not user:
        return

    try:
        document_id = data["document_id"]
        room = f"doc_{document_id}"
        if room not in sio.rooms(sid):
            return

        user_id = user["id"]

        update = data["update"]  # List of bytes from frontend

        await YDOC_MANAGER.append_to_updates(
            document_id=document_id,
            update=update,  # Convert list of bytes to bytes
        )

        # Broadcast update to all other users in the document
        await sio.emit(
            "ydoc:document:update",
            {
                "document_id": document_id,
                "user_id": user_id,
                "update": update,
                "socket_id": sid,  # Add socket_id to match frontend filtering
            },
            room=room,
            skip_sid=sid,
        )

    except Exception as e:
        log.error(f"Error in yjs_document_update: {e}")


@sio.on("ydoc:document:leave")
async def yjs_document_leave(sid, data):
    """Handle user leaving a document"""
    user = SESSION_POOL.get(sid)
    if not user:
        return

    try:
        document_id = data["document_id"]
        room = f"doc_{document_id}"
        if room not in sio.rooms(sid):
            return

        user_id = user["id"]

        log.info(f"User {user_id} leaving document {document_id}")

        # Remove user from the document
        await YDOC_MANAGER.remove_user(document_id=document_id, user_id=sid)

        # Leave Socket.IO room
        await sio.leave_room(sid, room)

        # Notify other users
        await sio.emit(
            "ydoc:user:left",
            {"document_id": document_id, "user_id": user_id},
            room=room,
        )

        if (
            await YDOC_MANAGER.document_exists(document_id)
            and len(await YDOC_MANAGER.get_users(document_id)) == 0
        ):
            log.info(f"Cleaning up document {document_id} as no users are left")
            await YDOC_MANAGER.clear_document(document_id)

    except Exception as e:
        log.error(f"Error in yjs_document_leave: {e}")


@sio.on("ydoc:awareness:update")
async def yjs_awareness_update(sid, data):
    """Handle awareness updates (cursors, selections, etc.)"""
    if _reject_ydoc_event(sid, "ydoc:awareness:update"):
        return
    user = SESSION_POOL.get(sid)
    if not user:
        return

    try:
        document_id = data["document_id"]
        room = f"doc_{document_id}"
        if room not in sio.rooms(sid):
            return
        update = data["update"]

        # Broadcast to the room; user_id is the authenticated identity, not client-supplied
        await sio.emit(
            "ydoc:awareness:update",
            {"document_id": document_id, "user_id": user["id"], "update": update},
            room=room,
            skip_sid=sid,
        )

    except Exception as e:
        log.error(f"Error in yjs_awareness_update: {e}")


@sio.event
async def disconnect(sid):
    if sid in SESSION_POOL:
        user = SESSION_POOL[sid]
        del SESSION_POOL[sid]

        # Clean up USAGE_POOL entries for this session
        for model_id in list(USAGE_POOL.keys()):
            connections = USAGE_POOL.get(model_id)
            if connections and sid in connections:
                del connections[sid]
                if not connections:
                    del USAGE_POOL[model_id]
                else:
                    USAGE_POOL[model_id] = connections

        await YDOC_MANAGER.remove_user_from_all_documents(sid)
    else:
        pass
        # print(f"Unknown session ID {sid} disconnected")


def get_event_emitter(request_info, update_db=True):
    async def __event_emitter__(event_data, persist=True):
        user_id = request_info["user_id"]
        chat_id = request_info["chat_id"]
        message_id = request_info["message_id"]

        await sio.emit(
            "events",
            {
                "chat_id": chat_id,
                "message_id": message_id,
                "data": event_data,
            },
            room=f"user:{user_id}",
        )

        if update_db and persist and message_id and is_saved_chat_id(chat_id):

            event_type = event_data.get("type")

            if event_type == "status":
                await asyncio.to_thread(
                    Chats.add_message_status_to_chat_by_id_and_message_id,
                    request_info["chat_id"],
                    request_info["message_id"],
                    event_data.get("data", {}),
                )

            elif event_type == "message":
                await asyncio.to_thread(
                    Chats.upsert_message_to_chat_by_id_and_message_id,
                    request_info["chat_id"],
                    request_info["message_id"],
                    {},
                    append={
                        "content": event_data.get("data", {}).get("content", "")
                    },
                )

            elif event_type == "replace":
                content = event_data.get("data", {}).get("content", "")

                await asyncio.to_thread(
                    Chats.upsert_message_to_chat_by_id_and_message_id,
                    request_info["chat_id"],
                    request_info["message_id"],
                    {
                        "content": content,
                    },
                )

            elif event_type == "embeds":
                embeds = event_data.get("data", {}).get("embeds", [])
                await asyncio.to_thread(
                    Chats.upsert_message_to_chat_by_id_and_message_id,
                    request_info["chat_id"],
                    request_info["message_id"],
                    {},
                    append={"embeds": embeds},
                )

            elif event_type == "files":
                files = event_data.get("data", {}).get("files", [])
                await asyncio.to_thread(
                    Chats.upsert_message_to_chat_by_id_and_message_id,
                    request_info["chat_id"],
                    request_info["message_id"],
                    {},
                    append={"files": files},
                )

            elif event_type in ("source", "citation"):
                data = event_data.get("data", {})
                if data.get("type") is None:
                    await asyncio.to_thread(
                        Chats.upsert_message_to_chat_by_id_and_message_id,
                        request_info["chat_id"],
                        request_info["message_id"],
                        {},
                        append={"sources": [data]},
                    )

    if (
        "user_id" in request_info
        and "chat_id" in request_info
        and "message_id" in request_info
    ):
        return __event_emitter__
    else:
        return None


def get_event_call(request_info):
    async def __event_caller__(event_data):
        session_id = request_info["session_id"]
        # session_id is client-supplied: only the requesting user's own live
        # session may receive event calls (OpenWebUI 386ac9581).
        session = SESSION_POOL.get(session_id)
        if session is None or session.get("id") != request_info.get("user_id"):
            log.warning(
                f"Event caller session not owned by requester or disconnected: {session_id}"
            )
            return {"error": "Client session disconnected."}

        try:
            return await sio.call(
                "events",
                {
                    "chat_id": request_info.get("chat_id", None),
                    "message_id": request_info.get("message_id", None),
                    "data": event_data,
                },
                to=session_id,
                timeout=WEBSOCKET_EVENT_CALLER_TIMEOUT,
            )
        except TimeoutError:
            log.warning(f"Event caller timed out: {session_id}")
            return {"error": "Event call timed out."}

    if (
        "session_id" in request_info
        and "chat_id" in request_info
        and "message_id" in request_info
    ):
        return __event_caller__
    else:
        return None


get_event_caller = get_event_call
