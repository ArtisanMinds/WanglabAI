"""Named Typert arguments and multiplexed stream transport for the DSH V4 host."""
from __future__ import annotations

import asyncio
import json
import uuid
from contextlib import suppress
from typing import AsyncIterator


_METHODS = {
    "session.models": "session/modelCatalog",
    "tool.list": "session/toolCatalog",
    "tool.select": "session/selectTools",
    "skill.list": "skills/list",
    "skill.select": "session/selectSkills",
    "agentPreset.select": "agentPresets/select",
    "agentPreset.list": "agentPresets/list",
    "subagent.prompt": "subagents/prompt",
    "subagent.history": "session/history",
    "subagent.interrupt": "subagents/interruptByParent",
    **{f"goal.{name}": f"goals/{name}" for name in ("create", "edit", "pause", "resume", "complete", "clear", "get")},
}


def remote_request(method: str, payload: dict, rpc_id: str) -> dict:
    """Encode one internal WangH operation using the current host's named arguments."""
    endpoint = _METHODS.get(method, method.replace(".", "/"))
    if endpoint == "commands/execute":
        old = payload.get("args", payload)
        args = {
            "agentId": old.get("agentId", old.get("agent")),
            "line": old["line"],
            "submittedAttachments": old.get("submittedAttachments", old.get("images", [])),
        }
    elif endpoint == "commands/list":
        old = payload.get("args", payload)
        args = {"agentId": old.get("agentId", old.get("agent"))}
    elif endpoint == "agentPresets/select":
        args = {"agentId": payload["sessionId"], "agentPreset": payload["agentPreset"]}
    elif endpoint == "agentTeams/setEnabled":
        args = {"agentId": payload["sessionId"], "enabled": payload["enabled"]}
    elif endpoint in {"session/modelCatalog", "agentPresets/list"}:
        args = {}
    elif endpoint == "session/list":
        args = {"request": dict(payload)}
    elif endpoint == "session/history":
        request = dict(payload)
        if "childSessionId" in request:
            mode = request.pop("mode", "unknown")
            if mode not in {"one-shot", "continuable", "unknown"}:
                raise ValueError("Subagent history requires its durable invocation mode")
            request["address"] = {"kind": "subagent", "parentSessionId": request.pop("parentSessionId"), "childSessionId": request.pop("childSessionId"), "mode": mode}
        if "address" not in request:
            request["address"] = {"kind": "session", "sessionId": request.pop("sessionId")}
        args = {"request": request}
    elif endpoint in {"fileReferences/list", "sessionReferenceResolver/candidates"}:
        old = payload.get("args", payload)
        args = {"agentId": old.get("agentId", old.get("agent")), "query": old.get("query", "")}
    elif endpoint == "subagents/interruptByParent":
        args = dict(payload)
    elif endpoint in {"permissionPresets/catalog", "settings/describe"}:
        args = {}
    elif endpoint.startswith("goals/"):
        args = dict(payload)
        args["agentId"] = args.pop("sessionId")
    elif endpoint == "$events/result":
        return {"type": "client-request", "rpcId": rpc_id, "method": endpoint, "payload": payload}
    elif endpoint.startswith(("settings/", "credentials/")):
        args = dict(payload)
    elif "args" in payload:
        args = payload["args"]
    else:
        args = {"request": payload}
    return {"type": "client-request", "rpcId": rpc_id, "method": endpoint, "payload": {"args": args}}


class RemoteStreamFailure(RuntimeError):
    def __init__(self, endpoint: str, error: dict):
        self.endpoint = endpoint
        self.error = error
        super().__init__(str(error.get("message") or f"DSH {endpoint} stream failed"))


class GatewayMux:
    """Own one WebSocket and bounded logical streams for a single authorized run."""
    def __init__(self, session, url: str, headers: dict):
        self.session, self.url, self.headers = session, url, headers
        self.socket = None
        self.reader = None
        self.lock = asyncio.Lock()
        self.streams = {}
        self.closed = False

    async def _connect(self):
        async with self.lock:
            if self.closed:
                raise RuntimeError("DSH stream transport is closed")
            if self.socket is not None and not self.socket.closed:
                return self.socket
            if self.reader is not None:
                raise RuntimeError("DSH stream transport disconnected")
            self.socket = await self.session.ws_connect(
                self.url, headers=self.headers, heartbeat=25, autoping=True,
                autoclose=True, max_msg_size=64 * 1024 * 1024,
            )
            self.reader = asyncio.create_task(self._read())
            return self.socket

    async def _read(self):
        failure = RuntimeError("DSH stream transport disconnected")
        try:
            async for message in self.socket:
                # aiohttp's receive_json accepts the same text frames; decoding
                # here avoids importing aiohttp in pure protocol tests.
                if not isinstance(message.data, str):
                    continue
                frame = json.loads(message.data)
                if not isinstance(frame, dict) or frame.get("type") not in {"item", "error", "end"}:
                    raise RuntimeError("Invalid DSH stream frame")
                queue = self.streams.get(frame.get("streamId"))
                if queue is not None:
                    try:
                        queue.put_nowait(frame)
                    except asyncio.QueueFull:
                        while not queue.empty():
                            queue.get_nowait()
                        queue.put_nowait(RuntimeError("DSH stream consumer exceeded its bounded buffer"))
                        self.streams.pop(frame.get("streamId"), None)
                        if not self.socket.closed:
                            await self.socket.send_json({"type": "cancel", "streamId": frame["streamId"]})
        except asyncio.CancelledError:
            raise
        except Exception as error:
            failure = error
        finally:
            for queue in tuple(self.streams.values()):
                # Clear transient buffered items after carrier loss. Durable
                # events are recovered from the next official snapshot.
                while not queue.empty():
                    queue.get_nowait()
                queue.put_nowait(failure)

    async def open(self, endpoint: str, args: dict) -> AsyncIterator[dict]:
        socket = await self._connect()
        stream_id = uuid.uuid4().hex
        queue = asyncio.Queue(maxsize=128)
        self.streams[stream_id] = queue
        try:
            await socket.send_json({
                "type": "open", "streamId": stream_id, "endpoint": endpoint,
                "payload": {"args": args},
            })
            while True:
                frame = await queue.get()
                if isinstance(frame, BaseException):
                    raise frame
                if frame["type"] == "end":
                    return
                if frame["type"] == "error":
                    raise RemoteStreamFailure(endpoint, frame["error"])
                yield frame.get("value")
        finally:
            self.streams.pop(stream_id, None)
            if not socket.closed:
                with suppress(Exception):
                    await socket.send_json({"type": "cancel", "streamId": stream_id})

    async def close(self):
        self.closed = True
        if self.socket is not None:
            await self.socket.close()
        if self.reader is not None:
            self.reader.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await self.reader
