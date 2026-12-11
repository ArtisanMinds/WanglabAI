"""Chat-scoped Browser relay for the WangH Executor.

The Executor owns Browser sessions and rewrites page resources relative to its
capability URL.  This router preserves that URL layout while keeping the
Executor route credential on the server.
"""

from __future__ import annotations

import json
import re
from contextlib import suppress
from datetime import timedelta
import asyncio
from urllib.parse import quote, urlsplit

import aiohttp
from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket
from fastapi.responses import Response, StreamingResponse
from open_webui.utils.agent_terminal import _WorkspaceExecutorIdle

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from open_webui.routers.dsh_web import DshChatContext
from open_webui.utils.auth import create_token, decode_token, get_verified_user, is_valid_token

router = APIRouter(prefix="/chats/{chat_id}/_wangh/browser", tags=["dsh-browser"])


def _dsh():
    from open_webui.routers import dsh_web
    return dsh_web


def _terminal_id(user, context: DshChatContext) -> str:
    return _dsh()._terminal_session_id(str(user.id), context.chat_id, context.workspace_root)


async def _context(request: Request, user, chat_id: str) -> DshChatContext:
    return await _dsh()._resolve_scoped_surface_context(request, user, chat_id)


async def _session_request(request: Request, user, context: DshChatContext,
                           method: str, path: str, *, payload: dict | None = None):
    terminal_id = _terminal_id(user, context)
    closing = method == "DELETE"
    try:
        target = await _dsh()._resolve_terminal_target(
            request, user, context_id=context.terminal_context_id, existing_only=closing,
        )
        try:
            code, body = await _dsh()._terminal_http(target, method, path, terminal_id, payload=payload)
        except aiohttp.ClientConnectorError:
            if not target.direct:
                raise
        else:
            if not target.direct or code not in {401, 403}:
                return code, body
        if closing:
            target = await _dsh()._resolve_terminal_target(
                request, user, context_id=context.terminal_context_id, existing_only=True, force_refresh=True,
            )
        else:
            target = await _dsh()._refresh_workspace_read_route(request, user, context, target)
        return await _dsh()._terminal_http(target, method, path, terminal_id, payload=payload)
    except _WorkspaceExecutorIdle:
        return 200, b'{"status":"closed"}'
    except (aiohttp.ClientError, asyncio.TimeoutError) as error:
        raise HTTPException(503, "Browser session is temporarily unavailable") from error


async def _view_response(request: Request, user, context: DshChatContext,
                         sid: str, token: str, suffix: str) -> Response:
    _capability, executor_token = _split_view_token(token)
    path = f"browser/view/{sid}/{executor_token}"
    if suffix:
        path += f"/{suffix.lstrip('/')}"
    session = await _dsh()._get_proxy_session(browser=True)
    length = request.headers.get("content-length")
    chunked = "transfer-encoding" in request.headers
    try:
        for refresh in (False, True):
            target = _dsh()._terminal_target(await _dsh()._resolve_terminal_target(
                request, user, context_id=context.terminal_context_id, existing_only=True, force_refresh=refresh,
            ))
            headers = {**_dsh()._request_headers(request, target), "X-Session-Id": _terminal_id(user, context)}
            if length is not None and not chunked:
                headers["Content-Length"] = length
            try:
                upstream = await session.request(
                    request.method, _dsh()._upstream_url(target, path, str(request.query_params)),
                    headers=headers,
                    data=request.stream() if chunked or (length is not None and int(length) > 0) else None,
                    allow_redirects=False,
                )
                break
            except aiohttp.ClientConnectorError:
                if refresh or not target.direct:
                    raise
    except _WorkspaceExecutorIdle as error:
        raise HTTPException(404, "Browser session expired") from error
    except (aiohttp.ClientError, asyncio.TimeoutError) as error:
        raise HTTPException(503, "Browser resource is temporarily unavailable") from error
    output = _dsh()._response_headers(upstream.headers)
    if location := upstream.headers.get("location"):
        inner = f"/browser/view/{sid}/{executor_token}"
        output["location"] = location.replace(inner, _view_prefix(request, sid, token))
    if request.method == "HEAD":
        upstream.release()
        return Response(status_code=upstream.status, headers=output)
    content_type = upstream.headers.get("content-type", "")
    if any(kind in content_type for kind in ("text/html", "text/css", "javascript")):
        body = await upstream.read()
        upstream.release()
        # Open Terminal rewrites resource URLs with its own capability token.
        # Relative prefixes already preserve the relay's path and capability.
        # Absolute prefixes must include the chat scope as well as both tokens.
        try:
            text = body.decode(upstream.charset or "utf-8", errors="replace")
            text = text.replace(
                f"/browser/view/{sid}/{executor_token}",
                _view_prefix(request, sid, token),
            )
            body = text.encode("utf-8")
            output["content-type"] = content_type.split(";", 1)[0] + "; charset=utf-8"
        except (LookupError, UnicodeError):
            pass
        return Response(body, status_code=upstream.status, headers=output)

    async def stream():
        try:
            async for chunk in upstream.content.iter_chunked(64 * 1024):
                yield chunk
        finally:
            upstream.release()

    return StreamingResponse(stream(), status_code=upstream.status, headers=output)


def _split_view_token(value: str) -> tuple[str, str]:
    """Split the WangH capability from the Executor capability in a view URL."""
    capability, separator, executor = value.partition("~")
    if (not separator or not re.fullmatch(r"[A-Za-z0-9_.-]{20,1024}", capability)
        or not re.fullmatch(r"[A-Za-z0-9_-]{20,128}", executor)):
        raise HTTPException(404, "Browser session expired")
    return capability, executor


def _view_prefix(request: Request, sid: str, token: str) -> str:
    chat_prefix = request.url.path.rsplit("/_wangh/browser", 1)[0]
    return f"{chat_prefix}/_wangh/browser/view/{sid}/{token}"


def _view_path(request: Request, chat_id: str, sid: str, capability: str,
               executor_token: str, url: str) -> str:
    """Build the first same-origin frame URL for a remote Browser address."""
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise HTTPException(400, "Browser URL must use HTTP or HTTPS")
    host = quote(parsed.netloc, safe=":[]")
    path = quote(parsed.path or "/", safe="/%:@!$&'()*+,;=-._~")
    query = f"?{parsed.query}" if parsed.query else ""
    token = f"{capability}~{executor_token}"
    fragment = f"#{parsed.fragment}" if parsed.fragment else ""
    return f"{_view_prefix(request, sid, token)}/frame/{parsed.scheme}/{host}{path}{query}{fragment}"


async def _view_identity(request: Request, chat_id: str, sid: str, token: str):
    if not re.fullmatch(r"[A-Za-z0-9_-]{20,128}", sid):
        raise HTTPException(404, "Browser session expired")
    capability, _executor = _split_view_token(token)
    decoded = decode_token(capability)
    if (not isinstance(decoded, dict) or "id" in decoded
        or not isinstance(decoded.get("user"), str)
        or decoded.get("browser_chat_id") != chat_id
        or decoded.get("browser_session_id") != sid):
        raise HTTPException(404, "Browser session expired")
    app = request.scope.get("app")
    if not await is_valid_token(decoded, getattr(getattr(app, "state", None), "redis", None)):
        raise HTTPException(404, "Browser session expired")
    from open_webui.models.users import Users
    user = await asyncio.to_thread(Users.get_user_by_id, decoded["user"])
    if user is None or user.role not in {"user", "admin"}:
        raise HTTPException(404, "Browser session expired")
    return user


@router.post("/sessions")
async def create_session(request: Request, chat_id: str, user=Depends(get_verified_user)) -> dict:
    context = await _context(request, user, chat_id)
    try:
        payload = await request.json()
    except ValueError as error:
        raise HTTPException(400, "Invalid Browser session request") from error
    if not isinstance(payload, dict) or set(payload) - {"url"} or not isinstance(payload.get("url", ""), str):
        raise HTTPException(400, "Invalid Browser session request")
    code, body = await _session_request(request, user, context, "POST", "browser/sessions", payload=payload)
    if code >= 400:
        return Response(body, status_code=code, media_type="application/json")
    try:
        value = json.loads(body)
        sid, token = value["id"], value["token"]
    except (ValueError, KeyError, TypeError) as error:
        raise HTTPException(502, "Invalid Browser session response") from error
    if not isinstance(sid, str) or not isinstance(token, str):
        raise HTTPException(502, "Invalid Browser session response")
    capability = create_token({
        "user": str(user.id), "browser_chat_id": chat_id,
        "browser_session_id": sid,
    }, expires_delta=timedelta(days=1))
    value["viewPath"] = _view_path(request, chat_id, sid, capability, token, str(value.get("url") or payload.get("url") or ""))
    del value["token"]
    return value


@router.delete("/sessions/{sid}")
async def close_session(request: Request, chat_id: str, sid: str, user=Depends(get_verified_user)) -> Response:
    context = await _context(request, user, chat_id)
    code, body = await _session_request(request, user, context, "DELETE", f"browser/sessions/{sid}")
    return Response(body, status_code=code, media_type="application/json")


@router.patch("/sessions/{sid}")
async def update_session(request: Request, chat_id: str, sid: str, user=Depends(get_verified_user)) -> Response:
    context = await _context(request, user, chat_id)
    try:
        payload = await request.json()
    except ValueError as error:
        raise HTTPException(400, "Invalid Browser session request") from error
    if not isinstance(payload, dict) or set(payload) - {"url", "title", "active"}:
        raise HTTPException(400, "Invalid Browser session request")
    code, body = await _session_request(request, user, context, "PATCH", f"browser/sessions/{sid}", payload=payload)
    if code < 400:
        try:
            value = json.loads(body)
            executor_token = value["token"]
            capability = create_token({"user": str(user.id), "browser_chat_id": chat_id, "browser_session_id": sid}, expires_delta=timedelta(days=1))
            value["viewPath"] = _view_path(request, chat_id, sid, capability, executor_token, str(value.get("url") or payload.get("url") or ""))
            del value["token"]
            body = json.dumps(value).encode()
        except (ValueError, KeyError, TypeError) as error:
            raise HTTPException(502, "Invalid Browser session response") from error
    return Response(body, status_code=code, media_type="application/json")


@router.api_route("/view/{sid}/{token}", methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
@router.api_route("/view/{sid}/{token}/{suffix:path}", methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
async def view(request: Request, chat_id: str, sid: str, token: str, suffix: str = "") -> Response:
    user = await _view_identity(request, chat_id, sid, token)
    context = await _context(request, user, chat_id)
    return await _view_response(request, user, context, sid, token, suffix)


@router.websocket("/view/{sid}/{token}/ws")
async def websocket_view(websocket: WebSocket, chat_id: str, sid: str, token: str) -> None:
    try:
        user = await _view_identity(websocket, chat_id, sid, token)
    except HTTPException:
        await websocket.close(code=4404, reason="Browser session expired")
        return
    try:
        context = await _context(websocket, user, chat_id)
        target = _dsh()._terminal_target(await _dsh()._resolve_terminal_target(
            websocket, user, context_id=context.terminal_context_id, existing_only=True,
        ))
        session = await _dsh()._get_proxy_session(browser=True)
        _capability, executor_token = _split_view_token(token)
        url = _dsh()._upstream_url(target, f"browser/view/{sid}/{executor_token}/ws", "")
        url = re.sub(r"^http://", "ws://", url)
        url = re.sub(r"^https://", "wss://", url)
        upstream = await session.ws_connect(
            url,
            headers={**_dsh()._request_headers(websocket, target), "X-Session-Id": _terminal_id(user, context)},
            max_msg_size=16 * 1024 * 1024,
        )
    except (_WorkspaceExecutorIdle, HTTPException, aiohttp.ClientError, asyncio.TimeoutError) as error:
        await websocket.close(code=4404 if isinstance(error, (_WorkspaceExecutorIdle, HTTPException)) else 1013)
        return
    await websocket.accept()
    try:
        async def downlink():
            async for message in upstream:
                if message.type == aiohttp.WSMsgType.TEXT:
                    await websocket.send_text(message.data)
                elif message.type == aiohttp.WSMsgType.BINARY:
                    await websocket.send_bytes(message.data)

        async def uplink():
            while True:
                message = await websocket.receive()
                if message["type"] == "websocket.disconnect":
                    return
                if message.get("text") is not None:
                    await upstream.send_str(message["text"])
                elif message.get("bytes") is not None:
                    await upstream.send_bytes(message["bytes"])

        tasks = {asyncio.create_task(downlink()), asyncio.create_task(uplink())}
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
    finally:
        await upstream.close()
        with suppress(RuntimeError):
            await websocket.close()

