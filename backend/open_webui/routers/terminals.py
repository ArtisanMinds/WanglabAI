"""Reverse proxy for admin-configured terminal servers.

Routes:
  GET  /                         — list terminals the user has access to
  *    /{server_id}/{path:path}  — proxy request to terminal server
"""

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import secrets
from contextlib import asynccontextmanager

import aiohttp
from fastapi import APIRouter, Depends, Request, WebSocket
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.background import BackgroundTask

from open_webui.env import (
    AGENT_DEFAULT_TERMINAL_ID,
    AGENT_RUNTIME_SECRET,
    WEBUI_SECRET_KEY,
)
from open_webui.utils.auth import get_verified_user
from open_webui.utils.access_control import has_connection_access
from open_webui.models.groups import Groups

log = logging.getLogger(__name__)

HOP_BY_HOP_HEADERS = frozenset(
    (
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    )
)
TERMINAL_IDENTITY_HEADERS = frozenset(
    (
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
    )
)

_terminal_http_session: aiohttp.ClientSession | None = None
_terminal_http_session_lock = asyncio.Lock()
_terminal_ws_session: aiohttp.ClientSession | None = None
_terminal_ws_session_lock = asyncio.Lock()


def _new_terminal_http_session() -> aiohttp.ClientSession:
    return aiohttp.ClientSession(
        connector=aiohttp.TCPConnector(
            limit=100,
            limit_per_host=32,
            ttl_dns_cache=300,
            keepalive_timeout=30,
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


def _new_terminal_ws_session() -> aiohttp.ClientSession:
    return aiohttp.ClientSession(
        connector=aiohttp.TCPConnector(
            limit=64,
            limit_per_host=64,
            ttl_dns_cache=300,
            keepalive_timeout=30,
        ),
        timeout=aiohttp.ClientTimeout(
            total=None,
            connect=10,
            sock_connect=10,
            sock_read=None,
        ),
        cookie_jar=aiohttp.DummyCookieJar(),
        trust_env=True,
    )


async def _get_terminal_http_session() -> aiohttp.ClientSession:
    global _terminal_http_session

    if _terminal_http_session is not None and not _terminal_http_session.closed:
        return _terminal_http_session

    async with _terminal_http_session_lock:
        if _terminal_http_session is None or _terminal_http_session.closed:
            _terminal_http_session = _new_terminal_http_session()
        return _terminal_http_session


async def _close_terminal_http_session() -> None:
    global _terminal_http_session

    session = _terminal_http_session
    _terminal_http_session = None
    if session is not None and not session.closed:
        await session.close()


async def _get_terminal_ws_session() -> aiohttp.ClientSession:
    global _terminal_ws_session

    if _terminal_ws_session is not None and not _terminal_ws_session.closed:
        return _terminal_ws_session

    async with _terminal_ws_session_lock:
        if _terminal_ws_session is None or _terminal_ws_session.closed:
            _terminal_ws_session = _new_terminal_ws_session()
        return _terminal_ws_session


async def _close_terminal_ws_session() -> None:
    global _terminal_ws_session

    session = _terminal_ws_session
    _terminal_ws_session = None
    if session is not None and not session.closed:
        await session.close()


@asynccontextmanager
async def _terminal_lifespan(_app):
    await asyncio.gather(_get_terminal_http_session(), _get_terminal_ws_session())
    try:
        yield
    finally:
        await asyncio.gather(
            _close_terminal_http_session(),
            _close_terminal_ws_session(),
        )


router = APIRouter(lifespan=_terminal_lifespan)


def _terminal_session_secret() -> bytes:
    return str(
        AGENT_RUNTIME_SECRET or WEBUI_SECRET_KEY or "wanglab-terminal-session-local"
    ).encode("utf-8")


def _new_terminal_session_id(server_id: str, user_id: str) -> str:
    nonce = secrets.token_urlsafe(18)
    payload = f"{server_id}\0{user_id}\0{nonce}".encode("utf-8")
    signature = (
        base64.urlsafe_b64encode(
            hmac.new(_terminal_session_secret(), payload, hashlib.sha256).digest()[:18]
        )
        .decode("ascii")
        .rstrip("=")
    )
    return f"wui.{nonce}.{signature}"


def _owns_terminal_session(session_id: str, server_id: str, user_id: str) -> bool:
    try:
        prefix, nonce, supplied_signature = session_id.split(".", 2)
    except ValueError:
        return False
    if prefix != "wui" or not nonce or not supplied_signature:
        return False
    payload = f"{server_id}\0{user_id}\0{nonce}".encode("utf-8")
    expected_signature = (
        base64.urlsafe_b64encode(
            hmac.new(_terminal_session_secret(), payload, hashlib.sha256).digest()[:18]
        )
        .decode("ascii")
        .rstrip("=")
    )
    return hmac.compare_digest(supplied_signature, expected_signature)


def _is_terminal_management_path(path: str) -> bool:
    normalized = "/".join(segment for segment in path.split("/") if segment)
    return bool(
        normalized == "api/v1"
        or normalized.startswith("api/v1/")
        or normalized == "p"
        or normalized.startswith("p/")
    )


def _agent_policy_enabled(connection: dict) -> bool:
    config = connection.get("config") or {}
    return isinstance(config, dict) and bool(config.get("agent_policy_enabled"))


def _rewritten_response_headers(headers) -> dict[str, str]:
    """Keep upstream metadata that remains valid after rewriting the body."""
    return {
        key: value
        for key, value in headers.items()
        if key.lower() not in HOP_BY_HOP_HEADERS | {"content-length"}
    }


def _terminal_session_path_id(path: str) -> str | None:
    parts = [segment for segment in path.split("/") if segment]
    if len(parts) == 3 and parts[:2] == ["api", "terminals"]:
        return parts[2]
    return None


def _upstream_headers(
    request: Request, user_id: str, connection: dict
) -> dict[str, str]:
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

    auth_type = connection.get("auth_type", "bearer")
    if _agent_policy_enabled(connection):
        from open_webui.utils.agent_workspace import workspace_headers

        for key in list(headers):
            if key.lower() == "x-session-id":
                headers.pop(key, None)
        headers.update(
            workspace_headers(
                user_id,
                identity_user_id=user_id if auth_type == "session" else None,
                session_id=request.headers.get("x-session-id"),
                context_id="default",
            )
        )
    else:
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


@router.get("/")
async def list_terminal_servers(request: Request, user=Depends(get_verified_user)):
    """Return terminal servers the authenticated user has access to."""
    connections = request.app.state.config.TERMINAL_SERVER_CONNECTIONS or []
    user_group_ids = {group.id for group in Groups.get_groups_by_member_id(user.id)}

    accessible = [
        connection
        for connection in connections
        if connection.get("enabled", True)
        and has_connection_access(user, connection, user_group_ids)
    ]
    agent_connections = [
        connection for connection in accessible if _agent_policy_enabled(connection)
    ]
    agent_default = next(
        (
            connection
            for connection in agent_connections
            if AGENT_DEFAULT_TERMINAL_ID
            and connection.get("id") == AGENT_DEFAULT_TERMINAL_ID
        ),
        None,
    ) or next(iter(agent_connections), None)

    return [
        {
            "id": connection.get("id", ""),
            "url": connection.get("url", ""),
            "name": connection.get("name", ""),
            "agent_policy_enabled": _agent_policy_enabled(connection),
            "agent_default": bool(agent_default and connection is agent_default),
        }
        for connection in accessible
    ]


PROXY_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]


@router.api_route("/{server_id}/{path:path}", methods=PROXY_METHODS)
async def proxy_terminal(
    server_id: str,
    path: str,
    request: Request,
    user=Depends(get_verified_user),
):
    """Proxy a request to the admin terminal server identified by *server_id*."""
    connections = request.app.state.config.TERMINAL_SERVER_CONNECTIONS or []
    connection = next((c for c in connections if c.get("id") == server_id), None)

    if connection is None or not connection.get("enabled", True):
        return JSONResponse(
            {"error": f"Terminal server '{server_id}' not found"}, status_code=404
        )

    user_group_ids = {group.id for group in Groups.get_groups_by_member_id(user.id)}
    if not has_connection_access(user, connection, user_group_ids):
        return JSONResponse({"error": "Access denied"}, status_code=403)

    auth_type = connection.get("auth_type", "bearer")
    if _is_terminal_management_path(path):
        return JSONResponse(
            {"error": "Terminal path is not available"}, status_code=404
        )

    terminal_session_id = _terminal_session_path_id(path)
    if terminal_session_id and not _owns_terminal_session(
        terminal_session_id, server_id, user.id
    ):
        return JSONResponse({"error": "Terminal session not found"}, status_code=404)

    base_url = (connection.get("url") or "").rstrip("/")
    if not base_url:
        return JSONResponse(
            {"error": "Terminal server URL not configured"}, status_code=503
        )

    if _agent_policy_enabled(connection):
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
                {"error": "Agent Terminal policy is unavailable"},
                status_code=503,
            )
        base_url = agent_terminal_base_url(connection)

    target_url = f"{base_url}/{path}"
    if request.query_params:
        target_url += f"?{request.query_params}"

    headers = _upstream_headers(request, user.id, connection)
    created_session_id = None
    if request.method == "POST" and path.strip("/") == "api/terminals":
        created_session_id = _new_terminal_session_id(server_id, user.id)
        headers["X-Session-Id"] = created_session_id
    cookies = {}

    if auth_type == "bearer":
        headers["Authorization"] = f"Bearer {connection.get('key', '')}"
    elif auth_type == "session":
        cookies = request.cookies
        headers["Authorization"] = f"Bearer {request.state.token.credentials}"
    elif auth_type == "system_oauth":
        cookies = request.cookies
        oauth_token = request.headers.get("x-oauth-access-token", "")
        if oauth_token:
            headers["Authorization"] = f"Bearer {oauth_token}"
    # auth_type == "none": no Authorization header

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
        if created_session_id is not None:
            body = await upstream_response.read()
            upstream_response.release()
            try:
                payload = json.loads(body)
            except (TypeError, ValueError):
                payload = None
            if upstream_response.status < 400 and (
                not isinstance(payload, dict) or payload.get("id") != created_session_id
            ):
                return JSONResponse(
                    {
                        "error": "Terminal server did not preserve the assigned session ID"
                    },
                    status_code=502,
                )
            return Response(
                content=body,
                status_code=upstream_response.status,
                headers=filtered_headers,
            )
        if request.method == "GET" and path.strip("/") == "api/terminals":
            body = await upstream_response.read()
            upstream_response.release()
            try:
                payload = json.loads(body)
            except (TypeError, ValueError):
                payload = None
            if upstream_response.status < 400 and isinstance(payload, list):
                return JSONResponse(
                    [
                        item
                        for item in payload
                        if isinstance(item, dict)
                        and _owns_terminal_session(
                            str(item.get("id") or ""), server_id, user.id
                        )
                    ],
                    status_code=upstream_response.status,
                    headers=_rewritten_response_headers(upstream_response.headers),
                )
            return Response(
                content=body,
                status_code=upstream_response.status,
                headers=filtered_headers,
            )
        return StreamingResponse(
            content=_response_body(upstream_response),
            status_code=upstream_response.status,
            headers=filtered_headers,
            background=BackgroundTask(upstream_response.release),
        )

    except Exception as error:
        if upstream_response is not None:
            upstream_response.release()
        log.exception("Terminal proxy error: %s", error)
        return JSONResponse(
            {"error": f"Terminal proxy error: {error}"}, status_code=502
        )


# ---------------------------------------------------------------------------
# WebSocket proxy for interactive terminal sessions
# ---------------------------------------------------------------------------


async def _resolve_authenticated_connection(ws: WebSocket, server_id: str):
    """Authenticate a WebSocket via first-message auth and resolve the terminal server.

    The client must send ``{"type": "auth", "token": "<jwt>"}`` as its first
    message after connecting.

    Returns ``(user, connection, auth_payload)`` on success, or ``None`` after
    closing *ws* with an appropriate error code.
    """
    import asyncio
    import json
    from open_webui.utils.auth import get_verified_user_by_token

    # First-message authentication
    try:
        raw = await asyncio.wait_for(ws.receive_text(), timeout=10.0)
        payload = json.loads(raw)
        if payload.get("type") != "auth":
            await ws.close(code=4001, reason="Expected auth message")
            return None
        user = await get_verified_user_by_token(
            payload.get("token", ""), getattr(ws.app.state, "redis", None)
        )
        if user is None:
            await ws.close(code=4001, reason="Invalid token")
            return None
    except (asyncio.TimeoutError, json.JSONDecodeError):
        await ws.close(code=4001, reason="Auth timeout or invalid payload")
        return None
    except Exception:
        await ws.close(code=4001, reason="Invalid token")
        return None

    # Resolve terminal server
    connections = ws.app.state.config.TERMINAL_SERVER_CONNECTIONS or []
    connection = next((c for c in connections if c.get("id") == server_id), None)

    if connection is None or not connection.get("enabled", True):
        await ws.close(code=4004, reason="Terminal server not found")
        return None

    user_group_ids = {group.id for group in Groups.get_groups_by_member_id(user.id)}
    if not has_connection_access(user, connection, user_group_ids):
        await ws.close(code=4003, reason="Access denied")
        return None

    return user, connection, payload


@router.websocket("/{server_id}/api/terminals/{session_id}")
async def ws_terminal(
    ws: WebSocket,
    server_id: str,
    session_id: str,
):
    """Proxy an interactive WebSocket terminal session to a terminal server.

    Uses first-message auth: the client sends ``{"type": "auth", "token": "<jwt>"}``
    as its first message. The proxy validates the JWT, then connects to the
    upstream terminal server and authenticates with the server's API key.
    """
    await ws.accept()

    result = await _resolve_authenticated_connection(ws, server_id)
    if result is None:
        return
    user, connection, auth_payload = result

    if not _owns_terminal_session(session_id, server_id, user.id):
        await ws.close(code=4004, reason="Terminal session not found")
        return

    base_url = (connection.get("url") or "").rstrip("/")
    if not base_url:
        await ws.close(code=4003, reason="Terminal server URL not configured")
        return

    auth_type = connection.get("auth_type", "bearer")
    upstream_params = {}
    upstream_headers = {}
    if _agent_policy_enabled(connection):
        from open_webui.utils.agent_terminal import (
            AgentTerminalPolicyError,
            ensure_agent_terminal_policy,
        )
        from open_webui.utils.agent_workspace import (
            agent_terminal_base_url,
            workspace_headers,
            workspace_key,
        )

        try:
            await ensure_agent_terminal_policy(connection)
        except AgentTerminalPolicyError:
            await ws.close(code=4003, reason="Agent Terminal policy is unavailable")
            return
        identity_user_id = user.id if auth_type == "session" else workspace_key(user.id)
        upstream_params["user_id"] = identity_user_id
        upstream_params["context_id"] = "default"
        base_url = agent_terminal_base_url(connection)
        upstream_headers.update(
            workspace_headers(
                user.id,
                identity_user_id=identity_user_id,
                context_id="default",
            )
        )
    else:
        upstream_params["user_id"] = user.id
    ws_base = base_url.replace("https://", "wss://").replace("http://", "ws://")
    import urllib.parse

    safe_session_id = urllib.parse.quote(session_id, safe="")
    upstream_url = f"{ws_base}/api/terminals/{safe_session_id}"
    if upstream_params:
        upstream_url += f"?{urllib.parse.urlencode(upstream_params)}"

    session = await _get_terminal_ws_session()
    try:
        async with session.ws_connect(
            upstream_url,
            headers=upstream_headers,
        ) as upstream:
            import asyncio
            import json as _json

            # First-message auth to upstream terminal server
            if auth_type == "bearer":
                key = connection.get("key", "")
                await upstream.send_str(_json.dumps({"type": "auth", "token": key}))
            else:
                await upstream.send_str(
                    _json.dumps(
                        {"type": "auth", "token": auth_payload.get("token", "")}
                    )
                )

            async def _client_to_upstream():
                """Forward client → upstream."""
                try:
                    while True:
                        msg = await ws.receive()
                        if msg["type"] == "websocket.disconnect":
                            break
                        elif "bytes" in msg and msg["bytes"]:
                            await upstream.send_bytes(msg["bytes"])
                        elif "text" in msg and msg["text"]:
                            await upstream.send_str(msg["text"])
                except Exception:
                    pass

            async def _upstream_to_client():
                """Forward upstream → client."""
                try:
                    async for msg in upstream:
                        if msg.type == aiohttp.WSMsgType.BINARY:
                            await ws.send_bytes(msg.data)
                        elif msg.type == aiohttp.WSMsgType.TEXT:
                            await ws.send_text(msg.data)
                        elif msg.type in (
                            aiohttp.WSMsgType.CLOSE,
                            aiohttp.WSMsgType.ERROR,
                        ):
                            break
                except Exception:
                    pass

            tasks = [
                asyncio.create_task(_client_to_upstream()),
                asyncio.create_task(_upstream_to_client()),
            ]
            _done, pending = await asyncio.wait(
                tasks, return_when=asyncio.FIRST_COMPLETED
            )
            for task in pending:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
    except Exception as e:
        log.exception("Terminal WebSocket proxy error: %s", e)
    finally:
        try:
            await ws.close()
        except Exception:
            pass
