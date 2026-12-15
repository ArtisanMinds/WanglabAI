"""Shared DSH presentation over owner-scoped or administrator read-only transports."""

import asyncio
import json
from types import SimpleNamespace
from urllib.parse import quote

import aiohttp
from fastapi import HTTPException, Request, Response, WebSocket, WebSocketDisconnect

from open_webui.models.agents import Agents
from open_webui.models.chats import Chats
from open_webui.models.users import Users
from open_webui.routers import dsh_web
from open_webui.utils.dsh_scope_wire import OFFICE_PREVIEW_METHODS, ScopedStreams, internal_request, scoped_access_baseline, session_address_allowed


_READ_METHODS = frozenset({
    "host.describe", "session.list", "session.history", "session.attachment",
    "workspace.list", "agentPreset.list", "settings.describe", "subagent.list", "subagent.history",
    "host.listDirectory", "host.readFile",
})
_EVENT_PATHS = frozenset({"api/events.mux", "api/events.host"})
_REMOTE_READ_METHODS = frozenset({
    "session/list", "session/history", "session/page", "session/projections",
    "session/attachment", "session/modelCatalog", "session/toolCatalog", "skills/list",
    "agentPresets/list", "permissionPresets/catalog", "settings/describe", "commands/list",
    "workspaceFiles/list", "workspaceFiles/read", "workspaceFiles/readBytes", "workspaceFiles/stat",
    *OFFICE_PREVIEW_METHODS,
})
_REMOTE_READ_STREAMS = frozenset({
    "session/follow", "session/control", "workspace/follow", "remoteAccess/follow",
    "job/list", "workspaceFiles/changes", "$events",
})
_LOCAL_BOOTSTRAP = {
    "credentials.describe": {"credentials": {}},
    "dynamicCordisRunner/inventory": [],
    "dynamicCordisRunner/syncInspectManifest": None,
}
_INSPECTION_ACCESS_CHECK_INTERVAL_SECONDS = 30


def inspection_context(chat, session):
    """Supply a transient binding for legacy previews without importing or creating a session."""
    from open_webui.routers.chats import _is_dsh_native_chat

    if not getattr(session, "harness_session_id", None):
        if _is_dsh_native_chat(chat):
            raise HTTPException(409, "Conversation history binding is unavailable")
        session = SimpleNamespace(
            id=None, user_id=chat.user_id, project_id=getattr(chat, "project_id", None),
            harness_session_id=f"preview:{chat.id}", context_state={},
            model_id=dsh_web._chat_model_id(chat) or "history", agent_preset="chat",
            preview_only=True,
        )
    return dsh_web.DshChatContext(chat_id=chat.id, chat=chat, session=session)


def inspection_binding(context) -> dict:
    return {
        "root": context.workspace_root, "sessionId": context.harness_session_id,
        "chatId": context.chat_id, "chatPath": f"/c/{context.chat_id}", "folders": [],
        "projectId": getattr(context.session, "project_id", None), "locked": True,
        "modelId": getattr(context.session, "model_id", None) or dsh_web._chat_model_id(context.chat) or "history",
    }


def legacy_preview_history(chat, payload: dict) -> dict:
    # Reuse the production importer’s pure event projection; never invoke its
    # persistence, inline-image migration, or session.importHistory operations.
    from open_webui.routers.dsh_history import history_events

    try:
        saved = Chats.get_chat_by_id_and_user_id(chat.id, chat.user_id, max_payload_chars=8 * 1024 * 1024)
    except ValueError as error:
        raise HTTPException(413, "Conversation is too large to preview") from error
    if saved is None:
        raise HTTPException(404, "Conversation not found")
    events = history_events(saved, dsh_web._chat_model_id(chat) or "history")
    before = payload.get("beforeSeq", len(events))
    end = min(before, len(events))
    start, messages = end, 0
    while start > 0:
        start -= 1
        event = events[start]
        if event["type"] in {"user/message", "assistant/message"}:
            messages += 1
        if messages >= payload["maxMessages"] and event["type"] == "turn/start":
            break
    return {"events": [{"event": event} for event in events[start:end]], "hasMore": start > 0}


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


def _read_remote_envelope(path: str, value: object, context) -> dict:
    if (not isinstance(value, dict) or value.get("method") not in _REMOTE_READ_METHODS
            or path != f"api/{value.get('method')}"):
        raise HTTPException(403, "Conversation inspection is read-only")
    if value.get("type") != "client-request" or not isinstance(value.get("rpcId"), str) or not value["rpcId"]:
        raise HTTPException(400, "Invalid inspection request")
    try:
        envelope = internal_request(value)
    except (TypeError, ValueError) as error:
        raise HTTPException(400, "Invalid inspection request") from error
    payload, method = envelope["payload"], envelope["method"]
    exact = lambda item: item == context.harness_session_id
    if method in {"session.history", "session.page"}:
        if not session_address_allowed(payload.get("address"), exact):
            raise HTTPException(404, "Conversation not found")
    elif method in {"session.projections", "session.attachment", "tool.list", "skill.list"}:
        if not exact(payload.get("sessionId")):
            raise HTTPException(404, "Conversation not found")
    elif method == "commands/list":
        if not exact(payload["args"].get("agentId")):
            raise HTTPException(404, "Conversation not found")
    elif method.startswith("workspaceFiles.") or method == "officeToPdf.render":
        if not exact(payload.get("sessionId")):
            raise HTTPException(404, "Conversation not found")
    if method in {"session.history", "session.page"}:
        for key in ("beforeSeq", "maxMessages"):
            if key in payload and (type(payload[key]) is not int or payload[key] < 0):
                raise HTTPException(400, "Invalid history cursor")
        payload = {**payload, "maxMessages": min(50, max(1, payload.get("maxMessages", 50)))}
        window = payload.get("turnWindow")
        if isinstance(window, dict) and type(window.get("minMessages")) is int:
            payload["turnWindow"] = {**window, "minMessages": min(window["minMessages"], payload["maxMessages"])}
    return {**envelope, "payload": payload}


async def _inspection_remote_http(request, chat, admin, context, path, value):
    from open_webui.routers.chats import _conversation_history_target

    if getattr(context.session, "preview_only", False):
        raise HTTPException(409, "Legacy conversations use the saved message viewer")
    envelope = _read_remote_envelope(path, value, context)
    owner = admin if str(admin.id) == str(chat.user_id) else await asyncio.to_thread(Users.get_user_by_id, chat.user_id)
    if owner is None:
        raise HTTPException(404, "Conversation owner not found")
    method, rpc_id = envelope["method"], envelope["rpcId"]
    rejected = dsh_web._validate_scoped_rpc_envelope(
        context, envelope, owner,
        defer_file_scope=method.startswith("workspaceFiles.") or method == "officeToPdf.render",
    )
    if rejected is not None:
        return rejected
    if method == "session.list":
        result = {"items": [{
            "sessionId": context.harness_session_id, "updatedAt": chat.updated_at * 1000,
            "running": await asyncio.to_thread(Agents.has_active_run_for_chat, chat.id),
            "blank": False, "agentAvailable": False, "cwd": context.workspace_root,
            **({"agentPreset": context.session.agent_preset} if getattr(context.session, "agent_preset", None) else {}),
        }]}
    elif method == "settings.describe":
        result = {"namespaces": [], "writable": False, "hasDocument": False}
    elif method.startswith("workspaceFiles."):
        return await dsh_web._proxy_workspace_resource(request, owner, context, envelope)
    elif method.startswith("officeToPdf."):
        return await dsh_web._proxy_office_resource(request, owner, context, envelope)
    elif method in {"session.models", "agentPreset.list"}:
        # Keep the production catalog's account filtering and public mode names.
        if method == "agentPreset.list":
            local = dsh_web._local_agent_mode_rpc(owner, envelope)
            if local is not None:
                return local
        result = await _rpc(_conversation_history_target(chat, context.session), method, envelope["payload"], rpc_id)
        response = dsh_web._rpc_ok(rpc_id, result)
        if method == "session.models":
            return Response(dsh_web._project_llm_models_response(response.body, request, owner, context),
                media_type="application/json", headers={"Cache-Control": "private, no-store"})
    else:
        result = await _rpc(_conversation_history_target(chat, context.session), method, envelope["payload"], rpc_id)
    response = dsh_web._rpc_ok(rpc_id, result)
    response.headers["Cache-Control"] = "private, no-store"
    return response


async def inspection_http(
    request: Request, chat, session, admin, path: str, *, base_path: str | None = None,
) -> Response:
    from open_webui.routers.chats import _conversation_history_target

    context = inspection_context(chat, session)
    session = context.session
    legacy = getattr(session, "preview_only", False)
    if request.method == "GET" and path == "":
        target = _conversation_history_target(chat, session)
        client = await dsh_web._get_proxy_session()
        try:
            async with client.get(
                dsh_web._upstream_url(target, "", ""),
                headers={**target.headers, "Accept-Encoding": "identity"},
                auto_decompress=True,
                timeout=aiohttp.ClientTimeout(total=15), allow_redirects=False,
            ) as upstream:
                if upstream.status != 200 or not dsh_web._is_html(upstream.headers.get("content-type", "")):
                    raise HTTPException(503, "Conversation viewer is unavailable")
                html = await upstream.text()
        except (aiohttp.ClientError, asyncio.TimeoutError, UnicodeDecodeError, LookupError) as error:
            raise HTTPException(503, "Conversation viewer is unavailable") from error
        metadata = await asyncio.to_thread(dsh_web._embedded_model_metadata, request, admin, context)
        return Response(
            dsh_web.rewrite_dsh_html(
                html, base_path or f"/api/v1/chats/admin/{quote(chat.id, safe='')}/dsh",
                static_base_path=dsh_web.DSH_STATIC_BASE_PATH,
                session_id=context.harness_session_id,
                storage_namespace=f"wangh:inspection:{admin.id}",
                embedded=True, read_only=True, workspace_root=context.workspace_root,
                chat_title=chat.title,
                model_icon_url=metadata.get("icon_url"), model_identity=metadata.get("identity"),
                model_icon_urls=metadata.get("icon_urls"), model_icon_by_id=metadata.get("icon_by_id"),
                workspace=inspection_binding(context),
            ), media_type="text/html", headers={"Cache-Control": "private, no-store"},
        )
    if request.method == "GET" and path == "_wangh/billing":
        billing = None if legacy else await asyncio.to_thread(Agents.billing_summary, session.id, chat.user_id)
        return Response(json.dumps(billing), media_type="application/json", headers={"Cache-Control": "private, no-store"})
    if request.method == "GET" and dsh_web._is_static_resource_path(path, request.url.query):
        return await dsh_web._proxy_http(request, path, admin)
    if request.method == "GET" and path == "api/file" and not legacy:
        owner = admin if str(admin.id) == str(chat.user_id) else await asyncio.to_thread(Users.get_user_by_id, chat.user_id)
        if owner is None:
            raise HTTPException(404, "Conversation owner not found")
        return await dsh_web._scoped_workspace_media(request, owner, context)
    if request.method == "GET" and path == "_wangh/workspace/download":
        if legacy:
            raise HTTPException(404, "Workspace file not found")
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
    if isinstance(value, dict) and value.get("method") in _REMOTE_READ_METHODS:
        return await _inspection_remote_http(request, chat, admin, context, path, value)
    envelope = _read_envelope(path, value, context.harness_session_id)
    method, payload, rpc_id = envelope["method"], envelope["payload"], envelope["rpcId"]
    if method in _LOCAL_BOOTSTRAP:
        result = _LOCAL_BOOTSTRAP[method]
    elif method == "session.list":
        # Inspection already has the exact binding; no worker-wide catalog scan is needed.
        running = False if legacy else await asyncio.to_thread(Agents.has_active_run_for_chat, chat.id)
        result = {"items": [{
            "sessionId": context.harness_session_id, "updatedAt": chat.updated_at * 1000,
            "running": running, "blank": False, "cwd": context.workspace_root,
            **({"agentPreset": session.agent_preset} if getattr(session, "agent_preset", None) else {}),
        }]}
    elif method == "workspace.list":
        result = {"items": [], "archivedSessionIds": []}
    elif legacy and method == "session.history":
        result = await asyncio.to_thread(legacy_preview_history, chat, payload)
    elif legacy and method == "subagent.list":
        result = {"items": []}
    elif legacy and method in {"host.readFile", "host.listDirectory", "session.attachment", "subagent.history"}:
        raise HTTPException(404, "Conversation resource not found")
    elif method in {"host.readFile", "host.listDirectory"}:
        owner = await asyncio.to_thread(Users.get_user_by_id, chat.user_id)
        if owner is None:
            raise HTTPException(404, "Conversation owner not found")
        return await dsh_web._proxy_executor_host_rpc(request, owner, context, envelope)
    else:
        target = _conversation_history_target(chat, session)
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


class InspectionStreams(ScopedStreams):
    """Use the live Remote carrier, without claiming its interactive decisions."""

    def __init__(self, session_id: str, workspace_root: str):
        def access_snapshot():
            baseline = scoped_access_baseline([session_id], read_only=True)
            for grant in baseline["grants"]:
                grant["actions"] = [action for action in grant["actions"]
                                    if action in _REMOTE_READ_METHODS or action in _REMOTE_READ_STREAMS]
            return baseline

        super().__init__(lambda item: item == session_id, workspace_root, access_snapshot=access_snapshot)

    def admit(self, frame: object) -> bool:
        if not isinstance(frame, dict):
            return False
        if frame.get("type") != "open":
            return super().admit(frame)
        endpoint = frame.get("endpoint")
        if endpoint not in _REMOTE_READ_STREAMS:
            return False
        if endpoint not in {"session/follow", "job/list"}:
            return super().admit(frame)
        payload = frame.get("payload")
        args = payload.get("args") if isinstance(payload, dict) else None
        request = args.get("request") if isinstance(args, dict) else None
        if not isinstance(request, dict):
            return False
        if endpoint == "job/list":
            return set(request) == {"sessionId"} and super().admit(frame)
        limit = request.get("maxMessages", 50)
        if type(limit) is not int or not 1 <= limit <= 500 or not super().admit(frame):
            return False
        # The proxy forwards this frame. Read the journal without promoting a saved Session to live.
        request.pop("activate", None)
        return True

    def bypassed_waterfall(self, frame: object) -> dict | None:
        if (not isinstance(frame, dict) or frame.get("type") != "item"
                or self.streams.get(frame.get("streamId")) != "$events"):
            return None
        value = frame.get("value")
        if not isinstance(value, dict) or value.get("type") != "waterfall":
            return None
        client_id, event_id = self.event_streams.get(frame["streamId"]), value.get("eventId")
        if client_id is None or not isinstance(event_id, str) or not event_id:
            raise ValueError("Invalid inspection interaction correlation")
        return {"clientId": client_id, "eventId": event_id, "outcome": {"kind": "next"}}

    def filter(self, frame: object) -> dict | None:
        if isinstance(frame, dict) and isinstance(frame.get("value"), dict) and frame["value"].get("type") == "waterfall":
            return None
        result = super().filter(frame)
        if result is not None and self.streams.get(result["streamId"]) == "job/list":
            # The session panel always subscribes. Inspection shows saved history,
            # so omit the live roster, which can also contain Host-wide jobs.
            return {**result, "value": {"type": "rows", "jobs": []}}
        return result


async def inspection_events(
    websocket: WebSocket, target, session_id: str, path: str, *, context=None, user=None, authorize=None,
) -> None:
    if path == "api/remote.mux":
        if target is None or context is None or user is None or authorize is None:
            await websocket.close(code=4403, reason="Conversation inspection is read-only")
            return
        owner_id = str(dsh_web._chat_value(context.chat, "user_id", user.id))
        owner = user if str(user.id) == owner_id else await asyncio.to_thread(Users.get_user_by_id, owner_id)
        if owner is None:
            await websocket.close(code=4404, reason="Conversation owner not found")
            return

        async def check_access():
            while True:
                await asyncio.sleep(_INSPECTION_ACCESS_CHECK_INTERVAL_SECONDS)
                try:
                    chat, session = await asyncio.to_thread(authorize)
                    account = await asyncio.to_thread(Users.get_user_by_id, str(user.id))
                    if (account is None or (chat.user_id != str(user.id) and account.role != "admin")
                            or getattr(session, "harness_session_id", None) != session_id):
                        raise HTTPException(403, "Conversation access revoked")
                except HTTPException:
                    await websocket.close(code=4403, reason="Conversation access revoked")
                    return

        tasks = {
            asyncio.create_task(dsh_web._proxy_websocket(websocket, path, user, context=context,
                streams=InspectionStreams(session_id, context.workspace_root), target=target, workspace_user=owner)),
            asyncio.create_task(check_access()),
        }
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        return
    if path not in _EVENT_PATHS:
        await websocket.close(code=4403, reason="Conversation inspection is read-only")
        return
    if target is None:
        # Legacy history is immutable. Keep the same read-only client transport
        # without subscribing to, or materializing, a Worker session.
        await websocket.accept()
        message = await websocket.receive()
        if message["type"] != "websocket.disconnect":
            await websocket.close(code=1008, reason="Conversation inspection is read-only")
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
