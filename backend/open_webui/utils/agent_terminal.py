import asyncio
import base64
import hashlib
import hmac
import json
import logging
import time
from typing import Any, Optional
from urllib.parse import quote

import aiohttp

from open_webui.env import (
    AGENT_DEFAULT_TERMINAL_ID,
    AGENT_EXECUTOR_MAX_ACTIVE_PER_USER,
    AGENT_TERMINAL_IDLE_TIMEOUT_MINUTES,
    AGENT_MAX_CONCURRENT_JOBS_PER_USER,
    AGENT_TERMINAL_IMAGE,
    AGENT_TERMINAL_POLICY_AUTOCONFIGURE,
    AGENT_TERMINAL_POLICY_ID,
    AGENT_USER_CPU_CORES,
    AGENT_USER_MEMORY_BYTES,
    AGENT_WORKSPACE_QUOTA_BYTES,
)
from open_webui.utils.agent_workspace import AGENT_WORKSPACE_ROOT, workspace_key

log = logging.getLogger(__name__)


class _WorkspaceExecutorIdle(Exception):
    """A passive observer has no running executor."""


_POLICY_CACHE_TTL = 300.0
_policy_cache: dict[tuple[str, str], float] = {}
_policy_locks: dict[tuple[str, str], asyncio.Lock] = {}
# Terminals route discovery and policy reconciliation run on the same
# long-lived WebUI event loop as Harness requests.  Reusing one connector
# avoids a TCP/TLS handshake whenever a user's Agent container is resolved.
# The key is the loop id because aiohttp sessions are bound to their loop and
# tests (and multi-process reloads) may create more than one loop in a process.
_TERMINAL_HTTP_MAX_CONNECTIONS = 64
_TERMINAL_HTTP_MAX_KEEPALIVE = 32
# Expire idle connections before Uvicorn's five-second keep-alive timeout.
_TERMINAL_HTTP_KEEPALIVE_SECONDS = 4.0
_terminal_http_sessions: dict[int, aiohttp.ClientSession] = {}
_terminal_http_session_locks: dict[int, asyncio.Lock] = {}
# A route credential is scoped to one user/policy/context and is invalidated
# explicitly when the Terminal rotates the container.  Five minutes avoids a
# discovery round-trip on every prompt while retaining a bounded fallback for
# deployments that rotate credentials without emitting an event.
_ROUTE_CACHE_TTL = 300.0
_RuntimeRouteKey = tuple[str, str, str, str] | tuple[str, str, str, str, bool]
_route_cache: dict[_RuntimeRouteKey, tuple[float, str | None, str | None]] = {}
_route_locks: dict[_RuntimeRouteKey, asyncio.Lock] = {}
_AGENT_ENV_REMOVALS = {
    "AGENT_HARNESS_GATEWAY_URL",
    "DSH_HOME",
    "DSH_PERMISSION_MODE",
    "DSH_TELEMETRY_DISABLED",
    "OPEN_TERMINAL_ALLOWED_DOMAINS",
    "OPEN_TERMINAL_SYSTEM_PROMPT",
}


def _new_terminal_http_session() -> aiohttp.ClientSession:
    return aiohttp.ClientSession(
        connector=aiohttp.TCPConnector(
            limit=_TERMINAL_HTTP_MAX_CONNECTIONS,
            limit_per_host=_TERMINAL_HTTP_MAX_KEEPALIVE,
            ttl_dns_cache=300,
            keepalive_timeout=_TERMINAL_HTTP_KEEPALIVE_SECONDS,
            enable_cleanup_closed=True,
        ),
        timeout=aiohttp.ClientTimeout(total=None),
        cookie_jar=aiohttp.DummyCookieJar(),
        trust_env=True,
    )


async def _get_terminal_http_session() -> aiohttp.ClientSession:
    """Return the current loop's shared Terminals HTTP client."""
    loop_id = id(asyncio.get_running_loop())
    session = _terminal_http_sessions.get(loop_id)
    if session is not None and not getattr(session, "closed", False):
        return session

    lock = _terminal_http_session_locks.setdefault(loop_id, asyncio.Lock())
    async with lock:
        session = _terminal_http_sessions.get(loop_id)
        if session is None or getattr(session, "closed", False):
            session = _new_terminal_http_session()
            _terminal_http_sessions[loop_id] = session
        return session


async def close_agent_terminal_http_sessions() -> None:
    """Close pooled Terminals connections during application shutdown/tests."""
    sessions = list(_terminal_http_sessions.values())
    _terminal_http_sessions.clear()
    _terminal_http_session_locks.clear()
    for session in sessions:
        if not getattr(session, "closed", False):
            await session.close()


class AgentTerminalPolicyError(RuntimeError):
    pass


def get_agent_terminal_connection(request: Any, user: Any) -> dict:
    """Return the single authorized executor orchestrator for a WangH user."""

    # Keep policy discovery with the Terminal owner. Lazy imports preserve the
    # small route-token helper's isolated import surface used by runtime tests.
    from fastapi import HTTPException, status

    from open_webui.models.groups import Groups
    from open_webui.utils.access_control import has_connection_access

    connections = request.app.state.config.TERMINAL_SERVER_CONNECTIONS or []
    group_ids = {group.id for group in Groups.get_groups_by_member_id(user.id)}
    accessible = [
        connection
        for connection in connections
        if isinstance(connection, dict)
        and connection.get("enabled", True)
        and isinstance(connection.get("config"), dict)
        and connection["config"].get("agent_policy_enabled")
        and has_connection_access(user, connection, group_ids)
    ]
    selected = next(
        (
            connection
            for connection in accessible
            if AGENT_DEFAULT_TERMINAL_ID
            and connection.get("id") == AGENT_DEFAULT_TERMINAL_ID
        ),
        None,
    ) or next(iter(accessible), None)
    if not selected or not selected.get("id"):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Wanglab Harness workspace is unavailable",
        )
    return selected


def mint_executor_route_token(
    route_key: str,
    *,
    run_id: str,
    session_id: str,
    cwd: str,
    expires_at: int,
    persistent_terminal: bool = False,
    sandbox_mode: str = "workspace-write",
    file_aliases: dict[str, str] | None = None,
) -> str:
    """Mint a short-lived executor capability signed by its private route key."""

    if not route_key:
        raise ValueError("Executor route key is required")
    payload = json.dumps(
        {
            "v": 1,
            "run": str(run_id),
            "session": str(session_id),
            "cwd": str(cwd),
            "exp": int(expires_at),
            "persistent_terminal": bool(persistent_terminal),
            "sandbox_mode": sandbox_mode,
            **({"file_aliases": file_aliases} if file_aliases else {}),
        },
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    encoded = base64.urlsafe_b64encode(payload).rstrip(b"=")
    signature = hmac.new(route_key.encode("utf-8"), encoded, hashlib.sha256).digest()
    return (
        f"{encoded.decode('ascii')}."
        f"{base64.urlsafe_b64encode(signature).rstrip(b'=').decode('ascii')}"
    )


def _number(value: Any) -> float | None:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed >= 0 else None


def _size_bytes(value: Any) -> int | None:
    if value is None:
        return None
    text = str(value).strip()
    suffixes = {"ki": 1024, "mi": 1024**2, "gi": 1024**3, "ti": 1024**4}
    suffix = text[-2:].lower()
    multiplier = suffixes.get(suffix, 1)
    number = text[:-2] if suffix in suffixes else text
    parsed = _number(number)
    return int(parsed * multiplier) if parsed is not None else None


def expected_agent_policy() -> dict[str, Any]:
    env = {
        "HOME": "/home/user",
        "AGENT_WORKSPACE": AGENT_WORKSPACE_ROOT,
        "OPEN_TERMINAL_FILE_BROWSER_ROOT": AGENT_WORKSPACE_ROOT,
        "AGENT_MAX_CONCURRENT_JOBS_PER_USER": str(
            AGENT_MAX_CONCURRENT_JOBS_PER_USER
        ),
        # UI terminal tabs are bounded by the same per-user value as the
        # dsh_web tab limit.
        "OPEN_TERMINAL_MAX_SESSIONS": str(AGENT_MAX_CONCURRENT_JOBS_PER_USER),
        # Model terminals and background processes are admitted by OpenWebUI
        # (runs per user) and DSH (jobs per Agent session). The executor only
        # backstops their product; see env.AGENT_EXECUTOR_MAX_ACTIVE_PER_USER.
        "AGENT_EXECUTOR_MAX_TERMINALS": str(AGENT_EXECUTOR_MAX_ACTIVE_PER_USER),
        "AGENT_EXECUTOR_MAX_PROCESSES": str(AGENT_EXECUTOR_MAX_ACTIVE_PER_USER),
        "OPEN_TERMINAL_MAX_PROCESSES": str(AGENT_EXECUTOR_MAX_ACTIVE_PER_USER),
    }
    return {
        "image": AGENT_TERMINAL_IMAGE,
        "cpu_limit": str(AGENT_USER_CPU_CORES),
        "memory_limit": str(AGENT_USER_MEMORY_BYTES),
        "storage": str(AGENT_WORKSPACE_QUOTA_BYTES),
        "storage_mode": "workspace",
        "idle_timeout_minutes": AGENT_TERMINAL_IDLE_TIMEOUT_MINUTES,
        "env": env,
    }


async def resolve_agent_runtime_route(
    connection: dict,
    *,
    user_id: str,
    policy_id: str,
    context_id: str = "default",
    force_refresh: bool = False,
    provision: bool = True,
    require_running: bool = False,
    gpu: bool = False,
) -> Optional[tuple[str, str]]:
    """Return a direct per-user Agent URL and key when the backend supports it.

    The discovery request is deliberately made with the configured Terminals
    admin key.  The response contains a short-lived container credential and
    is consumed only by the server-side Harness client; it is never sent to a
    browser.  ``None`` means the deployment cannot safely advertise a direct
    Docker-network route and callers should use the compatibility proxy.
    """
    base_url = str(connection.get("url") or "").rstrip("/")
    auth_type = str(connection.get("auth_type") or "bearer").strip().lower()
    admin_key = str(connection.get("key") or "")
    if not base_url or auth_type != "bearer" or not admin_key:
        return None

    cache_key = (base_url, workspace_key(user_id), str(policy_id), str(context_id))
    if gpu:
        cache_key = (*cache_key, True)
    now = time.monotonic()
    cached = _route_cache.get(cache_key)
    if not force_refresh and cached is not None:
        if cached[1] is not None and (cached[0] > now or not provision):
            return cached[1], cached[2]
        if not provision and cached[0] > now:
            if require_running:
                raise _WorkspaceExecutorIdle()
            return None

    lock = _route_locks.setdefault(cache_key, asyncio.Lock())
    async with lock:
        now = time.monotonic()
        cached = _route_cache.get(cache_key)
        if not force_refresh and cached is not None:
            if cached[1] is not None and (cached[0] > now or not provision):
                return cached[1], cached[2]
            if not provision and cached[0] > now:
                if require_running:
                    raise _WorkspaceExecutorIdle()
                return None

        endpoint = f"{base_url}/api/v1/agent-runtime/route"
        timeout = aiohttp.ClientTimeout(total=12, connect=3)
        try:
            session = await _get_terminal_http_session()
            async with session.post(
                endpoint,
                headers={
                    "Authorization": f"Bearer {admin_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "user_id": workspace_key(user_id),
                    "policy_id": policy_id,
                    "context_id": context_id,
                    **({"gpu": True} if gpu else {}),
                    **({"provision": False} if not provision else {}),
                },
                timeout=timeout,
            ) as response:
                if response.status == 404 and not provision:
                    try:
                        payload = await response.json(content_type=None)
                    except ValueError:
                        return None
                    if not isinstance(payload, dict) or payload.get("detail") != "Executor is idle":
                        return None
                    # File watchers share the idle result; active requests still
                    # provision immediately and replace it with a live route.
                    _route_cache[cache_key] = (
                        time.monotonic() + AGENT_ACTIVITY_TOUCH_INTERVAL_SECONDS, None, None,
                    )
                    if require_running:
                        raise _WorkspaceExecutorIdle()
                    return None
                if response.status != 200:
                    if require_running and response.status not in {405, 501}:
                        response.raise_for_status()
                    log.debug(
                        "Direct Agent route discovery returned HTTP %s for %s",
                        response.status,
                        policy_id,
                    )
                    return None
                payload = await response.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError) as error:
            if require_running:
                raise
            log.debug("Direct Agent route discovery failed: %s", error)
            return None
        except ValueError as error:
            if require_running:
                raise aiohttp.ClientPayloadError("Invalid Agent route discovery response") from error
            return None

        if not isinstance(payload, dict) or payload.get("direct") is not True:
            return None
        route_url = str(payload.get("url") or "").rstrip("/")
        route_key = str(payload.get("api_key") or "")
        if not route_url.startswith(("http://", "https://")) or not route_key:
            return None
        _route_cache[cache_key] = (
            time.monotonic() + _ROUTE_CACHE_TTL,
            route_url,
            route_key,
        )
        return route_url, route_key


async def existing_agent_runtime_route(connection: dict, *, user_id: str, policy_id: str,
                                       context_id: str = "default", require_running: bool = False,
                                       force_refresh: bool = False) -> Optional[tuple[str, str]]:
    """Discover only an already tracked executor, without resetting its idle clock."""
    return await resolve_agent_runtime_route(connection, user_id=user_id, policy_id=policy_id,
        context_id=context_id, provision=False, require_running=require_running, force_refresh=force_refresh)


async def gpu_terminal_route(
    connection: dict, *, user_id: str, context_id: str, existing_only: bool
) -> Optional[tuple[str, str]]:
    """Discover the selected GPU terminal through its configured workspace policy."""
    if not existing_only:
        await ensure_agent_terminal_policy(connection)
    config = connection.get("config") if isinstance(connection.get("config"), dict) else {}
    policy_id = str(config.get("agent_policy_id") or AGENT_TERMINAL_POLICY_ID or "default")
    return await resolve_agent_runtime_route(
        connection, user_id=user_id, policy_id=policy_id,
        context_id=context_id, force_refresh=True, provision=not existing_only,
        require_running=True, gpu=True,
    )


def invalidate_agent_runtime_route(
    connection: dict,
    *,
    user_id: str,
    policy_id: str,
    context_id: str = "default",
) -> None:
    """Drop one cached route after a container restart or credential rotation."""
    base_url = str(connection.get("url") or "").rstrip("/")
    if not base_url:
        return
    key = (base_url, workspace_key(user_id), str(policy_id), str(context_id))
    _route_cache.pop(key, None)
    _route_cache.pop((*key, True), None)


# Activity is reported to Terminals at most this often per user. Terminals adds
# a matching grace period before reaping, so the throttle can never make an
# executor die before the DSH session that shares its idle clock.
AGENT_ACTIVITY_TOUCH_INTERVAL_SECONDS = 30.0
_activity_touched_at: dict[_RuntimeRouteKey, float] = {}
_activity_pending: dict[_RuntimeRouteKey, asyncio.Future[bool]] = {}


async def touch_agent_runtime_activity(
    connection: dict,
    *,
    user_id: str,
    policy_id: str,
    context_id: str = "default",
    force: bool = False,
    gpu: bool = False,
) -> bool:
    """Advance the shared idle clock of one user's executor.

    Every OpenWebUI entry into a conversation's execution world (a run being
    dispatched or heartbeating, a DSH session request, a workspace or terminal
    request) reports here; the DSH worker sees the same requests, so both
    sides measure idleness from the same activity. The call never provisions:
    it returns False when Terminals no longer tracks the executor, and the
    caller's next ``ensure_agent_runtime`` re-provisions through one path.
    """
    base_url = str(connection.get("url") or "").rstrip("/")
    admin_key = str(connection.get("key") or "")
    if not base_url or not admin_key:
        return False
    key = (base_url, workspace_key(user_id), str(policy_id), str(context_id))
    if gpu:
        key = (*key, True)
    pending = _activity_pending.get(key)
    if pending is not None:
        return await asyncio.shield(pending)
    touched = _activity_touched_at.get(key)
    if not force and touched is not None and time.monotonic() - touched < AGENT_ACTIVITY_TOUCH_INTERVAL_SECONDS:
        return True
    pending = asyncio.get_running_loop().create_future()
    _activity_pending[key] = pending
    cached_route = _route_cache.get(key)
    tracked = False
    try:
        session = await _get_terminal_http_session()
        async with session.post(
            f"{base_url}/api/v1/agent-runtime/activity",
            headers={"Authorization": f"Bearer {admin_key}", "Content-Type": "application/json"},
            json={
                "user_id": key[1], "policy_id": key[2], "context_id": key[3],
                **({"gpu": True} if gpu else {}),
            },
            timeout=aiohttp.ClientTimeout(total=5, connect=2),
        ) as response:
            if response.status == 404:
                tracked = True  # Older orchestrators record activity during route discovery.
            else:
                payload = await response.json(content_type=None) if response.status == 200 else {}
                tracked = isinstance(payload, dict) and payload.get("tracked") is True
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as error:
        log.debug("Agent runtime activity report failed: %s", error)
    finally:
        if tracked:
            _activity_touched_at[key] = time.monotonic()
        else:
            _activity_touched_at.pop(key, None)
            if _route_cache.get(key) is cached_route:
                _route_cache.pop(key, None)
        _activity_pending.pop(key, None)
        pending.set_result(tracked)
    return tracked


async def ensure_agent_runtime(
    connection: dict,
    *,
    user_id: str,
    context_id: str = "default",
    force_refresh: bool = False,
) -> Optional[tuple[str, str]]:
    """The one path that provisions or resumes a user's execution world.

    It reconciles the OpenWebUI-owned policy (limits, idle lifetime, workspace
    root), resolves the per-user route (provisioning the executor when it was
    reaped) and advances the shared idle clock. Callers must not combine
    ``ensure_agent_terminal_policy`` and ``resolve_agent_runtime_route``
    themselves.
    """
    await ensure_agent_terminal_policy(connection)
    config = connection.get("config") if isinstance(connection.get("config"), dict) else {}
    policy_id = str(config.get("agent_policy_id") or AGENT_TERMINAL_POLICY_ID or "default")
    route = await resolve_agent_runtime_route(
        connection,
        user_id=user_id,
        policy_id=policy_id,
        context_id=context_id,
        force_refresh=force_refresh,
    )
    if route is None:
        return None
    if not await touch_agent_runtime_activity(
        connection, user_id=user_id, policy_id=policy_id, context_id=context_id
    ):
        # Reaped between the cached route and now: provision a fresh executor.
        route = await resolve_agent_runtime_route(
            connection,
            user_id=user_id,
            policy_id=policy_id,
            context_id=context_id,
        )
    return route


def policy_matches(data: Any, expected: dict[str, Any] | None = None) -> bool:
    if not isinstance(data, dict):
        return False
    expected = expected or expected_agent_policy()
    actual_env = data.get("env") if isinstance(data.get("env"), dict) else {}
    expected_env = (
        expected.get("env") if isinstance(expected.get("env"), dict) else {}
    )
    return bool(
        ("image" not in expected or data.get("image") == expected.get("image"))
        and _number(data.get("cpu_limit")) == _number(expected.get("cpu_limit"))
        and _size_bytes(data.get("memory_limit"))
        == _size_bytes(expected.get("memory_limit"))
        and _size_bytes(data.get("storage")) == _size_bytes(expected.get("storage"))
        and data.get("storage_mode") == expected.get("storage_mode")
        and (
            "idle_timeout_minutes" not in expected
            or _number(data.get("idle_timeout_minutes"))
            == _number(expected.get("idle_timeout_minutes"))
        )
        and all(actual_env.get(key) == value for key, value in expected_env.items())
        and not any(key in actual_env for key in _AGENT_ENV_REMOVALS)
    )


async def ensure_agent_terminal_policy(connection: dict) -> None:
    config = connection.get("config") or {}
    if not isinstance(config, dict) or not config.get("agent_policy_enabled"):
        return
    if not AGENT_TERMINAL_POLICY_AUTOCONFIGURE:
        return

    base_url = str(connection.get("url") or "").rstrip("/")
    policy_id = str(config.get("agent_policy_id") or AGENT_TERMINAL_POLICY_ID).strip()
    if not base_url or not policy_id:
        raise AgentTerminalPolicyError("Agent Terminal policy ID is not configured")
    if connection.get("auth_type", "bearer") != "bearer" or not connection.get("key"):
        log.debug(
            "Skipping Agent Terminal policy auto-configuration for non-admin connection %s",
            connection.get("id") or base_url,
        )
        return

    cache_key = (base_url, policy_id)
    if _policy_cache.get(cache_key, 0) > time.monotonic():
        return

    lock = _policy_locks.setdefault(cache_key, asyncio.Lock())
    async with lock:
        if _policy_cache.get(cache_key, 0) > time.monotonic():
            return

        url = f"{base_url}/api/v1/policies/{quote(policy_id, safe='')}"
        headers = {
            "Authorization": f"Bearer {connection['key']}",
            "Content-Type": "application/json",
        }
        timeout = aiohttp.ClientTimeout(total=15, connect=5)
        expected = expected_agent_policy()
        current: dict[str, Any] = {}

        session = await _get_terminal_http_session()
        async with session.get(url, headers=headers, timeout=timeout) as response:
            if response.status == 200:
                payload = await response.json(content_type=None)
                current = payload.get("data") if isinstance(payload, dict) else {}
                current = current if isinstance(current, dict) else {}
            elif response.status != 404:
                detail = (await response.text())[:500]
                raise AgentTerminalPolicyError(
                    f"Unable to read Agent Terminal policy ({response.status}): {detail}"
                )

        if not policy_matches(current, expected):
            current_env = (
                current.get("env") if isinstance(current.get("env"), dict) else {}
            )
            current_env = {
                key: value
                for key, value in current_env.items()
                if key not in _AGENT_ENV_REMOVALS
            }
            body = {
                **current,
                **expected,
                "env": {**current_env, **expected["env"]},
            }
            async with session.put(url, headers=headers, json=body, timeout=timeout) as response:
                detail = await response.text()
                if response.status != 200:
                    raise AgentTerminalPolicyError(
                        f"Unable to configure Agent Terminal policy ({response.status}): "
                        f"{detail[:500]}"
                    )
                try:
                    configured = await response.json(content_type=None)
                except (aiohttp.ContentTypeError, ValueError):
                    configured = {}
                configured_data = (
                    configured.get("data") if isinstance(configured, dict) else {}
                )
                if not policy_matches(configured_data, expected):
                    raise AgentTerminalPolicyError(
                        "Agent Terminal policy was clamped below the configured resource limits"
                    )

        _policy_cache[cache_key] = time.monotonic() + _POLICY_CACHE_TTL


def _maintenance_connections(request) -> list[tuple[str, str, str]]:
    connections = request.app.state.config.TERMINAL_SERVER_CONNECTIONS or []
    candidates = []
    seen = set()
    for connection in connections:
        config = connection.get("config") or {}
        base_url = str(connection.get("url") or "").rstrip("/")
        key = connection.get("key")
        if (
            not connection.get("enabled", True)
            or not isinstance(config, dict)
            or not config.get("agent_policy_enabled")
            or connection.get("auth_type", "bearer") != "bearer"
            or not base_url
            or not key
        ):
            continue
        policy_id = str(
            config.get("agent_policy_id") or AGENT_TERMINAL_POLICY_ID
        ).strip()
        candidate_key = (base_url, policy_id)
        if not policy_id or candidate_key in seen:
            continue
        seen.add(candidate_key)
        candidates.append((base_url, str(key), policy_id))
    return candidates


async def purge_agent_terminal_user(request, user_id: str, *, workspace_root: str | None = None) -> bool:
    """Purge a deleted account or one private conversation directory."""
    candidates = _maintenance_connections(request)

    if not candidates:
        return False

    timeout = aiohttp.ClientTimeout(total=30, connect=5)
    session = await _get_terminal_http_session()
    async def purge(base_url, key, policy_id):
        async with session.post(
            f"{base_url}/api/v1/agent-workspaces/purge",
            headers={"Authorization": f"Bearer {key}"},
            json={
                "user_id": workspace_key(user_id),
                "policy_id": policy_id,
                **({"workspace_root": workspace_root} if workspace_root else {}),
            },
            timeout=timeout,
        ) as response:
            if response.status != 200:
                detail = (await response.text())[:500]
                raise AgentTerminalPolicyError(
                    f"Unable to purge Agent workspace ({response.status}): {detail}"
                )
    await asyncio.gather(*(purge(*candidate) for candidate in candidates))
    return True


async def maintain_agent_terminal_orphans(connection, user_id: str, operation: str, **payload) -> dict:
    """List or recycle unused folder/conversation directories through the storage manager."""
    base_url, key, policy_id = connection
    session = await _get_terminal_http_session()
    async with session.post(
        f"{base_url}/api/v1/agent-workspaces/orphans",
        headers={"Authorization": f"Bearer {key}"},
        json={"user_id": workspace_key(user_id), "policy_id": policy_id, "operation": operation, **payload},
        timeout=aiohttp.ClientTimeout(total=120, connect=5),
    ) as response:
        if response.status != 200:
            raise AgentTerminalPolicyError(f"Workspace orphan maintenance failed ({response.status})")
        result = await response.json()
        if not isinstance(result, dict):
            raise AgentTerminalPolicyError("Invalid workspace orphan maintenance response")
        return result


async def maintain_agent_terminal_trash(connection, user_id: str, operation: str, **payload) -> dict:
    base_url, key, policy_id = connection
    session = await _get_terminal_http_session()
    async with session.post(
        f"{base_url}/api/v1/agent-workspaces/trash",
        headers={"Authorization": f"Bearer {key}"},
        json={"user_id": workspace_key(user_id), "policy_id": policy_id, "operation": operation, **payload},
        timeout=aiohttp.ClientTimeout(total=120, connect=5),
    ) as response:
        if response.status != 200:
            raise AgentTerminalPolicyError(f"Workspace trash maintenance failed ({response.status})")
        result = await response.json()
        if not isinstance(result, dict):
            raise AgentTerminalPolicyError("Invalid workspace trash maintenance response")
        return result
