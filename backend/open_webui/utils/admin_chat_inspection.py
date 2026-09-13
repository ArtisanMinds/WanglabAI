"""Native DSH presentation with administrator-only, read-only transports."""

import asyncio
import json
from urllib.parse import quote

import aiohttp
from fastapi import HTTPException, Request, Response, WebSocket, WebSocketDisconnect

from open_webui.models.agents import Agents
from open_webui.models.users import Users
from open_webui.routers import dsh_web


_READ_METHODS = frozenset({
    "host.describe", "session.list", "session.history", "session.attachment",
    "workspace.list", "agentPreset.list", "settings.describe", "subagent.list", "subagent.history",
    "host.listDirectory", "host.readFile",
})
_EVENT_PATHS = frozenset({"api/events.mux", "api/events.host"})
_LOCAL_BOOTSTRAP = {
    "credentials.describe": {"credentials": {}},
    "dynamicCordisRunner/inventory": [],
    "dynamicCordisRunner/syncInspectManifest": None,
}


def _read_envelope(path: str, value: object, session_id: str) -> dict:
    if not isinstance(value, dict):
        raise HTTPException(400, "Invalid inspection request")
    method, payload = value.get("method"), value.get("payload")
    if (not isinstance(method, str) or method not in _READ_METHODS | _LOCAL_BOOTSTRAP.keys()
            or path != f"api/{method}"):
        raise HTTPException(403, "Conversation inspection is read-only")
    if value.get("type") != "client-request" or not isinstance(value.get("rpcId"), str):
        raise HTTPException(400, "Invalid inspection request")
    if method in _LOCAL_BOOTSTRAP:
        # Keep plugin bootstrap local: inspection never publishes capabilities to the Worker.
        if not isinstance(payload, (dict, list)):
            raise HTTPException(400, "Invalid inspection request")
        return value
    if not isinstance(payload, dict):
        raise HTTPException(400, "Invalid inspection request")
    if method in {"session.history", "session.attachment", "host.readFile"}:
        if payload.get("sessionId") != session_id:
            raise HTTPException(404, "Conversation not found")
    elif "sessionId" in payload and payload["sessionId"] != session_id:
        raise HTTPException(404, "Conversation not found")
    if method.startswith("subagent.") and payload.get("parentSessionId") != session_id:
        raise HTTPException(404, "Conversation not found")
    if method in {"session.history", "subagent.history"}:
        for key in ("beforeSeq", "maxMessages"):
            if key in payload and (type(payload[key]) is not int or payload[key] < 0):
                raise HTTPException(400, "Invalid history cursor")
        payload = {**payload, "maxMessages": min(50, max(1, payload.get("maxMessages", 50)))}
    return {**value, "payload": payload}


async def _rpc(target, method: str, payload: dict, rpc_id: str) -> dict:
    try:
        return await dsh_web._target_rpc(target, method, payload, rpc_id=rpc_id)
    except (aiohttp.ClientError, asyncio.TimeoutError, RuntimeError) as error:
        raise HTTPException(503, "Conversation history is unavailable") from error


async def inspection_http(request: Request, chat, session, admin, path: str) -> Response:
    from open_webui.routers.chats import _conversation_history_target

    target = _conversation_history_target(chat, session)
    context = dsh_web.DshChatContext(chat_id=chat.id, chat=chat, session=session)
    if request.method == "GET" and path == "":
        client = await dsh_web._get_proxy_session()
        try:
            async with client.get(
                dsh_web._upstream_url(target, "", ""), headers=target.headers,
                timeout=aiohttp.ClientTimeout(total=15), allow_redirects=False,
            ) as upstream:
                if upstream.status != 200 or not dsh_web._is_html(upstream.headers.get("content-type", "")):
                    raise HTTPException(503, "Conversation viewer is unavailable")
                html = await upstream.text()
        except (aiohttp.ClientError, asyncio.TimeoutError) as error:
            raise HTTPException(503, "Conversation viewer is unavailable") from error
        metadata = await asyncio.to_thread(dsh_web._embedded_model_metadata, request, admin, context)
        return Response(
            dsh_web.rewrite_dsh_html(
                html, f"/api/v1/chats/admin/{quote(chat.id, safe='')}/dsh",
                static_base_path=dsh_web.DSH_STATIC_BASE_PATH,
                session_id=context.harness_session_id,
                storage_namespace=f"wangh:inspection:{admin.id}:{chat.id}",
                embedded=True, read_only=True, workspace_root=context.workspace_root,
                chat_title=chat.title,
                model_icon_url=metadata.get("icon_url"), model_identity=metadata.get("identity"),
                model_icon_urls=metadata.get("icon_urls"), model_icon_by_id=metadata.get("icon_by_id"),
                workspace={
                    "root": context.workspace_root, "sessionId": context.harness_session_id,
                    "chatId": chat.id, "chatPath": f"/c/{chat.id}", "folders": [],
                    "projectId": getattr(session, "project_id", None), "locked": True,
                },
            ), media_type="text/html", headers={"Cache-Control": "private, no-store"},
        )
    if request.method == "GET" and path == "_wangh/billing":
        billing = await asyncio.to_thread(Agents.billing_summary, session.id, chat.user_id)
        return Response(json.dumps(billing), media_type="application/json", headers={"Cache-Control": "private, no-store"})
    if request.method == "GET" and path == "_wangh/workspace/download":
        owner = await asyncio.to_thread(Users.get_user_by_id, chat.user_id)
        if owner is None:
            raise HTTPException(404, "Conversation owner not found")
        return await dsh_web.download_dsh_chat_workspace_file(request, chat.id, owner)
    if request.method != "POST":
        raise HTTPException(403, "Conversation inspection is read-only")
    try:
        value = await request.json()
    except (ValueError, UnicodeDecodeError) as error:
        raise HTTPException(400, "Invalid inspection request") from error
    envelope = _read_envelope(path, value, context.harness_session_id)
    method, payload, rpc_id = envelope["method"], envelope["payload"], envelope["rpcId"]
    if method in _LOCAL_BOOTSTRAP:
        result = _LOCAL_BOOTSTRAP[method]
    elif method == "session.list":
        # Inspection already has the exact binding; no worker-wide catalog scan is needed.
        running = await asyncio.to_thread(Agents.has_active_run_for_chat, chat.id)
        result = {"items": [{
            "sessionId": context.harness_session_id, "updatedAt": chat.updated_at * 1000,
            "running": running, "blank": False, "cwd": context.workspace_root,
            **({"agentPreset": session.agent_preset} if getattr(session, "agent_preset", None) else {}),
        }]}
    elif method == "workspace.list":
        result = {"items": [], "archivedSessionIds": []}
    elif method in {"host.readFile", "host.listDirectory"}:
        owner = await asyncio.to_thread(Users.get_user_by_id, chat.user_id)
        if owner is None:
            raise HTTPException(404, "Conversation owner not found")
        return await dsh_web._proxy_executor_host_rpc(request, owner, context, envelope)
    else:
        result = await _rpc(target, method, payload, rpc_id)
        if method == "host.describe":
            result = {**result, "cwd": context.workspace_root, "home": context.workspace_root, "canOpenPath": False}
    response = dsh_web._rpc_ok(rpc_id, result)
    response.headers["Cache-Control"] = "private, no-store"
    return response


def inspection_event_allowed(text: str, session_id: str) -> bool:
    """Only frames explicitly addressed to the inspected session cross this socket."""
    try:
        envelope = json.loads(text)
    except (TypeError, ValueError):
        return False
    payload = envelope.get("payload") if isinstance(envelope, dict) else None
    return isinstance(payload, dict) and payload.get("sessionId") == session_id


async def inspection_events(websocket: WebSocket, target, session_id: str, path: str) -> None:
    if path not in _EVENT_PATHS:
        await websocket.close(code=4403, reason="Conversation inspection is read-only")
        return
    client = await dsh_web._get_proxy_session()
    url = dsh_web._upstream_url(target, path, "")
    try:
        upstream = await client.ws_connect(
            url, headers=target.headers, heartbeat=30, max_msg_size=0,
        )
    except (aiohttp.ClientError, asyncio.TimeoutError):
        await websocket.close(code=1013, reason="Conversation history is unavailable")
        return
    await websocket.accept()

    async def receive_only():
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                return
            # There are no browser-to-host messages on an inspection downlink.
            await websocket.close(code=1008, reason="Conversation inspection is read-only")
            return

    async def send_events():
        async for message in upstream:
            if message.type == aiohttp.WSMsgType.TEXT and inspection_event_allowed(message.data, session_id):
                await websocket.send_text(message.data)
            elif message.type in {aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR}:
                return

    tasks = {asyncio.create_task(receive_only()), asyncio.create_task(send_events())}
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await upstream.close()
        try:
            await websocket.close()
        except (RuntimeError, WebSocketDisconnect):
            pass
