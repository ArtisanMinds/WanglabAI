import asyncio
import os
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

os.environ.setdefault("ENABLE_DB_MIGRATIONS", "False")

from open_webui.routers import agent_runtime
from open_webui.utils import tools as tool_utils


def _form(**overrides):
    values = {
        "run_id": "run-1",
        "name": "lookup",
        "tool_id": "tool-1",
        "call_id": "call-1",
        "arguments": {"query": "status"},
    }
    values.update(overrides)
    return agent_runtime.ToolExecuteForm(**values)


def _request():
    return SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(TOOLS={}, MODELS={"model-1": {"id": "model-1"}})
        ),
        state=SimpleNamespace(),
        cookies={},
    )


def _run():
    return SimpleNamespace(
        id="run-1",
        session_id="agent-session-1",
        user_id="user-1",
        harness_session_id="harness-1",
        model_id="model-1",
        status="running",
    )


def _session():
    return SimpleNamespace(
        id="agent-session-1",
        user_id="user-1",
        harness_session_id="harness-1",
    )


def _user():
    return SimpleNamespace(id="user-1", model_dump=lambda: {"id": "user-1"})


def _payload(tool_ids=None):
    return {
        "version": 1,
        "form_data": {
            "model": "model-1",
            "messages": [{"role": "user", "content": "hello"}],
            "tool_ids": ["tool-1"] if tool_ids is None else tool_ids,
        },
        "metadata": {"session_id": "browser-session-1"},
    }


def _patch_runtime(*, tools):
    receipts = {}

    def get_receipt(_run_id, dedupe_key, **_kwargs):
        return receipts.get(dedupe_key)

    def append_receipt(_run_id, _event_type, data, **kwargs):
        event = SimpleNamespace(data=data)
        receipts[kwargs["dedupe_key"]] = event
        return event

    return (
        patch.object(agent_runtime, "verify_internal_runtime_token", return_value=True),
        patch.object(agent_runtime.Agents, "get_run", return_value=_run()),
        patch.object(agent_runtime.Agents, "get_session", return_value=_session()),
        patch.object(agent_runtime.Users, "get_user_by_id", return_value=_user()),
        patch.object(agent_runtime, "load_agent_run_payload", return_value=_payload()),
        patch.object(agent_runtime, "get_tools", new=AsyncMock(return_value=tools)),
        patch.object(
            agent_runtime, "create_token", return_value="delegated-user-token"
        ),
        patch.object(
            agent_runtime.Agents,
            "get_event_by_dedupe_key",
            side_effect=get_receipt,
        ),
        patch.object(agent_runtime.Agents, "append_event", side_effect=append_receipt),
    )


@pytest.fixture
def image_executor(monkeypatch):
    from open_webui.routers import agents

    receipts = {
        "tools:authorization": SimpleNamespace(data={
            "session_id": "harness-1", "tools": ["generate_image"],
        })
    }
    run = _run()
    execute = AsyncMock(return_value={
        "model": "gpt-image-2.6-flare",
        "content": "![Image](/api/v1/files/image-a/content)\n\n[Download](/api/v1/files/image-a/content?download=true)",
    })
    monkeypatch.setattr(agent_runtime, "verify_internal_runtime_token", lambda _: True)
    monkeypatch.setattr(agent_runtime.Agents, "get_run", lambda *_a, **_k: run)
    monkeypatch.setattr(agent_runtime.Agents, "get_session", lambda *_a, **_k: _session())
    monkeypatch.setattr(agent_runtime.Users, "get_user_by_id", lambda _: _user())
    monkeypatch.setattr(agent_runtime, "load_agent_run_payload", lambda _: _payload([]))
    monkeypatch.setattr(agent_runtime, "create_token", lambda *_a, **_k: "user-token")
    monkeypatch.setattr(agent_runtime.Agents, "get_event_by_dedupe_key", lambda _run, key, **_k: receipts.get(key))

    def append(_run, _type, data, **kwargs):
        event = SimpleNamespace(data=dict(data))
        receipts[kwargs["dedupe_key"]] = event
        return event

    monkeypatch.setattr(agent_runtime.Agents, "append_event", append)
    monkeypatch.setattr(agents, "execute_image_generation_tool", execute)
    return SimpleNamespace(receipts=receipts, run=run, execute=execute)


@pytest.mark.parametrize("authorization", [None, {"session_id": "other", "tools": ["generate_image"]}, {"session_id": "harness-1", "tools": []}])
def test_image_tool_requires_native_run_authorization(image_executor, authorization):
    image_executor.receipts["tools:authorization"] = SimpleNamespace(data=authorization)
    with pytest.raises(HTTPException) as denied:
        asyncio.run(agent_runtime.execute_harness_tool(
            _request(), _form(name="generate_image", tool_id="builtin:generate_image", arguments={"prompt": "A tree"}),
            authorization="Bearer runtime-token",
        ))
    assert denied.value.status_code == 403
    image_executor.execute.assert_not_awaited()


def test_image_tool_retry_reuses_image_and_download_without_a_second_generation(image_executor):
    form = _form(name="generate_image", tool_id="builtin:generate_image", arguments={"prompt": "A tree"})
    first = asyncio.run(agent_runtime.execute_harness_tool(_request(), form, authorization="Bearer runtime-token"))
    second = asyncio.run(agent_runtime.execute_harness_tool(_request(), form, authorization="Bearer runtime-token"))
    assert first == second
    assert "![Image]" in first["result"]["content"]
    assert "?download=true" in first["result"]["content"]
    image_executor.execute.assert_awaited_once()
    assert image_executor.run.model_id == "model-1"


def test_image_tool_returns_model_bytes_without_storing_them_in_the_receipt(image_executor, monkeypatch):
    from open_webui.routers import agents

    image_executor.execute.return_value = {
        "model": "gpt-image-2.6-flare", "content": "![Image](/api/v1/files/image-a/content)",
        "images": [{"id": "image-a", "url": "/api/v1/files/image-a/content"}],
    }
    reader = Mock(return_value=[{"id": "image-a", "media_type": "image/png", "data": "cG5n"}])
    monkeypatch.setattr(agents, "generated_image_data", reader)
    form = _form(name="generate_image", tool_id="builtin:generate_image", arguments={"prompt": "A tree"})
    first = asyncio.run(agent_runtime.execute_harness_tool(_request(), form, authorization="Bearer runtime-token"))
    second = asyncio.run(agent_runtime.execute_harness_tool(_request(), form, authorization="Bearer runtime-token"))
    assert first == second
    assert first["result"]["image_data"] == reader.return_value
    assert reader.call_count == 2
    receipt = image_executor.receipts["tool-executor:call-1:settled"].data
    assert "image_data" not in receipt["result"]
    image_executor.execute.assert_awaited_once()


@pytest.mark.parametrize("name", ["writing_read", "library_paper"])
def test_library_images_use_existing_tool_channel_and_recheck_replayed_reads(image_executor, monkeypatch, name):
    from open_webui.utils.library import tools, writing_tools

    request = _request()
    request.app.state.enable_library = True
    image_executor.receipts["tools:authorization"].data["tools"] = [name]
    result = {"path": "figures/plot.png", "revision": 1, "images": [{"id": "figures/plot.png"}]}
    execute = AsyncMock(return_value=result)
    module = writing_tools if name == "writing_read" else tools
    monkeypatch.setattr(module, "execute_writing_tool" if name == "writing_read" else "execute_library_tool", execute)
    reader = AsyncMock(return_value=[{"id": "figures/plot.png", "media_type": "image/png", "data": "cG5n"}])
    monkeypatch.setattr(module, "read_image_data", reader)
    form = _form(name=name, tool_id=f"builtin:{name}", arguments={"path": "figures/plot.png"} if name == "writing_read" else {"page": 1})
    first = asyncio.run(agent_runtime.execute_harness_tool(request, form, authorization="Bearer runtime-token"))
    second = asyncio.run(agent_runtime.execute_harness_tool(request, form, authorization="Bearer runtime-token"))
    assert first == second and first["result"]["image_data"] == reader.return_value
    assert reader.await_count == 2
    execute.assert_awaited_once()
    assert "image_data" not in image_executor.receipts["tool-executor:call-1:settled"].data["result"]
    reader.side_effect = HTTPException(404, "Writing figure not found")
    with pytest.raises(HTTPException) as denied:
        asyncio.run(agent_runtime.execute_harness_tool(request, form, authorization="Bearer runtime-token"))
    assert denied.value.status_code == 404


def test_image_tool_failure_reports_and_replays_its_reason(image_executor):
    image_executor.execute.side_effect = HTTPException(402, detail="Insufficient credit")
    form = _form(name="generate_image", tool_id="builtin:generate_image", arguments={"prompt": "A tree"})
    for _ in range(2):
        with pytest.raises(HTTPException) as failed:
            asyncio.run(agent_runtime.execute_harness_tool(_request(), form, authorization="Bearer runtime-token"))
        assert (failed.value.status_code, failed.value.detail) == (422, "Insufficient credit")
    image_executor.execute.assert_awaited_once()


def test_image_tool_does_not_resubmit_after_losing_an_inflight_result(image_executor):
    image_executor.receipts["tool-executor:call-1:started"] = SimpleNamespace(data={})
    with pytest.raises(HTTPException) as denied:
        asyncio.run(agent_runtime.execute_harness_tool(
            _request(), _form(name="generate_image", tool_id="builtin:generate_image", arguments={"prompt": "A tree"}),
            authorization="Bearer runtime-token",
        ))
    assert denied.value.status_code == 409
    image_executor.execute.assert_not_awaited()


def test_cancelled_run_cannot_start_a_paid_image_call(image_executor):
    image_executor.run.cancel_requested = True
    with pytest.raises(HTTPException) as denied:
        asyncio.run(agent_runtime.execute_harness_tool(
            _request(), _form(name="generate_image", tool_id="builtin:generate_image", arguments={"prompt": "A tree"}),
            authorization="Bearer runtime-token",
        ))
    assert denied.value.status_code == 409
    image_executor.execute.assert_not_awaited()


def test_tool_execute_form_is_strict_and_requires_capability_identity():
    with pytest.raises(ValidationError):
        _form(run_id=123)
    with pytest.raises(ValidationError):
        agent_runtime.ToolExecuteForm(
            run_id="run-1",
            name="lookup",
            tool_id="tool-1",
            arguments={},
        )
    with pytest.raises(ValidationError):
        _form(user_id="fabricated-user")


def test_browser_action_requires_the_run_grant_and_reuses_its_receipt(monkeypatch):
    from contextlib import ExitStack
    from open_webui.routers import dsh_browser

    user, run = _user(), _run()
    run.chat_id = "owned-chat"
    execute = AsyncMock(return_value={"snapshot": "Clicked"})
    monkeypatch.setattr(dsh_browser, "execute_browser_tool", execute)
    form = _form(name="browser_action", tool_id="builtin:browser_action",
                 arguments={"actions": [{"action": "click", "ref": "@e1"}]})
    with ExitStack() as stack:
        for context in _patch_runtime(tools={}):
            stack.enter_context(context)
        agent_runtime.Agents.get_run.return_value = run
        agent_runtime.Users.get_user_by_id.return_value = user
        args = (_request(), form)
        with pytest.raises(HTTPException) as denied:
            asyncio.run(agent_runtime.execute_harness_tool(*args, authorization="Bearer runtime-token"))
        assert denied.value.status_code == 403
        execute.assert_not_awaited()
        agent_runtime.Agents.append_event(run.id, "tool.executor.authorization",
            {"session_id": run.harness_session_id, "tools": [form.name]}, dedupe_key="tools:authorization")
        expected = {"ok": True, "result": {"snapshot": "Clicked"}}
        assert asyncio.run(agent_runtime.execute_harness_tool(*args, authorization="Bearer runtime-token")) == expected
        assert asyncio.run(agent_runtime.execute_harness_tool(*args, authorization="Bearer runtime-token")) == expected
        execute.assert_awaited_once_with(args[0], user, run.chat_id, form.name, form.arguments)


def test_harness_tool_executes_sync_callable_with_delegated_user_identity():
    request = _request()
    tool = {
        "tool_id": "tool-1",
        "callable": lambda query: {"query": query, "ok": True},
    }
    patches = _patch_runtime(tools={"lookup": tool})
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5] as get_tools, patches[6], patches[7], patches[8] as append_event:
        result = asyncio.run(
            agent_runtime.execute_harness_tool(
                request,
                _form(),
                authorization="Bearer runtime-token",
            )
        )

    assert result == {"ok": True, "result": {"query": "status", "ok": True}}
    assert request.state.agent_runtime_dispatch is True
    assert request.state.token.credentials == "delegated-user-token"
    assert get_tools.await_args.args[3]["__model__"] == {"id": "model-1"}
    assert append_event.call_args.args[1] == "tool.executor.receipt"


def test_edit_child_tool_uses_one_existing_authorization_snapshot_before_publication():
    run, session = _run(), _session()
    run.harness_session_id = "edited-child"
    run.config = {"harness_session": {"mode": "continue", "session_id": "edited-child"}}
    run.cancel_requested = False
    run.lease_owner = "local:fixture"
    run.lease_generation = 1
    run.lease_expires_at = int(time.time() * 1000) + 60_000
    session.current_run_id = run.id
    payload = _payload()
    payload["metadata"].update(dsh_native=True, dsh_edit_before_seq=102, harness_session_id="harness-1")
    patches = _patch_runtime(tools={"lookup": {"tool_id": "tool-1", "callable": lambda query: query}})
    with (
        patches[0],
        patch.object(agent_runtime.Agents, "get_run", return_value=run),
        patch.object(agent_runtime.Agents, "get_session", return_value=session),
        patches[3],
        patch.object(agent_runtime, "load_agent_run_payload", return_value=payload) as load,
        patches[5], patches[6], patches[7], patches[8] as append_event,
    ):
        result = asyncio.run(agent_runtime.execute_harness_tool(
            _request(), _form(), authorization="Bearer runtime-token",
        ))
    assert result == {"ok": True, "result": "status"}
    load.assert_called_once_with(run.id)
    assert session.harness_session_id == "harness-1"
    assert append_event.call_args.args[2]["session_id"] == "edited-child"


def test_harness_tool_rejects_tool_outside_persisted_run_allowlist():
    request = _request()
    patches = _patch_runtime(tools={})
    with patches[0], patches[1], patches[2], patches[3], patch.object(
        agent_runtime, "load_agent_run_payload", return_value=_payload(["tool-2"])
    ), patches[5] as get_tools, patches[6], patches[7], patches[8]:
        with pytest.raises(HTTPException) as error:
            asyncio.run(
                agent_runtime.execute_harness_tool(
                    request,
                    _form(),
                    authorization="Bearer runtime-token",
                )
            )

    assert error.value.status_code == 403
    get_tools.assert_not_awaited()


def test_harness_tool_retry_replays_durable_receipt_without_side_effect():
    request = _request()
    calls = 0

    def execute(query):
        nonlocal calls
        calls += 1
        return {"query": query, "calls": calls}

    patches = _patch_runtime(
        tools={"lookup": {"tool_id": "tool-1", "callable": execute}}
    )
    with (
        patches[0],
        patches[1],
        patches[2],
        patches[3],
        patches[4],
        patches[5],
        patches[6],
        patches[7],
        patches[8],
    ):
        first = asyncio.run(
            agent_runtime.execute_harness_tool(
                request, _form(), authorization="Bearer runtime-token"
            )
        )
        second = asyncio.run(
            agent_runtime.execute_harness_tool(
                request, _form(), authorization="Bearer runtime-token"
            )
        )

    assert (
        first
        == second
        == {
            "ok": True,
            "result": {"query": "status", "calls": 1},
        }
    )
    assert calls == 1


def test_persisted_tool_loader_lazily_initializes_registry():
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace()),
        state=SimpleNamespace(),
    )
    user = SimpleNamespace(
        id="user-1", role="user", model_dump=lambda: {"id": "user-1"}
    )
    module = SimpleNamespace(echo=lambda text: text)
    tool = SimpleNamespace(
        id="tool-1",
        user_id="user-1",
        specs=[
            {
                "name": "echo",
                "parameters": {
                    "type": "object",
                    "properties": {"text": {"type": "string"}},
                },
            }
        ],
    )

    with (
        patch.object(tool_utils.Tools, "get_tool_by_id", return_value=tool),
        patch.object(tool_utils.Groups, "get_groups_by_member_id", return_value=[]),
        patch.object(
            tool_utils,
            "load_tool_module_by_id",
            return_value=(module, {}),
        ),
    ):
        loaded = asyncio.run(
            tool_utils.get_tools(
                request,
                ["tool-1"],
                user,
                {"__user__": {"id": "user-1"}},
            )
        )

    assert request.app.state.TOOLS["tool-1"] is module
    assert loaded["echo"]["tool_id"] == "tool-1"


def test_external_tool_server_capability_is_not_resolved():
    request = _request()
    user = SimpleNamespace(
        id="user-1", role="user", model_dump=lambda: {"id": "user-1"}
    )

    with patch.object(tool_utils.Groups, "get_groups_by_member_id", return_value=[]):
        loaded = asyncio.run(
            tool_utils.get_tools(
                request,
                ["server:legacy-openapi"],
                user,
                {"__user__": {"id": "user-1"}},
            )
        )

    assert loaded == {}


def test_library_tool_uses_run_authorization_and_replays_the_saved_result():
    from open_webui.utils.library import tools as library_tools
    request = _request()
    request.app.state.enable_library = True
    receipts = {"tools:authorization": SimpleNamespace(data={
        "session_id": "harness-1", "tools": ["library_search"],
    })}
    def append(_run_id, _event_type, data, **kwargs):
        event = SimpleNamespace(data=data)
        receipts[kwargs["dedupe_key"]] = event
        return event
    patches = _patch_runtime(tools={})
    with (patches[0], patches[1], patches[2], patches[3], patches[4], patches[5] as get_tools,
          patches[6], patch.object(agent_runtime.Agents, "get_event_by_dedupe_key",
                                  side_effect=lambda _run, key, **_kwargs: receipts.get(key)),
          patch.object(agent_runtime.Agents, "append_event", side_effect=append),
          patch.object(library_tools, "execute_library_search", new=AsyncMock(return_value={"results": []})) as retrieve):
        form = _form(name="library_search", tool_id="builtin:library_search")
        first = asyncio.run(agent_runtime.execute_harness_tool(request, form, authorization="Bearer runtime-token"))
        second = asyncio.run(agent_runtime.execute_harness_tool(request, form, authorization="Bearer runtime-token"))
        assert first == second == {"ok": True, "result": {"results": []}}
        retrieve.assert_awaited_once()
        assert retrieve.call_args.args[0] == "user-1"
        get_tools.assert_not_awaited()
        request.app.state.enable_library = False
        with pytest.raises(HTTPException) as failure:
            asyncio.run(agent_runtime.execute_harness_tool(request, form, authorization="Bearer runtime-token"))
        assert failure.value.status_code == 404
