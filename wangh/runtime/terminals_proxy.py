"""Catch-all reverse proxy into terminal instances.

Routing normally follows ``X-User-Id``. Agent workspace policies instead use
``X-Workspace-Id`` so switching between session and bearer authentication does
not create a second container for the same Open WebUI user. The path structure
mirrors open-terminal exactly (``/execute``, ``/files/list``, …).

Named policy endpoints:
  /p/{policy_id}/*  — provisions using the named policy config
"""

import asyncio
from contextlib import suppress
import hashlib
import hmac
import json
import re
import time
from dataclasses import dataclass
from typing import Optional

import httpx
import websockets
from websockets.exceptions import InvalidHandshake
from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query, Request, Response, WebSocket
from fastapi.responses import JSONResponse, StreamingResponse
from loguru import logger

from terminals.backends.base import ProvisioningError
from terminals.config import settings
from terminals.utils.context import (
    CONTEXT_HEADER,
    DEFAULT_CONTEXT_ID,
    normalize_context_id,
)
from terminals.utils.policy_specs import PolicyNotFoundError, merge_policy_defaults, resolve_policy_spec
from terminals.utils.proxy_io import send_with_disconnect
from terminals.routers.auth import (
    verify_admin_api_key,
    verify_api_key,
    verify_spec_access,
    verify_user_id,
)

router = APIRouter()

# ---------------------------------------------------------------------------
# Proxy client
# ---------------------------------------------------------------------------

_proxy_clients: dict[tuple[str, int], httpx.AsyncClient] = {}

# Active WebSocket connection counter (for stats endpoint)
active_ws_connections: int = 0
_ACTIVITY_HEARTBEAT_SECONDS = 30


async def _get_proxy_client(host: str, port: int) -> httpx.AsyncClient:
    client = _proxy_clients.pop((host, port), None)
    if client is None:
        client = httpx.AsyncClient(
            timeout=httpx.Timeout(
                connect=settings.proxy_connect_timeout_seconds,
                read=settings.proxy_read_timeout_seconds,
                write=settings.proxy_write_timeout_seconds,
                pool=settings.proxy_pool_timeout_seconds,
            ),
            limits=httpx.Limits(
                max_connections=32,
                max_keepalive_connections=4,
                keepalive_expiry=30.0,
            ),
        )
    _proxy_clients[(host, port)] = client
    if len(_proxy_clients) > 1200:
        await _proxy_clients.pop(next(iter(_proxy_clients))).aclose()
    return client


async def close_proxy_client() -> None:
    clients = list(_proxy_clients.values())
    _proxy_clients.clear()
    for client in clients:
        await client.aclose()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _context_from_request(request: Request) -> str:
    try:
        return normalize_context_id(request.headers.get(CONTEXT_HEADER))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _context_from_websocket(ws: WebSocket, query_context_id: str) -> str:
    return normalize_context_id(ws.headers.get(CONTEXT_HEADER) or query_context_id)


def _runtime_context_id(context_id: str, spec: Optional[dict]) -> str:
    if (spec or {}).get("storage_mode") == "workspace":
        return DEFAULT_CONTEXT_ID
    return context_id


def _routing_user_id(request, authenticated_user_id: str, spec: Optional[dict]) -> str:
    if (spec or {}).get("storage_mode") != "workspace":
        return authenticated_user_id
    workspace_id = request.headers.get("x-workspace-id", "").strip()
    # The WebUI service credential is intentionally used for the internal
    # proxy hop. In that mode WebUI sends the already-canonical workspace key
    # as both headers because the service credential does not carry a user JWT.
    # Treating that key as a raw user id would hash it a second time and reject
    # every workspace request. JWT-authenticated callers still take the strict
    # raw-user-id -> workspace-key path below.
    if (
        settings.open_webui_url
        and workspace_id
        and hmac.compare_digest(workspace_id, authenticated_user_id)
    ):
        return workspace_id
    expected = (
        hashlib.sha256(authenticated_user_id.encode("utf-8")).hexdigest()
        if settings.open_webui_url
        else authenticated_user_id
    )
    if workspace_id and not hmac.compare_digest(workspace_id, expected):
        raise HTTPException(
            status_code=403,
            detail="X-Workspace-Id does not match authenticated identity",
        )
    return expected


async def _touch_activity(
    request,
    user_id: str,
    policy_id: str,
    context_id: str,
) -> None:
    try:
        await request.app.state.backend.touch_activity(
            user_id,
            policy_id=policy_id,
            context_id=context_id,
        )
    except Exception:
        logger.debug("touch_activity failed for user {}", user_id)


async def _activity_heartbeat(
    request,
    user_id: str,
    policy_id: str,
    context_id: str,
) -> None:
    while True:
        await asyncio.sleep(_ACTIVITY_HEARTBEAT_SECONDS)
        await _touch_activity(request, user_id, policy_id, context_id)


async def _stop_activity_heartbeat(task: asyncio.Task) -> None:
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


async def _run_until_one_closes(*coroutines) -> None:
    tasks = [asyncio.create_task(coroutine) for coroutine in coroutines]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


# ---------------------------------------------------------------------------
# Resolve instance
# ---------------------------------------------------------------------------


@dataclass
class InstanceInfo:
    """Resolved terminal instance."""
    instance_id: str
    host: str
    port: int
    api_key: str


async def _resolve_instance(
    request,
    user_id: str,
    policy_id: str = "default",
    context_id: str = DEFAULT_CONTEXT_ID,
    spec: Optional[dict] = None,
) -> InstanceInfo:
    """Return a running instance, auto-provisioning if needed."""
    backend = request.app.state.backend
    if spec is None:
        spec = merge_policy_defaults({})
    context_id = _runtime_context_id(context_id, spec)
    try:
        info = await backend.ensure_terminal(
            user_id, policy_id=policy_id, context_id=context_id, spec=spec
        )
    except ProvisioningError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if info is None:
        raise RuntimeError(f"Failed to provision terminal for user {user_id}")
    await _touch_activity(request, user_id, policy_id, context_id)
    return InstanceInfo(
        instance_id=info["instance_id"],
        host=info["host"],
        port=info["port"],
        api_key=info["api_key"],
    )


# ---------------------------------------------------------------------------
# Internal proxy helper
# ---------------------------------------------------------------------------


async def _proxy_request(
    request: Request, user_id: str, path: str,
    background_tasks: Optional[BackgroundTasks] = None,
    policy_id: str = "default",
    context_id: str = DEFAULT_CONTEXT_ID,
    spec: Optional[dict] = None,
) -> Response:
    """Forward an HTTP request to the user's terminal instance.

    Streams both the request body (upload) and response body (download)
    to avoid buffering large payloads in memory.
    """
    context_id = _runtime_context_id(context_id, spec)
    instance = await _resolve_instance(
        request, user_id, policy_id=policy_id, context_id=context_id, spec=spec,
    )

    target_url = f"http://{instance.host}:{instance.port}/{path}"
    if request.query_params:
        target_url += f"?{request.query_params}"

    headers = dict(request.headers)
    # Replace auth with the instance's own API key.
    headers["authorization"] = f"Bearer {instance.api_key}"
    # Remove hop-by-hop / routing headers.
    for h in ("host", "transfer-encoding", "connection", "x-user-id", CONTEXT_HEADER.lower()):
        headers.pop(h, None)

    raw_content_length = request.headers.get("content-length")
    try:
        content_length = int(raw_content_length) if raw_content_length else None
    except ValueError:
        content_length = None
    upload_stream = path.strip("/") == "files/upload"
    comparison = request.method == "POST" and path.strip("/") == "files/compare"
    stream_body = not comparison and (
        upload_stream
        or (
            settings.replay_body_limit is not None
            and content_length is not None
            and content_length > settings.replay_body_limit
        )
        or request.headers.get("transfer-encoding") is not None
    )
    body = None if stream_body else await request.body()
    can_retry_read = request.method in {"GET", "HEAD"} and not stream_body and not body
    if comparison and len(body) > 32 * 1024:
        raise HTTPException(status_code=413, detail="Comparison request is too large")

    client = await _get_proxy_client(instance.host, instance.port)
    heartbeat_task = asyncio.create_task(
        _activity_heartbeat(request, user_id, policy_id, context_id)
    )

    # Retry on connection errors — the container may still be starting.
    max_retries = 1 if stream_body else 5
    for attempt in range(max_retries):
        try:
            content = request.stream() if stream_body else body
            upstream_request = client.build_request(
                method=request.method,
                url=target_url,
                headers=headers,
                content=content,
            )
            upstream_resp = (
                await send_with_disconnect(client, upstream_request, request)
                if comparison else await client.send(upstream_request, stream=True)
            )
            break
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:
            request.app.state.backend.invalidate_status(user_id, policy_id, context_id)
            if attempt < max_retries - 1:
                logger.debug("Proxy attempt {} to {} failed ({}), retrying...", attempt + 1, target_url, e)
                await asyncio.sleep(1)
                try:
                    instance = await _resolve_instance(
                        request,
                        user_id,
                        policy_id=policy_id,
                        context_id=context_id,
                        spec=spec,
                    )
                except HTTPException:
                    await _stop_activity_heartbeat(heartbeat_task)
                    raise
                except Exception as resolve_err:
                    logger.error("Re-resolving terminal for user {} failed: {}", user_id, resolve_err)
                    await _stop_activity_heartbeat(heartbeat_task)
                    return Response(
                        content='{"error": "Terminal instance not reachable"}',
                        status_code=502,
                        media_type="application/json",
                    )
                target_url = f"http://{instance.host}:{instance.port}/{path}"
                if request.query_params:
                    target_url += f"?{request.query_params}"
                headers["authorization"] = f"Bearer {instance.api_key}"
                client = await _get_proxy_client(instance.host, instance.port)
            else:
                logger.error("Proxy request to {} failed after {} retries: {}", target_url, max_retries, e)
                await _stop_activity_heartbeat(heartbeat_task)
                return Response(
                    content='{"error": "Terminal instance not reachable"}',
                    status_code=502,
                    media_type="application/json",
                )
        except httpx.ReadTimeout as e:
            logger.warning(
                "Proxy request to {} timed out waiting for upstream response: {}",
                target_url,
                e,
            )
            await _stop_activity_heartbeat(heartbeat_task)
            return Response(
                content='{"error": "Upstream response timed out"}',
                status_code=504,
                media_type="application/json",
            )
        except (httpx.RemoteProtocolError, httpx.ReadError) as e:
            request.app.state.backend.invalidate_status(
                user_id, policy_id, context_id
            )
            if can_retry_read and attempt < max_retries - 1:
                logger.debug(
                    "Proxy attempt {} to {} hit a stale upstream connection ({}), retrying...",
                    attempt + 1,
                    target_url,
                    e,
                )
                try:
                    instance = await _resolve_instance(
                        request,
                        user_id,
                        policy_id=policy_id,
                        context_id=context_id,
                        spec=spec,
                    )
                except HTTPException:
                    await _stop_activity_heartbeat(heartbeat_task)
                    raise
                except Exception as resolve_err:
                    logger.error("Re-resolving terminal for user {} failed: {}", user_id, resolve_err)
                    await _stop_activity_heartbeat(heartbeat_task)
                    return Response(
                        content='{"error": "Upstream connection failed"}',
                        status_code=502,
                        media_type="application/json",
                    )
                target_url = f"http://{instance.host}:{instance.port}/{path}"
                if request.query_params:
                    target_url += f"?{request.query_params}"
                headers["authorization"] = f"Bearer {instance.api_key}"
                client = await _get_proxy_client(instance.host, instance.port)
            else:
                logger.error("Proxy request to {} lost its response on attempt {}: {}", target_url, attempt + 1, e)
                await _stop_activity_heartbeat(heartbeat_task)
                return Response(
                    content='{"error": "Upstream connection failed"}',
                    status_code=502,
                    media_type="application/json",
                )
        except (Exception, asyncio.CancelledError):
            await _stop_activity_heartbeat(heartbeat_task)
            raise

    # Strip hop-by-hop from response.
    response_headers = dict(upstream_resp.headers)
    for h in ("transfer-encoding", "connection"):
        response_headers.pop(h, None)

    async def response_body():
        try:
            async for chunk in upstream_resp.aiter_raw():
                yield chunk
        finally:
            await upstream_resp.aclose()
            await _stop_activity_heartbeat(heartbeat_task)

    return StreamingResponse(
        content=response_body(),
        status_code=upstream_resp.status_code,
        headers=response_headers,
    )


# ---------------------------------------------------------------------------
# OpenAPI spec passthrough (tool discovery — no X-User-Id required)
# ---------------------------------------------------------------------------

_SPEC_CACHE_TTL = 300  # seconds
_spec_cache: dict[str, tuple[float, dict]] = {}  # key → (timestamp, spec)

_SYSTEM_USER_ID = "system"

# Max retries when waiting for a freshly provisioned container to become ready.
_SPEC_FETCH_RETRIES = 10
_SPEC_FETCH_DELAY = 1  # seconds between retries


async def _fetch_spec_with_retry(instance: InstanceInfo) -> dict:
    """Fetch the OpenAPI spec from an instance, retrying on connection errors.

    Newly provisioned containers may need a few seconds to start serving.
    This retries with a short delay to avoid returning 502 on first access.
    """
    client = await _get_proxy_client(instance.host, instance.port)
    url = f"http://{instance.host}:{instance.port}/openapi.json"
    headers = {"Authorization": f"Bearer {instance.api_key}"}

    last_err = None
    for attempt in range(_SPEC_FETCH_RETRIES):
        try:
            resp = await client.get(url, headers=headers)
            resp.raise_for_status()
            return resp.json()
        except Exception as e:
            last_err = e
            if attempt < _SPEC_FETCH_RETRIES - 1:
                logger.debug("Spec fetch attempt {} failed ({}), retrying...", attempt + 1, e)
                await asyncio.sleep(_SPEC_FETCH_DELAY)
    raise last_err


def _strip_auth_from_spec(spec: dict) -> dict:
    """Remove security schemes — auth is handled transparently by the proxy.

    Returns a shallow copy to avoid mutating the cached dict.
    """
    spec = {**spec}
    spec.pop("security", None)
    components = spec.get("components")
    if components:
        spec["components"] = {**components}
        spec["components"].pop("securitySchemes", None)
    paths = spec.get("paths")
    if paths:
        new_paths = {}
        for path_key, path_methods in paths.items():
            new_methods = {}
            for method, op in path_methods.items():
                if isinstance(op, dict) and "security" in op:
                    op = {k: v for k, v in op.items() if k != "security"}
                new_methods[method] = op
            new_paths[path_key] = new_methods
        spec["paths"] = new_paths
    return spec


async def _get_cached_spec(
    request: Request,
    policy_id: str = "default",
    spec: Optional[dict] = None,
) -> dict:
    """Return cached OpenAPI spec, fetching from a system instance if stale."""
    now = time.monotonic()
    cached = _spec_cache.get(policy_id)
    if cached and (now - cached[0]) < _SPEC_CACHE_TTL:
        return cached[1]

    instance = await _resolve_instance(
        request, _SYSTEM_USER_ID, policy_id=policy_id, spec=spec,
    )
    try:
        raw = await _fetch_spec_with_retry(instance)
    except Exception:
        request.app.state.backend.invalidate_status(_SYSTEM_USER_ID, policy_id)
        raise
    stripped = _strip_auth_from_spec(raw)
    _spec_cache[policy_id] = (now, stripped)
    return stripped


@router.get(
    "/openapi.json",
    dependencies=[Depends(verify_spec_access)],
)
async def get_openapi_spec(request: Request):
    """Return the open-terminal OpenAPI spec.

    The spec is fetched from a running instance and cached for 5 minutes.
    This endpoint does **not** require ``X-User-Id`` — it is used by
    Open WebUI for tool discovery before any user context exists.
    """
    try:
        spec = await _get_cached_spec(request)
    except Exception as e:
        logger.error("Failed to fetch OpenAPI spec from instance: {}", e)
        return JSONResponse(
            content={"error": "Failed to fetch OpenAPI spec from terminal instance"},
            status_code=502,
        )
    return JSONResponse(content=spec)


# ---------------------------------------------------------------------------
# Named policy proxy — /p/{policy_id}/{path}
# ---------------------------------------------------------------------------

_POLICY_CACHE_TTL = 60  # seconds
_policy_cache: dict[str, tuple[float, tuple[str, dict | None]]] = {}


def invalidate_policy_caches(policy_id: str) -> None:
    """Discard cached policy data and tool specs after a policy change."""
    _policy_cache.pop(policy_id, None)
    _spec_cache.pop(policy_id, None)


async def _resolve_policy_spec(policy_id: str) -> tuple[str, dict | None]:
    """Look up a policy by ID (cached for 60s). Returns (policy_id, merged spec)."""
    if policy_id.startswith("@"):
        raise HTTPException(status_code=404, detail="Policy not found")
    now = time.monotonic()
    cached = _policy_cache.get(policy_id)
    if cached and (now - cached[0]) < _POLICY_CACHE_TTL:
        return cached[1]

    try:
        result = await resolve_policy_spec(policy_id)
    except PolicyNotFoundError:
        raise HTTPException(status_code=404, detail=f"Policy '{policy_id}' not found")
    _policy_cache[policy_id] = (now, result)
    return result


@router.get(
    "/p/{policy_id}/openapi.json",
    dependencies=[Depends(verify_spec_access)],
)
async def policy_openapi_spec(
    policy_id: str,
    request: Request,
):
    """Serve the OpenAPI spec via a named policy container (cached)."""
    _id, spec = await _resolve_policy_spec(policy_id)

    try:
        spec_data = await _get_cached_spec(request, policy_id=_id, spec=spec)
    except Exception as e:
        logger.error("Failed to fetch OpenAPI spec from policy instance: {}", e)
        return JSONResponse(
            content={"error": "Failed to fetch OpenAPI spec"},
            status_code=502,
        )

    return JSONResponse(content=spec_data)


@router.post(
    "/api/v1/agent-runtime/activity",
    dependencies=[Depends(verify_admin_api_key)],
)
async def record_agent_runtime_activity(request: Request, body: dict):
    """Advance one tracked executor's idle clock without provisioning it.

    OpenWebUI owns the idle lifetime and reports every entry into a user's
    execution world here, including DSH traffic that reaches the executor
    directly and never passes through this proxy. ``tracked: false`` tells the
    caller to re-provision through route discovery.
    """
    user_id = str(body.get("user_id") or "").strip()
    if not re.fullmatch(r"[0-9a-f]{64}", user_id):
        raise HTTPException(status_code=400, detail="user_id must be a workspace key")
    policy_id = str(body.get("policy_id") or "default").strip() or "default"
    try:
        context_id = normalize_context_id(body.get("context_id"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    backend = request.app.state.backend
    resolved_policy, spec = await _resolve_policy_spec(policy_id)
    if body.get("gpu") is True:
        if not getattr(backend, "gpu_terminal_policy", None) or not settings.api_key:
            raise HTTPException(status_code=503, detail="GPU terminals are unavailable")
        if (spec or {}).get("storage_mode") != "workspace":
            raise HTTPException(status_code=409, detail="GPU terminals require an isolated workspace")
        resolved_policy = backend.gpu_terminal_policy
    context_id = _runtime_context_id(context_id, spec)
    key = backend._key(user_id, resolved_policy, context_id)
    tracked = key in backend._instances
    if body.get("gpu") is True:
        tracked = tracked and (backend._specs.get(key) or {}).get("gpu_source_policy") == policy_id
    if tracked:
        await _touch_activity(request, user_id, resolved_policy, context_id)
    return {"tracked": tracked}


@router.post(
    "/api/v1/agent-runtime/route",
    dependencies=[Depends(verify_admin_api_key)],
)
async def resolve_agent_runtime_route(request: Request, body: dict):
    """Resolve a private Agent gateway for the WangH control plane.

    Normal terminal traffic remains behind this router.  The control plane can
    use this one authenticated discovery call to connect directly to the
    per-user gateway on a shared Docker network, avoiding a proxy hop for each
    DSH RPC and event frame.  The returned key is scoped to that container and
    is never exposed to the browser.
    """
    user_id = str(body.get("user_id") or "").strip()
    if not re.fullmatch(r"[0-9a-f]{64}", user_id):
        raise HTTPException(status_code=400, detail="user_id must be a workspace key")
    policy_id = str(body.get("policy_id") or "default").strip()
    if not policy_id:
        raise HTTPException(status_code=400, detail="policy_id is required")
    try:
        context_id = normalize_context_id(body.get("context_id"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    gpu = body.get("gpu") is True
    backend = request.app.state.backend
    gpu_policy = getattr(backend, "gpu_terminal_policy", None)
    if gpu and (not gpu_policy or not settings.api_key):
        raise HTTPException(status_code=503, detail="GPU terminals are unavailable")
    if policy_id.startswith("@"):
        raise HTTPException(status_code=404, detail="Policy not found")
    if body.get("provision") is False:
        resolved_policy = gpu_policy if gpu else policy_id
        context_id = DEFAULT_CONTEXT_ID
        key = backend._key(user_id, resolved_policy, context_id)
        existing = backend._instances.get(key)
        if existing is None or await backend.status(existing["instance_id"]) != "running":
            raise HTTPException(status_code=404, detail="Executor is idle")
        if (backend._specs.get(key) or {}).get("storage_mode") != "workspace":
            raise HTTPException(status_code=409, detail="The requested runtime is not an Agent workspace")
        if gpu and backend._specs[key].get("gpu_source_policy") != policy_id:
            raise HTTPException(status_code=404, detail="Executor is idle")
        info = InstanceInfo(instance_id=existing["instance_id"], host=existing["host"],
            port=existing["port"], api_key=existing["api_key"])
    else:
        resolved_policy, spec = await _resolve_policy_spec(policy_id)
        if not isinstance(spec, dict) or spec.get("storage_mode") != "workspace":
            raise HTTPException(
                status_code=409,
                detail="The requested policy is not an isolated Agent workspace",
            )
        if gpu:
            spec = {**spec, "gpu_source_policy": resolved_policy}
            resolved_policy = gpu_policy
        context_id = _runtime_context_id(context_id, spec)
        if gpu:
            key = backend._key(user_id, resolved_policy, context_id)
            running_spec = backend._specs.get(key)
            if running_spec and running_spec.get("gpu_source_policy") != spec["gpu_source_policy"]:
                raise HTTPException(status_code=503, detail="GPU terminal policy changed")
        info = await _resolve_instance(
            request,
            user_id,
            policy_id=resolved_policy,
            context_id=context_id,
            spec=spec,
        )
    # With no shared Docker network the advertised host is the Terminals
    # service's Docker host and is not necessarily reachable from WebUI.
    direct = bool(settings.docker_network.strip())
    return {
        "direct": direct,
        "url": f"http://{info.host}:{info.port}" if direct else None,
        "api_key": info.api_key if direct else None,
        "instance_id": info.instance_id,
        "policy_id": resolved_policy,
        "context_id": context_id,
    }


@router.api_route(
    "/p/{policy_id}/{path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
)
async def policy_proxy(
    policy_id: str,
    path: str,
    request: Request,
    background_tasks: BackgroundTasks,
    x_user_id: str = Depends(verify_user_id),
):
    """Proxy a request through a named policy endpoint."""
    _id, spec = await _resolve_policy_spec(policy_id)
    context_id = _context_from_request(request)
    routing_user_id = _routing_user_id(request, x_user_id, spec)
    return await _proxy_request(
        request, routing_user_id, path, background_tasks,
        policy_id=_id, context_id=context_id, spec=spec,
    )


@router.post(
    "/api/v1/agent-workspaces/purge",
    dependencies=[Depends(verify_admin_api_key)],
)
async def purge_agent_workspace(request: Request, body: dict):
    user_id = str(body.get("user_id") or "").strip()
    policy_id = str(body.get("policy_id") or "default").strip()
    if not user_id or not policy_id:
        raise HTTPException(status_code=400, detail="user_id and policy_id are required")
    if "workspace_root" in body:
        root = body["workspace_root"]
        if not isinstance(root, str) or not re.fullmatch(r"/home/user/workspace/\.wangh/chats/[0-9a-f]{64}", root):
            raise HTTPException(status_code=400, detail="Only private conversation directories may be purged")
        return await request.app.state.backend.purge_agent_conversation(user_id, root)
    purge = getattr(request.app.state.backend, "purge_agent_workspace", None)
    if purge is None:
        raise HTTPException(
            status_code=409,
            detail="The active Terminals backend cannot purge Agent workspaces",
        )
    return await purge(user_id, policy_id=policy_id)


@router.post(
    "/api/v1/agent-workspaces/trash",
    dependencies=[Depends(verify_admin_api_key)],
)
async def maintain_agent_trash(request: Request, body: dict):
    user_id = body.get("user_id")
    operation = body.get("operation")
    after = body.get("after", "")
    entries = body.get("entries")
    if not isinstance(user_id, str) or not re.fullmatch(r"[0-9a-f]{64}", user_id):
        raise HTTPException(status_code=400, detail="Invalid workspace owner")
    if not isinstance(operation, str) or operation not in {"list", "purge", "ack"} or not isinstance(after, str) or (
        after and not re.fullmatch(r"[0-9a-f]{32}", after)
    ):
        raise HTTPException(status_code=400, detail="Invalid trash maintenance operation")
    if operation != "list" and (
        not isinstance(entries, list) or len(entries) > 32
        or any(not isinstance(entry, dict) for entry in entries)
    ):
        raise HTTPException(status_code=400, detail="Invalid trash batch")
    try:
        return await request.app.state.backend.maintain_agent_trash(
            user_id, operation, after=after, entries=entries,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@router.post(
    "/api/v1/agent-workspaces/orphans",
    dependencies=[Depends(verify_admin_api_key)],
)
async def maintain_agent_orphans(request: Request, body: dict):
    user_id = body.get("user_id")
    operation = body.get("operation")
    paths = body.get("paths")
    if not isinstance(user_id, str) or not re.fullmatch(r"[0-9a-f]{64}", user_id):
        raise HTTPException(status_code=400, detail="Invalid workspace owner")
    if operation not in {"list", "recycle"} or (operation == "recycle" and not isinstance(paths, list)):
        raise HTTPException(status_code=400, detail="Invalid orphan maintenance operation")
    maintain = getattr(request.app.state.backend, "maintain_agent_orphans", None)
    if maintain is None:
        raise HTTPException(status_code=409, detail="The active Terminals backend cannot recycle workspaces")
    try:
        return await maintain(user_id, operation, **({"paths": paths} if operation == "recycle" else {}))
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


# ---------------------------------------------------------------------------
# Header-based catch-all proxy — default endpoint (backward compat)
# ---------------------------------------------------------------------------


@router.api_route(
    "/{path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
)
async def proxy(
    path: str,
    request: Request,
    background_tasks: BackgroundTasks,
    x_user_id: str = Depends(verify_user_id),
):
    """Reverse-proxy any request into the user's Open Terminal instance.

    Uses settings.* defaults — no policy lookup.
    """
    context_id = _context_from_request(request)
    return await _proxy_request(
        request, x_user_id, path, background_tasks, context_id=context_id
    )


# ---------------------------------------------------------------------------
# WebSocket proxy for interactive terminal sessions
# ---------------------------------------------------------------------------


async def _validate_ws_auth(
    ws: WebSocket, user_id: str
) -> Optional[str]:
    """Accept WebSocket and validate via first-message auth.

    After connecting, the client must send a JSON text frame::

        {"type": "auth", "token": "<api_key_or_jwt>"}

    Returns the effective user_id on success, or ``None`` after closing
    the socket with an appropriate error code.
    """
    await ws.accept()

    # First-message authentication
    try:
        raw = await asyncio.wait_for(ws.receive_text(), timeout=10.0)
        payload = json.loads(raw)
        if payload.get("type") != "auth":
            await ws.close(code=4001, reason="Expected auth message")
            return None
        token = payload.get("token", "")
    except (asyncio.TimeoutError, json.JSONDecodeError):
        await ws.close(code=4001, reason="Auth timeout or invalid payload")
        return None
    except Exception:
        await ws.close(code=4001, reason="Auth failed")
        return None

    try:
        # Keep first-frame WebSocket authentication identical to HTTP bearer
        # authentication. This accepts the control-plane service key even
        # when OpenWebUI JWT validation is configured, while still binding a
        # JWT-authenticated socket to the token's user below.
        verified_user_id = await verify_api_key(f"Bearer {token}")
    except HTTPException as exc:
        await ws.close(code=4001, reason=str(exc.detail))
        return None

    if not user_id:
        await ws.close(code=4002, reason="Missing user_id")
        return None

    if verified_user_id is not None and verified_user_id != user_id:
        await ws.close(code=4003, reason="user_id does not match authenticated identity")
        return None

    return user_id


async def _ws_proxy_handler(
    ws: WebSocket,
    session_id: str,
    user_id: str,
    policy_id: str = "default",
    context_id: str = DEFAULT_CONTEXT_ID,
    spec: Optional[dict] = None,
):
    """Core WebSocket proxy logic, shared by default and policy routes.

    The connection counter is maintained here with a try/finally around the
    whole proxy body — early returns on resolve/connect failures previously
    skipped the decrement, inflating the counter permanently.
    """
    global active_ws_connections
    active_ws_connections += 1
    try:
        await _ws_proxy(
            ws,
            session_id,
            user_id,
            policy_id=policy_id,
            context_id=context_id,
            spec=spec,
        )
    finally:
        active_ws_connections -= 1
        try:
            await ws.close()
        except Exception:
            pass


async def _ws_proxy(
    ws: WebSocket,
    session_id: str,
    user_id: str,
    policy_id: str = "default",
    context_id: str = DEFAULT_CONTEXT_ID,
    spec: Optional[dict] = None,
):
    context_id = _runtime_context_id(context_id, spec)
    try:
        instance = await _resolve_instance(
            ws, user_id, policy_id=policy_id, context_id=context_id, spec=spec
        )
    except Exception as e:
        logger.error("Failed to resolve instance for WS: {}", e)
        await ws.close(code=4003, reason="Failed to resolve terminal instance")
        return

    # Retry WebSocket connection — the container may still be starting.
    max_retries = 5
    upstream = None
    for attempt in range(max_retries):
        upstream_url = f"ws://{instance.host}:{instance.port}/api/terminals/{session_id}"
        try:
            upstream = await websockets.connect(
                upstream_url,
                additional_headers={"X-Session-Id": ws.headers["x-session-id"]}
                if "x-session-id" in ws.headers else {},
                compression="deflate" if settings.ws_compression else None,
            )
            break
        except (
            ConnectionRefusedError,
            OSError,
            InvalidHandshake,
        ) as e:
            ws.app.state.backend.invalidate_status(user_id, policy_id, context_id)
            if attempt < max_retries - 1:
                logger.debug("WS connect attempt {} to {} failed ({}), retrying...", attempt + 1, upstream_url, e)
                await asyncio.sleep(1)
                try:
                    instance = await _resolve_instance(
                        ws,
                        user_id,
                        policy_id=policy_id,
                        context_id=context_id,
                        spec=spec,
                    )
                except Exception as resolve_err:
                    logger.error("WS re-resolve for user {} failed: {}", user_id, resolve_err)
                    await ws.close(code=4003, reason="Terminal instance not reachable")
                    return
            else:
                logger.error("WS connect to {} failed after {} retries: {}", upstream_url, max_retries, e)
                await ws.close(code=4003, reason="Terminal instance not reachable")
                return

    try:
        async with upstream:
            heartbeat_task = asyncio.create_task(
                _activity_heartbeat(ws, user_id, policy_id, context_id)
            )
            try:
                await upstream.send(
                    json.dumps({
                        "type": "auth",
                        "token": instance.api_key,
                        "chat_id": ws.headers.get("x-session-id", ""),
                    })
                )

                async def _client_to_upstream():
                    try:
                        while True:
                            msg = await ws.receive()
                            if msg["type"] == "websocket.disconnect":
                                break
                            elif "bytes" in msg and msg["bytes"]:
                                await upstream.send(msg["bytes"])
                            elif "text" in msg and msg["text"]:
                                await upstream.send(msg["text"])
                    except Exception as e:
                        logger.debug("client→upstream closed: {}", e)

                async def _upstream_to_client():
                    try:
                        async for message in upstream:
                            if isinstance(message, bytes):
                                await ws.send_bytes(message)
                            else:
                                await ws.send_text(message)
                    except Exception as e:
                        logger.debug("upstream→client closed: {}", e)

                await _run_until_one_closes(
                    _client_to_upstream(),
                    _upstream_to_client(),
                )
            finally:
                await _stop_activity_heartbeat(heartbeat_task)
    except Exception as e:
        logger.error("WebSocket terminal proxy error: {}", e)


async def _ws_agent_proxy(
    ws: WebSocket,
    path: str,
    user_id: str,
    policy_id: str = "default",
    context_id: str = DEFAULT_CONTEXT_ID,
    spec: Optional[dict] = None,
):
    context_id = _runtime_context_id(context_id, spec)
    try:
        instance = await _resolve_instance(
            ws,
            user_id,
            policy_id=policy_id,
            context_id=context_id,
            spec=spec,
        )
    except Exception as exc:
        logger.error("Failed to resolve WanglabAI Harness instance for WS: {}", exc)
        await ws.close(code=4003, reason="Failed to resolve Harness instance")
        return

    upstream_url = f"ws://{instance.host}:{instance.port}/agent/{path.lstrip('/')}"
    if ws.url.query:
        upstream_url = f"{upstream_url}?{ws.url.query}"

    try:
        async with websockets.connect(
            upstream_url,
            additional_headers={
                "Authorization": f"Bearer {instance.api_key}",
            },
            compression="deflate" if settings.ws_compression else None,
            open_timeout=settings.proxy_connect_timeout_seconds,
        ) as upstream:
            heartbeat_task = asyncio.create_task(
                _activity_heartbeat(ws, user_id, policy_id, context_id)
            )

            async def _client_to_upstream():
                try:
                    while True:
                        message = await ws.receive()
                        if message["type"] == "websocket.disconnect":
                            break
                        if message.get("bytes") is not None:
                            await upstream.send(message["bytes"])
                        elif message.get("text") is not None:
                            await upstream.send(message["text"])
                except Exception as exc:
                    logger.debug("Harness client-to-upstream WS closed: {}", exc)

            async def _upstream_to_client():
                try:
                    async for message in upstream:
                        if isinstance(message, bytes):
                            await ws.send_bytes(message)
                        else:
                            await ws.send_text(message)
                except Exception as exc:
                    logger.debug("Harness upstream-to-client WS closed: {}", exc)

            try:
                await _run_until_one_closes(
                    _client_to_upstream(),
                    _upstream_to_client(),
                )
            finally:
                await _stop_activity_heartbeat(heartbeat_task)
    except Exception as exc:
        logger.error("WanglabAI Harness WebSocket proxy error: {}", exc)


async def _ws_header_user_id(ws: WebSocket) -> Optional[str]:
    authorization = ws.headers.get("authorization")
    user_id = ws.headers.get("x-user-id", "").strip()
    if not user_id:
        await ws.close(code=4002, reason="Missing X-User-Id header")
        return None
    try:
        verified_id = await verify_api_key(authorization)
    except HTTPException as exc:
        await ws.close(code=4001, reason=str(exc.detail))
        return None
    if verified_id is not None and verified_id != user_id:
        await ws.close(code=4003, reason="X-User-Id does not match identity")
        return None
    return user_id


@router.websocket("/p/{policy_id}/agent/{path:path}")
async def ws_policy_agent_proxy(
    ws: WebSocket,
    policy_id: str,
    path: str,
):
    effective_user = await _ws_header_user_id(ws)
    if effective_user is None:
        return
    await ws.accept()

    try:
        resolved_policy_id, spec = await _resolve_policy_spec(policy_id)
        context_id = _context_from_websocket(ws, DEFAULT_CONTEXT_ID)
    except HTTPException:
        await ws.close(code=4004, reason=f"Policy '{policy_id}' not found")
        return
    except ValueError as exc:
        await ws.close(code=4004, reason=str(exc))
        return

    try:
        routing_user_id = _routing_user_id(ws, effective_user, spec)
    except HTTPException as exc:
        await ws.close(code=4003, reason=str(exc.detail))
        return

    global active_ws_connections
    active_ws_connections += 1
    try:
        await _ws_agent_proxy(
            ws,
            path,
            routing_user_id,
            policy_id=resolved_policy_id,
            context_id=context_id,
            spec=spec,
        )
    finally:
        active_ws_connections -= 1
        try:
            await ws.close()
        except Exception:
            pass


@router.websocket("/api/terminals/{session_id}")
async def ws_terminal_proxy(
    ws: WebSocket,
    session_id: str,
    user_id: str = Query(""),
    context_id: str = Query(DEFAULT_CONTEXT_ID),
):
    """Default WebSocket terminal proxy (no policy)."""
    effective_user = await _validate_ws_auth(ws, user_id)
    if effective_user is None:
        return
    try:
        context_id = _context_from_websocket(ws, context_id)
    except ValueError as exc:
        await ws.close(code=4004, reason=str(exc))
        return
    await _ws_proxy_handler(ws, session_id, effective_user, context_id=context_id)


@router.websocket("/p/{policy_id}/api/terminals/{session_id}")
async def ws_policy_terminal_proxy(
    ws: WebSocket,
    policy_id: str,
    session_id: str,
    user_id: str = Query(""),
    context_id: str = Query(DEFAULT_CONTEXT_ID),
):
    """Policy-scoped WebSocket terminal proxy."""
    effective_user = await _validate_ws_auth(ws, user_id)
    if effective_user is None:
        return

    try:
        _id, spec = await _resolve_policy_spec(policy_id)
        context_id = _context_from_websocket(ws, context_id)
    except HTTPException:
        await ws.close(code=4004, reason=f"Policy '{policy_id}' not found")
        return
    except ValueError as exc:
        await ws.close(code=4004, reason=str(exc))
        return
    try:
        routing_user_id = _routing_user_id(ws, effective_user, spec)
    except HTTPException as exc:
        await ws.close(code=4003, reason=str(exc.detail))
        return

    await _ws_proxy_handler(
        ws,
        session_id,
        routing_user_id,
        policy_id=_id,
        context_id=context_id,
        spec=spec,
    )
