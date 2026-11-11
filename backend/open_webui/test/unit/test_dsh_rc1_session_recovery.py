"""Exercise the Python transport against an isolated RC1 contract simulator.

All messages are synthetic. This verifies BFF/runtime integration, not a
production browser or the native implementation itself.
"""

import asyncio
import copy
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest

from open_webui.routers import dsh_web
from open_webui.utils import harness_runtime
from test_harness_reasoning_contract import _provider_setup_executor


class Rc1Remote:
    def __init__(self, *, existing=True, blank=False):
        self.sessions = {}
        if existing:
            self.sessions["session-a"] = {
                "preset": "minimal", "live": False,
                "events": [] if blank else [{"seq": 1, "type": "user", "text": "Synthetic retained history"}],
            }
        self.calls = []
        self.opens = []
        self.locked = False
        self.wrong_create = False
        self.migration_required = False
        self.missing_preset_key = False
        self.invalid_values = False
        self.default_preset = "minimal"
        self.multiple_defaults = False
        self.projection_kind = "sequenced"

    async def rpc(self, request):
        envelope = await request.json()
        method, args = envelope["method"], envelope["payload"]["args"]
        payload = args.get("request", args)
        self.calls.append((method, copy.deepcopy(payload)))
        session_id = payload.get("sessionId") or payload.get("agentId")
        session = self.sessions.get(session_id)
        value = {}
        error = None
        if method == "session/projections":
            value = None if session is None else {
                "kind": "migration-required" if self.migration_required else self.projection_kind,
                "asOfSeq": len(session["events"]),
                "values": {} if self.migration_required else {"agentPreset": session["preset"]},
            }
            if value is not None and self.missing_preset_key:
                value["values"] = {}
            if value is not None and self.invalid_values:
                value["values"] = []
            if value is not None and self.projection_kind is None:
                value.pop("kind")
        elif method == "agentPresets/list":
            value = {"presets": [{"id": "minimal", "isDefault": self.default_preset == "minimal"},
                {"id": "standard", "isDefault": self.default_preset == "standard" or self.multiple_defaults}]}
        elif method == "session/list":
            value = {"items": [{"sessionId": identity} for identity in self.sessions]}
        elif method == "session/create":
            # RC1 creates another identity for an existing nonempty Session.
            created_id = "unexpected-new-id" if self.wrong_create or (session and session["events"]) else session_id
            self.sessions.setdefault(created_id, {"preset": payload.get("agentPreset", "minimal"), "events": [], "live": True})
            value = {"sessionId": created_id, "agentPreset": self.sessions[created_id]["preset"]}
        elif method == "agentPresets/select":
            if self.locked:
                error = {"code": "agent-preset/locked", "message": "Synthetic session is busy", "details": {}}
            else:
                session["preset"] = payload["agentPreset"]
                session["live"] = True
                value = session["preset"]
        elif method == "session/fork":
            child = copy.deepcopy(session)
            child["events"] = [event for event in child["events"] if event["seq"] <= payload["atSeq"]]
            self.sessions["fork-child"] = child
            value = {"sessionId": "fork-child"}
        elif method in {"session/bindModel", "session/selectModel"}:
            assert session is not None
            session["live"] = True
            value = {"selected": payload}
        elif method == "session/history":
            session = self.sessions[payload["address"]["sessionId"]]
            value = {"events": [{"type": "event", "event": event} for event in session["events"]], "hasMore": False}
        else:
            assert method in {"credentials/set", "settings/mutate"}, method
        result = {"ok": False, "error": error} if error else {"ok": True, "value": value}
        return web.json_response({"type": "server-response", "rpcId": envelope["rpcId"], "result": result})

    async def mux(self, request):
        socket = web.WebSocketResponse()
        await socket.prepare(request)
        async for message in socket:
            frame = json.loads(message.data)
            if frame["type"] != "open":
                continue
            self.opens.append(frame)
            if frame["endpoint"] == "session/follow":
                args = frame["payload"]["args"]["request"]
                session_id = args["address"]["sessionId"]
                session = self.sessions[session_id]
                assert args["activate"] is True
                value = {"kind": "snapshot", "header": {"id": session_id},
                    "projections": {"asOfSeq": len(session["events"]), "values": {"agentPreset": session["preset"]}},
                    "events": [{"type": "event", "event": event} for event in session["events"]]}
            else:
                assert frame["endpoint"] == "session/control"
                value = {"kind": "snapshot", "revision": 1}
            await socket.send_json({"type": "item", "streamId": frame["streamId"], "value": value})
        return socket


async def remote_server(remote):
    app = web.Application()
    app.router.add_get("/agent/api/remote.mux", remote.mux)
    app.router.add_post("/agent/api/{method:.*}", remote.rpc)
    server = TestServer(app)
    await server.start_server()
    return server


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["nonempty", "blank", "new", "draft-send", "missing-old", "wrong-create", "preset-switch", "preset-locked", "fork", "migration-hint",
    "null-preset", "null-preset-switch", "null-preset-locked-same-default", "missing-preset-key", "invalid-preset", "invalid-values", "no-default", "multiple-defaults", "unknown-kind", "missing-kind"])
async def test_runtime_recovers_rc1_identity_before_binding_and_history(monkeypatch, case):
    remote = Rc1Remote(existing=case not in {"new", "draft-send", "missing-old", "wrong-create"}, blank=case == "blank")
    remote.wrong_create = case == "wrong-create"
    remote.locked = case == "preset-locked"
    remote.migration_required = case == "migration-hint"
    if case.startswith("null-preset") or case in {"no-default", "multiple-defaults"}:
        remote.sessions["session-a"]["preset"] = None
    if case == "invalid-preset":
        remote.sessions["session-a"]["preset"] = 7
    remote.missing_preset_key = case == "missing-preset-key"
    remote.invalid_values = case == "invalid-values"
    if case == "no-default":
        remote.default_preset = None
    remote.multiple_defaults = case == "multiple-defaults"
    remote.locked = remote.locked or case == "null-preset-locked-same-default"
    if case == "unknown-kind":
        remote.projection_kind = "unknown"
    elif case == "missing-kind":
        remote.projection_kind = None
    server = await remote_server(remote)
    async with aiohttp.ClientSession() as http:
        client = harness_runtime.HarnessClient(str(server.make_url("")).rstrip("/"), {})
        client.session = http
        executor = _provider_setup_executor(client)
        executor.run.lease_owner, executor.run.lease_generation = None, 0
        mode = "new" if case in {"new", "wrong-create"} else "fork" if case == "fork" else "continue"
        executor.run.config = {"agent_preset": "standard" if case.startswith("preset-") or case == "null-preset-switch" else "minimal", "cwd": "/workspace",
            "harness_session": {"mode": mode, "session_id": "session-a", "source_session_id": "session-a", "at_seq": 1}}
        executor.metadata = {"dsh_unmaterialized_draft": case == "draft-send"}
        executor.projections, executor.projection_seqs, executor.projection_baseline = {}, {}, {}
        monkeypatch.setattr(harness_runtime.Users, "get_user_by_id", lambda _: executor.user)
        stored_presets = []

        def store(*_args, **kwargs):
            stored_presets.append(kwargs["agent_preset"])
            return object()

        monkeypatch.setattr(harness_runtime.Agents, "set_session_agent_preset", store)

        def bind(_run_id, session_id, **_kwargs):
            executor.run.harness_session_id = session_id
            return executor.run

        monkeypatch.setattr(harness_runtime.Agents, "bind_harness_session", bind)
        try:
            if case in {"missing-old", "wrong-create", "migration-hint", "missing-preset-key", "invalid-preset", "invalid-values", "no-default", "multiple-defaults", "unknown-kind", "missing-kind"}:
                with pytest.raises(harness_runtime.HarnessRuntimeError):
                    await executor._prepare_harness_session()
            elif case == "preset-locked":
                with pytest.raises(harness_runtime.HarnessRpcError, match="agent-preset/locked"):
                    await executor._prepare_harness_session()
            else:
                await executor._prepare_harness_session()
                await executor._configure_provider("synthetic-offline-token")
                session_id = executor.run.harness_session_id
                assert session_id == ("fork-child" if case == "fork" else "session-a")
                assert remote.sessions[session_id]["live"] is True
                events, has_more = await executor._history_page()
                assert events == remote.sessions[session_id]["events"]
                assert has_more is False
                client.follow_address = {"kind": "session", "sessionId": session_id}
                follow, control = client.frames("mux"), client.frames("control")
                snapshot = await asyncio.wait_for(anext(follow), 2)
                assert snapshot["header"]["id"] == session_id
                assert [entry["event"] for entry in snapshot["events"]] == events
                assert (await asyncio.wait_for(anext(control), 2))["kind"] == "snapshot"
                await follow.aclose()
                await control.aclose()
            creates = [payload for method, payload in remote.calls if method == "session/create"]
            assert len(creates) == (1 if case in {"new", "draft-send", "wrong-create"} else 0)
            assert "unexpected-new-id" not in remote.sessions or case == "wrong-create"
            assert not any(method == "session/prompt" for method, _ in remote.calls)
            defaults = [payload for method, payload in remote.calls if method == "agentPresets/list"]
            assert len(defaults) == (1 if case.startswith("null-preset") or case in {"no-default", "multiple-defaults"} else 0)
            if case in {"null-preset", "null-preset-locked-same-default"}:
                assert not stored_presets
                assert executor._session_ready is False
                assert remote.sessions["session-a"]["preset"] is None
                assert not any(method == "agentPresets/select" for method, _ in remote.calls)
            if case == "null-preset-switch":
                assert stored_presets == ["standard"]
        finally:
            await client.__aexit__(None, None, None)
    await server.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["old", "recovered-create", "draft-send", "missing-old", "null-preset", "null-draft-defaults", "missing-preset-key"])
async def test_bff_scoped_create_keeps_rc1_history_identity(monkeypatch, case):
    remote = Rc1Remote(existing=case not in {"draft-send", "missing-old"})
    if case == "recovered-create":
        remote.sessions["session-a"]["preset"] = "standard"
    if case in {"null-preset", "null-draft-defaults"}:
        remote.sessions["session-a"]["preset"] = None
    remote.missing_preset_key = case == "missing-preset-key"
    server = await remote_server(remote)
    user = SimpleNamespace(id="user-a", settings={}, role="user")
    draft = {"harness_session_id": "session-a", "model_id": "managed-gpt"}
    ephemeral = case in {"recovered-create", "draft-send", "null-draft-defaults"}
    if case == "null-draft-defaults":
        user.settings = {"wangh": {"agent_modes": {"capability_defaults": {"minimal": {"fetch": True}}}}}
    monkeypatch.setattr(dsh_web, "_draft_contexts", {(user.id, "chat-a"): draft} if ephemeral else {})
    catalog = {"managed-gpt": {"id": "managed-gpt", "api_type": "responses"}}
    monkeypatch.setattr(dsh_web, "_managed_model_catalog", lambda *_: catalog)
    monkeypatch.setattr(dsh_web, "_authorized_model_catalog", lambda *_: catalog)
    context = dsh_web.DshChatContext(chat_id="chat-a", chat=SimpleNamespace(user_id=user.id, chat={}),
        session=SimpleNamespace(id=None if ephemeral else "agent-session-a", model_id="managed-gpt",
            harness_session_id="session-a", context_state={"agent_preset": "minimal"}))
    target = dsh_web.DshProxyTarget(base_url=str(server.make_url("/agent")), headers={}, connection={}, policy_id="default", context_id="default", direct=False)
    monkeypatch.setattr(dsh_web, "_resolve_target", AsyncMock(return_value=target))
    monkeypatch.setattr(dsh_web, "_ensure_model_catalog", AsyncMock(return_value=target))
    create_request = {"agentPreset": "standard"} if case in {"null-preset", "null-draft-defaults"} else {}
    body = json.dumps({"type": "client-request", "rpcId": "bff-create", "method": "session/create", "payload": {"args": {"request": create_request}}}).encode()
    request = SimpleNamespace(method="POST", headers={}, url=SimpleNamespace(query=""), body=AsyncMock(return_value=body))
    async with aiohttp.ClientSession() as http:
        monkeypatch.setattr(dsh_web, "_get_proxy_session", AsyncMock(return_value=http))
        try:
            response = await dsh_web._proxy_http_impl(request, "api/session/create", user, context=context, recovered_create=case == "recovered-create")
            result = json.loads(response.body)["result"]
            assert result["ok"] is (case not in {"missing-old", "missing-preset-key"})
            if result["ok"]:
                assert result["value"]["sessionId"] == "session-a"
                assert remote.sessions["session-a"]["live"] is True
                history = await dsh_web._target_rpc(target, "session.history", {"sessionId": "session-a"}, rpc_id="bff-history")
                assert [entry["event"] for entry in history["events"]] == remote.sessions["session-a"]["events"]
            assert len([1 for method, _ in remote.calls if method == "session/create"]) == (1 if case == "draft-send" else 0)
            assert "unexpected-new-id" not in remote.sessions
            if case in {"null-preset", "null-draft-defaults"}:
                assert result["value"]["agentPreset"] == "minimal"
                assert remote.sessions["session-a"]["preset"] is None
                assert not any(method == "agentPresets/select" for method, _ in remote.calls)
                assert "agent_mode" not in draft
                assert "agent_preset" not in draft
                assert context.session.context_state == {"agent_preset": "minimal"}
        finally:
            await server.close()
