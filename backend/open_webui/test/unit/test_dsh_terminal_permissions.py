import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from open_webui.routers import dsh_web


@pytest.mark.asyncio
@pytest.mark.parametrize("owner", ["ours", "other", "unavailable"])
async def test_lost_lock_reply_preserves_ownership(monkeypatch, owner):
    redis = SimpleNamespace(set=AsyncMock(side_effect=dsh_web.RedisTimeoutError()), eval=AsyncMock())
    async def stored_token(_key):
        if owner == "unavailable":
            raise dsh_web.RedisConnectionError()
        return redis.set.await_args.args[1].encode() if owner == "ours" else b"other"
    redis.get = AsyncMock(side_effect=stored_token)
    monkeypatch.setattr(dsh_web, "_TERMINAL_LOCK_WAIT_SECONDS", 0)
    if owner == "ours":
        async with dsh_web._terminal_distributed_lock(redis, "onlyoffice:test"):
            redis.eval.assert_not_awaited()
        redis.eval.assert_awaited_once()
        assert redis.eval.await_args.args[-1] == redis.set.await_args.args[1]
    else:
        with pytest.raises(HTTPException) as failed:
            async with dsh_web._terminal_distributed_lock(redis, "onlyoffice:test"):
                pytest.fail("acquired another owner's or unavailable lock")
        assert failed.value.status_code == 503
        redis.eval.assert_not_awaited()


def context():
    return dsh_web.DshChatContext(
        chat_id="permission-chat",
        chat={},
        session={
            "id": "permission-session",
            "user_id": "permission-user",
            "harness_session_id": "permission-native-session",
            "context_state": {},
        },
    )


def envelope(mode):
    return {
        "type": "client-request",
        "rpcId": "permission-command",
        "method": "commands/execute",
        "payload": {
            "sessionId": "permission-native-session",
            "args": {"line": f"/permission {mode}", "images": []},
        },
    }


@pytest.mark.parametrize("mode", ["read-only", "workspace-write", "danger-full-access"])
def test_terminal_reads_session_permission_projection(monkeypatch, mode):
    target = object()
    resolve = AsyncMock(return_value=target)
    rpc = AsyncMock(return_value={"asOfSeq": 3, "values": {"permissions": {"currentValue": mode}}})
    monkeypatch.setattr(dsh_web, "_resolve_target", resolve)
    monkeypatch.setattr(dsh_web, "_target_rpc", rpc)
    result = asyncio.run(dsh_web._terminal_sandbox_mode(
        SimpleNamespace(), SimpleNamespace(id="permission-user"), context()
    ))
    assert result == mode
    assert rpc.call_args.args == (
        target, "session.projections", {"sessionId": "permission-native-session"}
    )


@pytest.mark.parametrize("mode", ["read-only", "workspace-write", "danger-full-access"])
def test_blank_terminal_does_not_create_harness_session(monkeypatch, mode):
    current = context()
    current.session["id"] = None
    resolve = AsyncMock(side_effect=AssertionError("A blank draft must not start DSH"))
    monkeypatch.setattr(dsh_web, "_resolve_target", resolve)
    assert asyncio.run(dsh_web._terminal_sandbox_mode(
        SimpleNamespace(), SimpleNamespace(id="permission-user", settings={"wangh": {"agent_modes": {"default_permission": mode}}}), current
    )) == mode
    resolve.assert_not_called()


def test_prepared_draft_terminal_uses_selected_permission(monkeypatch):
    current = context()
    current.session["id"] = None
    monkeypatch.setattr(dsh_web, "_draft_contexts", {
        ("permission-user", current.chat_id): {"native_harness_session_id": current.harness_session_id}
    })
    monkeypatch.setattr(dsh_web, "_resolve_target", AsyncMock(return_value=object()))
    monkeypatch.setattr(dsh_web, "_target_rpc", AsyncMock(return_value={
        "asOfSeq": 3, "values": {"permissions": {"currentValue": "read-only"}}
    }))
    assert asyncio.run(dsh_web._terminal_sandbox_mode(
        SimpleNamespace(), SimpleNamespace(id="permission-user"), current
    )) == "read-only"


def test_active_terminal_blocks_mode_change_without_starting_executor(monkeypatch):
    current = context()
    user = SimpleNamespace(id="permission-user")
    rpc = AsyncMock()
    monkeypatch.setattr(dsh_web, "_target_rpc", rpc)
    monkeypatch.setattr(dsh_web, "_terminal_sandbox_mode", AsyncMock(return_value="workspace-write"))
    provision = AsyncMock(side_effect=AssertionError("Permission selection must not start an Executor"))
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", provision)

    async def scenario():
        key = dsh_web._terminal_key(user.id, current.chat_id, current.workspace_root, 2)
        monkeypatch.setattr(dsh_web, "_terminal_leases", {key: "live-lease"})
        return await dsh_web._apply_terminal_permission_change(
            SimpleNamespace(), user, current, envelope("read-only")
        )

    response = asyncio.run(scenario())
    assert json.loads(response.body)["result"]["error"]["code"] == "command-error"
    rpc.assert_not_called()
    provision.assert_not_called()


def test_closed_terminal_allows_mode_change_without_history_or_executor(monkeypatch):
    target = object()
    rpc = AsyncMock(return_value={"commandId": "native-command"})
    monkeypatch.setattr(dsh_web, "_terminal_leases", {})
    monkeypatch.setattr(dsh_web, "_resolve_target", AsyncMock(return_value=target))
    monkeypatch.setattr(dsh_web, "_target_rpc", rpc)
    lookup = AsyncMock(side_effect=AssertionError("No active terminal needs a policy lookup"))
    monkeypatch.setattr(dsh_web, "_terminal_sandbox_mode", lookup)
    command = envelope("read-only")
    response = asyncio.run(dsh_web._apply_terminal_permission_change(
        SimpleNamespace(), SimpleNamespace(id="permission-user"), context(), command
    ))
    assert json.loads(response.body)["result"] == {"ok": True, "value": {"commandId": "native-command"}}
    rpc.assert_awaited_once_with(target, "commands/execute", command["payload"], rpc_id=command["rpcId"])
    lookup.assert_not_called()


def test_reopening_terminal_with_changed_mode_preserves_live_pty(monkeypatch):
    http = AsyncMock(return_value=(200, b'{"sandbox_mode":"danger-full-access"}'))
    monkeypatch.setattr(dsh_web, "_terminal_http", http)
    with pytest.raises(HTTPException) as caught:
        asyncio.run(dsh_web._terminal_is_reusable(object(), "terminal", "/workspace", "read-only"))
    assert caught.value.status_code == 409
    assert http.await_count == 1
    assert http.call_args.args[1] == "GET"


def test_failed_terminal_close_keeps_permission_lease(monkeypatch):
    current = context()
    user = SimpleNamespace(id="permission-user")
    request = SimpleNamespace(query_params={"lease": "live-lease"})
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", AsyncMock(return_value=current))
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", AsyncMock(return_value=object()))
    monkeypatch.setattr(dsh_web, "_terminal_http", AsyncMock(return_value=(503, b"unavailable")))

    async def scenario():
        key = dsh_web._terminal_key(user.id, current.chat_id, current.workspace_root)
        monkeypatch.setattr(dsh_web, "_terminal_leases", {key: "live-lease"})
        with pytest.raises(HTTPException, match="Could not close terminal"):
            await dsh_web.close_dsh_chat_terminal(request, current.chat_id, user)
        assert dsh_web._terminal_leases[key] == "live-lease"

    asyncio.run(scenario())


def test_shared_project_keeps_terminal_ownership_separate():
    first = dsh_web._terminal_session_id("user", "chat-a", "/workspace/project")
    second = dsh_web._terminal_session_id("user", "chat-b", "/workspace/project")
    assert first != second
    assert first == dsh_web._terminal_session_id("user", "chat-a", "/workspace/project")


@pytest.mark.parametrize("confirmed,close_fails", [(False, False), (True, False), (True, True)])
def test_permission_picker_waits_for_owned_browser_terminal_cleanup(monkeypatch, confirmed, close_fails):
    current = context()
    user = SimpleNamespace(id="permission-user")
    rpc = AsyncMock(return_value={"applied": True, "currentValue": "read-only"})
    delete = AsyncMock(side_effect=HTTPException(status_code=502) if close_fails else None)
    monkeypatch.setattr(dsh_web, "_target_rpc", rpc)
    monkeypatch.setattr(dsh_web, "_resolve_target", AsyncMock(return_value=object()))
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", AsyncMock(return_value=object()))
    monkeypatch.setattr(dsh_web, "_terminal_sandbox_mode", AsyncMock(return_value="workspace-write"))
    monkeypatch.setattr(dsh_web, "_active_dsh_run_for_context", lambda *_args: None)
    monkeypatch.setattr(dsh_web, "_delete_terminal", delete)

    async def scenario():
        key = dsh_web._terminal_key(user.id, current.chat_id, current.workspace_root)
        other = dsh_web._terminal_key(user.id, "another-chat", current.workspace_root)
        monkeypatch.setattr(dsh_web, "_terminal_leases", {key: "owned", other: "other"})
        response = await dsh_web._apply_terminal_permission_change(SimpleNamespace(), user, current, {
            "method": "session.setPermission", "rpcId": "select-permission",
            "payload": {"sessionId": current.harness_session_id, "preset": "read-only", "closeTerminals": confirmed},
        })
        assert dsh_web._terminal_leases[other] == "other"
        assert (key in dsh_web._terminal_leases) == (not confirmed or close_fails)
        return json.loads(response.body)["result"]

    result = asyncio.run(scenario())
    if not confirmed:
        assert result == {"ok": True, "value": {"applied": False, "currentValue": "workspace-write"}}
        delete.assert_not_called()
        rpc.assert_not_called()
    elif close_fails:
        assert result["error"]["code"] == "permission-change-failed"
        rpc.assert_not_called()
    else:
        assert result["value"]["applied"] is True
        delete.assert_awaited_once()
        rpc.assert_awaited_once()


def test_permission_rpc_cannot_address_another_conversation():
    response = dsh_web._validate_scoped_rpc_envelope(context(), {
        "type": "client-request", "method": "session.setPermission", "rpcId": "foreign",
        "payload": {"sessionId": "another-session", "preset": "read-only"},
    }, SimpleNamespace(id="permission-user"))
    assert response is not None
    assert json.loads(response.body)["result"]["ok"] is False
