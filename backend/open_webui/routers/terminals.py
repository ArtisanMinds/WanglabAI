"""Internal WangH workspace gateway.

This module deliberately has no FastAPI router.  The old OpenWebUI product
exposed an arbitrary ``/api/v1/terminals/{server_id}`` HTTP/WebSocket proxy and
allowed the browser to discover configured terminal servers.  WanglabAI does
not expose that surface: DSH owns the browser conversation transport and this
small gateway is used only by the server-side project/file APIs.

Keeping the gateway in a separate module lets the project APIs reuse the
existing Terminals deployment without ever forwarding a browser supplied
server id, credential, or management request.
"""

from __future__ import annotations

import asyncio
import logging
from urllib.parse import urlsplit

import aiohttp
from fastapi import Request
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.background import BackgroundTask

from open_webui.models.groups import Groups
from open_webui.utils.access_control import has_connection_access

log = logging.getLogger(__name__)

HOP_BY_HOP_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)
TERMINAL_IDENTITY_HEADERS = frozenset(
    {
        "x-user-id",
        "x-workspace-id",
        "x-workspace-quota-bytes",
        "x-agent-cpu-cores",
        "x-agent-memory-bytes",
        "x-agent-max-concurrent-jobs",
        "x-agent-run-id",
        "x-agent-job-id",
        "x-agent-session-id",
        "x-terminal-context-id",
    }
)

# These are the only upstream methods used by WangH's project/file APIs.  In
# particular, no Terminal administration, session inventory, or arbitrary
# OpenTerminal path can be reached through this gateway.
ALLOWED_WORKSPACE_PATHS = frozenset(
    {
        "workspace/status",
        "workspace/storage",
        "workspace/storage/batch",
        "files/delete",
        "files/download",
        "files/archive",
        "files/import",
        "files/import/resolve",
        "files/list",
        "files/list/batch",
        "files/mkdir",
        "files/move",
        "files/read",
        "files/trash",
        "files/trash/download",
        "files/trash/purge",
        "files/trash/restore",
        "files/upload",
        "files/office/upload",
        "files/create",
        "files/view",
        "files/write",
    }
)

_terminal_http_session: aiohttp.ClientSession | None = None
_terminal_http_session_lock = asyncio.Lock()


def _new_terminal_http_session() -> aiohttp.ClientSession:
    return aiohttp.ClientSession(
        connector=aiohttp.TCPConnector(
            limit=100,
            limit_per_host=32,
            ttl_dns_cache=300,
            keepalive_timeout=4,
            enable_cleanup_closed=True,
        ),
        timeout=aiohttp.ClientTimeout(
            total=None,
            connect=10,
            sock_connect=10,
            sock_read=360,
        ),
        cookie_jar=aiohttp.DummyCookieJar(),
        trust_env=True,
        auto_decompress=False,
    )


async def _get_terminal_http_session() -> aiohttp.ClientSession:
    global _terminal_http_session

    if _terminal_http_session is not None and not _terminal_http_session.closed:
        return _terminal_http_session

    async with _terminal_http_session_lock:
        if _terminal_http_session is None or _terminal_http_session.closed:
            _terminal_http_session = _new_terminal_http_session()
        return _terminal_http_session


async def close_terminal_proxy_sessions() -> None:
    """Close the internal gateway pool during WebUI shutdown and tests."""

    global _terminal_http_session
    session = _terminal_http_session
    _terminal_http_session = None
    if session is not None and not session.closed:
        await session.close()


def _agent_policy_enabled(connection: dict) -> bool:
    config = connection.get("config") or {}
    return isinstance(config, dict) and bool(config.get("agent_policy_enabled"))


def _normalize_workspace_path(path: str) -> str:
    """Normalize a relative upstream method and reject traversal/management paths."""

    normalized = "/".join(segment for segment in str(path).split("/") if segment)
    if normalized not in ALLOWED_WORKSPACE_PATHS:
        raise ValueError("Terminal path is not available")
    return normalized


def _upstream_headers(
    request: Request, user_id: str, connection: dict
) -> dict[str, str]:
    """Copy safe request headers and replace all identity headers server-side."""

    headers = {
        key: value
        for key, value in request.headers.items()
        if key.lower()
        not in HOP_BY_HOP_HEADERS
        | TERMINAL_IDENTITY_HEADERS
        | {
            "authorization",
            "cookie",
            "host",
            "x-oauth-access-token",
        }
    }

    if _agent_policy_enabled(connection):
        from open_webui.utils.agent_workspace import workspace_headers

        # Browser supplied session identity is not trusted.  The workspace
        # helper derives a stable tenant key and preserves only the run-scoped
        # session id created by WangH.
        headers.pop("x-session-id", None)
        headers.update(
            workspace_headers(
                user_id,
                identity_user_id=(
                    user_id
                    if str(connection.get("auth_type") or "bearer") == "session"
                    else None
                ),
                session_id=request.headers.get("x-session-id"),
                context_id="default",
            )
        )
    else:
        # This branch is retained for direct unit callers only.  The public
        # gateway rejects non-agent connections before it can be used.
        headers["X-User-Id"] = user_id

    return headers


async def _request_body(request: Request):
    async for chunk in request.stream():
        if chunk:
            yield chunk


async def _response_body(response: aiohttp.ClientResponse):
    try:
        async for chunk in response.content.iter_chunked(64 * 1024):
            yield chunk
    finally:
        response.release()


async def proxy_terminal(
    server_id: str,
    path: str,
    request: Request,
    user,
):
    """Proxy one allow-listed project operation to the user's Agent container.

    This is intentionally a plain helper, rather than a route handler.  Only
    ``agent_files`` and other WangH server code may call it.
    """

    connections = request.app.state.config.TERMINAL_SERVER_CONNECTIONS or []
    connection = next((c for c in connections if c.get("id") == server_id), None)

    if (
        connection is None
        or not connection.get("enabled", True)
        or not _agent_policy_enabled(connection)
    ):
        return JSONResponse(
            {"error": "Wanglab Harness workspace is unavailable"}, status_code=404
        )

    user_group_ids = {group.id for group in Groups.get_groups_by_member_id(user.id)}
    if not has_connection_access(user, connection, user_group_ids):
        return JSONResponse({"error": "Access denied"}, status_code=403)

    try:
        normalized_path = _normalize_workspace_path(path)
    except ValueError:
        return JSONResponse({"error": "Terminal path is not available"}, status_code=404)

    from open_webui.utils.agent_terminal import (
        AgentTerminalPolicyError,
        ensure_agent_terminal_policy,
    )
    from open_webui.utils.agent_workspace import agent_terminal_base_url

    try:
        await ensure_agent_terminal_policy(connection)
    except AgentTerminalPolicyError as error:
        log.error("Agent Terminal policy is unavailable: %s", error)
        return JSONResponse(
            {"error": "Wanglab Harness workspace is unavailable"}, status_code=503
        )

    base_url = agent_terminal_base_url(connection).rstrip("/")
    if not base_url:
        return JSONResponse(
            {"error": "Wanglab Harness workspace is unavailable"}, status_code=503
        )

    # Reject malformed configured URLs before concatenating a path.  The
    # connection itself is administrator-owned, but this keeps diagnostics
    # deterministic and avoids accidentally targeting a non-HTTP scheme.
    parsed_base = urlsplit(base_url)
    if parsed_base.scheme not in {"http", "https"} or not parsed_base.netloc:
        return JSONResponse(
            {"error": "Wanglab Harness workspace is unavailable"}, status_code=503
        )

    target_url = f"{base_url}/{normalized_path}"
    if request.query_params:
        target_url += f"?{request.query_params}"

    headers = _upstream_headers(request, user.id, connection)
    auth_type = str(connection.get("auth_type") or "bearer").strip().lower()
    cookies = {}
    if auth_type == "bearer":
        key = str(connection.get("key") or "")
        if not key:
            return JSONResponse(
                {"error": "Wanglab Harness workspace is unavailable"}, status_code=503
            )
        headers["Authorization"] = f"Bearer {key}"
    elif auth_type == "session":
        token = getattr(getattr(request, "state", None), "token", None)
        credentials = getattr(token, "credentials", None)
        if not credentials:
            return JSONResponse({"error": "Authentication required"}, status_code=401)
        headers["Authorization"] = f"Bearer {credentials}"
        cookies = request.cookies
    else:
        # WangH never permits an un-authenticated or browser-OAuth Terminal
        # connection for workspace operations.
        return JSONResponse(
            {"error": "Wanglab Harness workspace is unavailable"}, status_code=503
        )

    session = await _get_terminal_http_session()
    upstream_response = None
    try:
        upstream_response = await session.request(
            method=request.method,
            url=target_url,
            headers=headers,
            cookies=cookies,
            data=(
                _request_body(request)
                if request.method not in {"GET", "HEAD"}
                else None
            ),
        )
        filtered_headers = {
            key: value
            for key, value in upstream_response.headers.items()
            if key.lower() not in HOP_BY_HOP_HEADERS
        }
        return StreamingResponse(
            content=_response_body(upstream_response),
            status_code=upstream_response.status,
            headers=filtered_headers,
            background=BackgroundTask(upstream_response.release),
        )
    except Exception as error:
        if upstream_response is not None:
            upstream_response.release()
        log.exception("Internal WangH Terminal gateway error: %s", error)
        return JSONResponse(
            {"error": "Wanglab Harness workspace request failed"}, status_code=502
        )


__all__ = [
    "ALLOWED_WORKSPACE_PATHS",
    "HOP_BY_HOP_HEADERS",
    "TERMINAL_IDENTITY_HEADERS",
    "_get_terminal_http_session",
    "_new_terminal_http_session",
    "_normalize_workspace_path",
    "_response_body",
    "_upstream_headers",
    "close_terminal_proxy_sessions",
    "proxy_terminal",
]
