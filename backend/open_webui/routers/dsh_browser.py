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
from pydantic import BaseModel, ConfigDict, Field
from open_webui.utils.agent_terminal import _WorkspaceExecutorIdle
from typing import Literal, TYPE_CHECKING

if TYPE_CHECKING:
    from open_webui.routers.dsh_web import DshChatContext
from open_webui.utils.auth import create_token, decode_token, get_verified_user, is_valid_token

router = APIRouter(prefix="/chats/{chat_id}/_wangh/browser", tags=["dsh-browser"])
BROWSER_TOOL_IDS = {f"builtin:{name}": name for name in ("browser_tabs", "browser_snapshot", "browser_action")}
BROWSER_TOOL_NAMES = frozenset(BROWSER_TOOL_IDS.values())


class BrowserToolAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["navigate", "back", "forward", "reload", "click", "scroll", "type", "key"]
    ref: str | None = Field(default=None, pattern=r"^@e[0-9]+$", max_length=64)
    url: str | None = Field(default=None, max_length=16384)
    text: str | None = Field(default=None, max_length=10000)
    direction: Literal["up", "down", "left", "right"] | None = None
    amount: int | None = Field(default=None, ge=1, le=10000)
    key: Literal["Enter", "Tab", "Escape", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Backspace"] | None = None


class BrowserToolTab(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")


class BrowserToolActions(BrowserToolTab):
    actions: list[BrowserToolAction] = Field(min_length=1, max_length=10)


def _tool_schema(model: type[BaseModel]) -> dict:
    """Use the same input models for the request bridge and DSH tool schemas."""
    schema = model.model_json_schema()
    definitions = schema.get("$defs", {})

    def project(node: dict) -> dict:
        if ref := node.get("$ref"):
            return project(definitions[ref.rsplit("/", 1)[-1]])
        if options := node.get("anyOf"):
            return project(next(option for option in options if option.get("type") != "null"))
        result = {key: node[key] for key in ("type", "enum", "required", "additionalProperties") if key in node}
        if "properties" in node:
            result["properties"] = {name: project(child) for name, child in node["properties"].items()}
        if "items" in node:
            result["items"] = project(node["items"])
        return result

    return project(schema)


def browser_tool_definitions(capability: dict) -> list[dict]:
    tools = (
        ("browser_tabs", "List the Chrome Browser tabs currently visible in this chat.", {"type": "object", "properties": {}, "additionalProperties": False}),
        ("browser_snapshot", "Read the visible Chrome Browser tab's accessibility tree and element refs. Defaults to the active tab.", _tool_schema(BrowserToolTab)),
        ("browser_action", "Interact with the visible Chrome Browser tab and return its updated accessibility tree. Use a ref from browser_snapshot for click and type, a public HTTP(S) URL for navigate, or a page key for key. Only use actions requested by the user. Run known steps in order and inspect the page before retrying an uncertain action.", _tool_schema(BrowserToolActions)),
    )
    return [{"name": name, "description": description, "parameters": parameters,
             "executor": {**capability, "toolId": f"builtin:{name}"}}
            for name, description, parameters in tools]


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
    switching = path.startswith("browser/isolated/sessions/")
    try:
        target = await _dsh()._resolve_terminal_target(
            request, user, context_id=context.terminal_context_id, existing_only=closing or switching,
        )
        if switching and not target.direct:
            return 404, b'{"detail":"Browser session expired"}'
        try:
            code, body = await _dsh()._terminal_http(target, method, path, terminal_id, payload=payload)
        except aiohttp.ClientConnectorError:
            if not target.direct:
                raise
        else:
            if not target.direct or code not in {401, 403}:
                return code, body
        if closing or switching:
            target = await _dsh()._resolve_terminal_target(
                request, user, context_id=context.terminal_context_id, existing_only=True, force_refresh=True,
            )
            if switching and not target.direct:
                return 404, b'{"detail":"Browser session expired"}'
        else:
            target = await _dsh()._refresh_workspace_read_route(request, user, context, target)
        return await _dsh()._terminal_http(target, method, path, terminal_id, payload=payload)
    except _WorkspaceExecutorIdle:
        if switching:
            return 404, b'{"detail":"Browser session expired"}'
        return 200, b'{"status":"closed"}'
    except (aiohttp.ClientError, asyncio.TimeoutError) as error:
        raise HTTPException(503, "Browser session is temporarily unavailable") from error


async def _tool_request(request: Request, user, chat_id: str, path: str, *,
                        query: dict | None = None, payload: dict | None = None):
    context = await _context(request, user, chat_id)
    dsh = _dsh()
    try:
        for refresh in (False, True):
            target = await dsh._resolve_terminal_target(
                request, user, context_id=context.terminal_context_id,
                existing_only=True, force_refresh=refresh,
            )
            if not target.direct:
                raise HTTPException(404, "No Chrome Browser tab is visible in this chat")
            try:
                code, body = await dsh._terminal_http(
                    target, "POST" if payload is not None else "GET", f"browser/isolated/{path}", _terminal_id(user, context),
                    payload=payload, query=query, max_response_bytes=512 * 1024,
                    timeout_seconds=2 if path == "tabs" else 15,
                )
                if code not in {401, 403} or refresh:
                    break
            except aiohttp.ClientConnectorError:
                if refresh:
                    raise
        value = dsh._terminal_json_object(body)
        if code >= 400 or value is None:
            detail = (value or {}).get("detail")
            if isinstance(detail, dict) and "completed_actions" in detail:
                return detail
            raise HTTPException(code if code >= 400 else 502,
                                detail if isinstance(detail, str) else "Chrome Browser is unavailable")
        return value
    except _WorkspaceExecutorIdle as error:
        raise HTTPException(404, "No Chrome Browser tab is visible in this chat") from error
    except (aiohttp.ClientError, asyncio.TimeoutError) as error:
        raise HTTPException(503, "Chrome Browser is temporarily unavailable. Inspect the page before retrying.") from error


async def visible_chrome_browser(request: Request, user, chat_id: str) -> bool:
    state = getattr(getattr(request, "app", None), "state", None)
    viewers = getattr(state, "dsh_chrome_viewers", None)
    if not viewers or (str(user.id), chat_id) not in viewers:
        return False
    try:
        return bool((await _tool_request(request, user, chat_id, "tabs")).get("tabs"))
    except HTTPException:
        return False


async def execute_browser_tool(request: Request, user, chat_id: str, name: str, arguments: dict):
    try:
        if name == "browser_tabs" and not arguments:
            return await _tool_request(request, user, chat_id, "tabs")
        if name == "browser_snapshot":
            values = BrowserToolTab.model_validate(arguments).model_dump(exclude_none=True)
            return await _tool_request(request, user, chat_id, "snapshot", query=values)
        if name == "browser_action":
            values = BrowserToolActions.model_validate(arguments, strict=True)
            for item in values.actions:
                if item.action in {"click", "type"} and item.ref is None:
                    raise HTTPException(400, "Use an element ref from browser_snapshot")
                if item.action == "navigate":
                    if not item.url:
                        raise HTTPException(400, "Navigate requires a public HTTP(S) URL")
                    target = urlsplit(item.url)
                    if target.scheme not in {"http", "https"} or not target.hostname or target.username or target.password:
                        raise HTTPException(400, "Navigate requires a public HTTP(S) URL")
            return await _tool_request(request, user, chat_id, "action", payload=values.model_dump(exclude_none=True))
    except ValueError as error:
        raise HTTPException(400, "Invalid Browser tool arguments") from error
    raise HTTPException(400, "Invalid Browser tool arguments")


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
    chrome_stream = request.url.path.endswith("/stream") and request.scope["type"] == "websocket"
    if chrome_stream != (decoded.get("browser_mode") == "chrome"):
        raise HTTPException(404, "Browser session expired")
    app = request.scope.get("app")
    if not await is_valid_token(decoded, getattr(getattr(app, "state", None), "redis", None)):
        raise HTTPException(404, "Browser session expired")
    from open_webui.models.users import Users
    user = await asyncio.to_thread(Users.get_user_by_id, decoded["user"])
    if user is None or user.role not in {"user", "admin"}:
        raise HTTPException(404, "Browser session expired")
    return user


def _session_view(request: Request, user, chat_id: str, value: dict, url: str) -> dict:
    sid, token = value["id"], value["token"]
    if not isinstance(sid, str) or not isinstance(token, str):
        raise TypeError("Invalid Browser session identifiers")
    mode = "chrome" if value.get("mode") == "chrome" else "proxy"
    if value.get("isolated") is not True:
        if mode == "chrome":
            raise TypeError("Browser session is not isolated")
        value["chrome_available"] = False
    capability = create_token({
        "user": str(user.id), "browser_chat_id": chat_id,
        "browser_session_id": sid, "browser_mode": mode,
    }, expires_delta=timedelta(days=1))
    value["viewPath"] = (f"{_view_prefix(request, sid, f'{capability}~{token}')}/stream" if mode == "chrome" else
                         _view_path(request, chat_id, sid, capability, token, str(value.get("url") or url)))
    del value["token"]
    return value


@router.post("/sessions")
async def create_session(request: Request, chat_id: str, user=Depends(get_verified_user)) -> dict:
    context = await _context(request, user, chat_id)
    try:
        payload = await request.json()
    except ValueError as error:
        raise HTTPException(400, "Invalid Browser session request") from error
    if not isinstance(payload, dict) or set(payload) - {"url"} or not isinstance(payload.get("url", ""), str):
        raise HTTPException(400, "Invalid Browser session request")
    payload["isolated"] = True
    code, body = await _session_request(request, user, context, "POST", "browser/sessions", payload=payload)
    if code >= 400:
        return Response(body, status_code=code, media_type="application/json")
    pending = None
    try:
        value = json.loads(body)
        sid = value["id"]
        if not re.fullmatch(r"[a-f0-9]{32}", sid):
            raise ValueError("Invalid Browser session")
        pending = sid
        # Existing executors need a second request to start Chrome on the same tab.
        if value.get("mode") == "proxy" and value.get("isolated") is True:
            code, body = await _session_request(
                request, user, context, "PATCH", f"browser/isolated/sessions/{sid}",
                payload={"mode": "chrome", "isolated": True},
            )
            if code >= 400:
                return Response(body, status_code=code, media_type="application/json")
            value = json.loads(body)
        if value["id"] != sid or value.get("mode") != "chrome":
            raise ValueError("Invalid Chrome session")
        view = _session_view(request, user, chat_id, value, payload.get("url", ""))
        pending = None
        return view
    except (ValueError, KeyError, TypeError) as error:
        raise HTTPException(502, "Invalid Browser session response") from error
    finally:
        if pending is not None:
            with suppress(HTTPException):
                await _session_request(request, user, context, "DELETE", f"browser/sessions/{pending}")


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
    if not isinstance(payload, dict) or set(payload) - {"url", "title", "active", "mode"}:
        raise HTTPException(400, "Invalid Browser session request")
    prefix = "browser/sessions"
    if "mode" in payload:
        if not re.fullmatch(r"[a-f0-9]{32}", sid):
            raise HTTPException(404, "Browser session expired")
        if payload["mode"] not in ("proxy", "chrome"):
            raise HTTPException(400, "Invalid Browser mode")
        payload["isolated"] = True
        prefix = "browser/isolated/sessions"
    code, body = await _session_request(request, user, context, "PATCH", f"{prefix}/{sid}", payload=payload)
    if code < 400:
        try:
            value = _session_view(request, user, chat_id, json.loads(body), payload.get("url", ""))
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


@router.websocket("/view/{sid}/{token}/stream")
async def websocket_chrome(websocket: WebSocket, chat_id: str, sid: str, token: str) -> None:
    await _websocket_view(websocket, chat_id, sid, token, "stream")


@router.websocket("/view/{sid}/{token}/ws")
async def websocket_view(websocket: WebSocket, chat_id: str, sid: str, token: str) -> None:
    await _websocket_view(websocket, chat_id, sid, token, "ws")


async def _websocket_view(websocket: WebSocket, chat_id: str, sid: str, token: str, endpoint: str) -> None:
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
        if endpoint == "stream" and not target.direct:
            raise HTTPException(404, "Browser session expired")
        url = _dsh()._upstream_url(target, f"browser/view/{sid}/{executor_token}/{endpoint}", "")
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
    viewers = None
    key = (str(user.id), chat_id)
    try:
        await websocket.accept()
        if endpoint == "stream":
            # Prompt dispatch shares this app with its authenticated Chrome
            # relay. The live connection avoids lookup work in other chats.
            state = websocket.app.state
            viewers = getattr(state, "dsh_chrome_viewers", None)
            if viewers is None:
                viewers = state.dsh_chrome_viewers = {}
            viewers.setdefault(key, set()).add(websocket)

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
        if viewers is not None and key in viewers:
            viewers[key].discard(websocket)
            if not viewers[key]:
                del viewers[key]
        await upstream.close()
        with suppress(RuntimeError):
            await websocket.close()

