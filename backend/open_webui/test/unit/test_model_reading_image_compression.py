"""Saved account preferences apply to isolated Pi reading routes."""

import asyncio
import base64
import copy
import io
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from PIL import Image
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.routing import Route

from open_webui.routers import agents, dsh_web
from open_webui.utils import files, harness_runtime, middleware


def _model(meta=None, *, provider="anthropic", protocol="anthropic-messages"):
    return {
        "id": "reading-model", "catalogProvider": provider,
        "baseURL": "https://keyless-fixture.example/v1",
        "catalogModelId": "claude-sonnet-4-6" if provider == "anthropic" else "deepseek-v4-pro",
        "api_type": protocol, "info": {"meta": meta or {}},
    }


def _user(user_id="reading-user", **ui):
    return SimpleNamespace(id=user_id, settings={"ui": ui})


def test_explicit_false_user_flag_preserves_adapter_defaults():
    flag = False
    route, fields = harness_runtime._dsh_profile_overrides(_model(), user=_user(imageCompression=flag))
    for value in (route, fields):
        assert "requestImagePixelBudget" not in value
        assert "requestImageMaxBytes" not in value
        assert "imagePixelBudget" not in value


@pytest.mark.parametrize("flag", [None, "true", "false", 1, 0, {}, []])
def test_legacy_non_boolean_user_flag_keeps_ui_default_on(flag):
    user = _user(imageCompression=flag)
    assert harness_runtime._dsh_profile_overrides(_model(), user=user)[0]["requestImagePixelBudget"] == 480 * 480


@pytest.mark.parametrize("provider,protocol", [
    ("anthropic", "anthropic-messages"), ("deepseek", "openai-completions"),
    ("deepseek-official", "openai-completions"), ("openai", "openai-responses"),
    ("google", "google-generative-ai"),
])
@pytest.mark.parametrize("size", [320, 480, 640])
def test_account_tiers_project_only_run_request_pixel_area(provider, protocol, size):
    model = _model(provider=provider, protocol=protocol)
    user = _user(imageCompression=True, imageCompressionSize=size)
    original = copy.deepcopy((model, user.settings))
    route, fields = harness_runtime._dsh_profile_overrides(model, user=user)
    catalog = dsh_web._managed_catalog_profile(model["id"], model)
    assert route["requestImagePixelBudget"] == size * size
    assert catalog["requestImagePixelBudget"] == 2048 * 2048
    assert "requestImagePixelBudget" not in fields
    for value in (route, catalog):
        assert "requestImageMaxBytes" not in value
        assert "maxRequestImageBytes" not in value
    assert "imagePixelBudget" not in catalog["models"][0]
    assert (model, user.settings) == original


def test_retired_admin_and_connection_policy_cannot_override_the_user():
    model = _model({"image_compression": True, "image_compression_size": 640})
    connection = {"meta": {"imageCompression": True, "imageCompressionSize": 640}}
    assert "requestImagePixelBudget" not in harness_runtime._dsh_profile_overrides(model, connection)[0]
    assert "requestImagePixelBudget" not in harness_runtime._dsh_profile_overrides(model, connection, user=_user(imageCompression=False))[0]
    model["info"]["meta"]["image_compression"] = False
    assert harness_runtime._dsh_profile_overrides(model, user=_user())[0]["requestImagePixelBudget"] == 480 * 480


def test_account_policy_keeps_explicit_byte_limits_and_inputs_immutable():
    model = _model({"dsh": {"maxRequestImageBytes": 12_000_000}})
    connection = {"dsh": {"maxRequestImageBytes": 8_000_000}}
    user = _user()
    before = copy.deepcopy((model, connection, user.settings))
    route, _ = harness_runtime._dsh_profile_overrides(model, connection, user=user)
    assert route["requestImagePixelBudget"] == 230_400
    assert route["maxRequestImageBytes"] == 12_000_000
    assert "requestImageMaxBytes" not in route
    assert (model, connection, user.settings) == before


def test_missing_personal_setting_enables_480_and_catalog_resets_shared_policy():
    model = _model()
    assert harness_runtime._dsh_profile_overrides(model, user=_user())[0]["requestImagePixelBudget"] == 230_400
    assert "requestImagePixelBudget" not in harness_runtime._dsh_profile_overrides(model)[0]
    expected = dsh_web._managed_catalog_profile(model["id"], model)
    old = {**expected, "requestImagePixelBudget": 480 * 480}
    assert not dsh_web._contains_profile(old, expected)
    assert expected["requestImagePixelBudget"] == 2048 * 2048


@pytest.mark.parametrize("size", [320, 480, 640])
def test_existing_symmetric_width_height_setting_selects_its_area(size):
    user = _user(imageCompressionSize={"width": size, "height": size})
    assert harness_runtime._dsh_profile_overrides(_model(), user=user)[0]["requestImagePixelBudget"] == size * size


@pytest.mark.parametrize("size", [None, True, False, "320", 319, 641, 480.0, {}, [], {"width": 640, "height": 480}])
def test_malformed_or_legacy_personal_size_uses_480(size):
    user = _user(imageCompressionSize=size)
    assert harness_runtime._dsh_profile_overrides(_model(), user=user)[0]["requestImagePixelBudget"] == 230_400


@pytest.mark.parametrize("size", [320, 480, 640])
def test_disabled_setting_keeps_size_and_baseline(size):
    user = _user(imageCompression=False, imageCompressionSize=size)
    before = copy.deepcopy(user.settings)
    assert "requestImagePixelBudget" not in harness_runtime._dsh_profile_overrides(_model(), user=user)[0]
    assert user.settings == before


@pytest.mark.parametrize("image_marker", [{"capabilities": {"is_image_model": True}}, {"is_image_model": True}])
def test_personal_policy_is_excluded_for_standalone_generation(image_marker):
    model = _model(image_marker)
    route, _ = harness_runtime._dsh_profile_overrides(model, user=_user())
    catalog = dsh_web._managed_catalog_profile(model["id"], model)
    assert "requestImagePixelBudget" not in route
    assert "requestImagePixelBudget" not in catalog
    assert catalog["imageGeneration"] is True
    assert route["retryPolicy"] == {"mode": "normal", "maxRetries": 0}


def test_generation_tool_capability_keeps_personal_reading_policy():
    model = _model({"capabilities": {"image_generation": True}})
    route, _ = harness_runtime._dsh_profile_overrides(model, user=_user())
    assert route["requestImagePixelBudget"] == 230_400
    assert "imageGeneration" not in dsh_web._managed_catalog_profile(model["id"], model)


class _Run(SimpleNamespace):
    def model_copy(self, *, update):
        return _Run(**{**vars(self), **update})


def _executor(user, client, *, run_id):
    executor = object.__new__(harness_runtime.HarnessRunExecutor)
    executor.request = SimpleNamespace(state=SimpleNamespace(), app=SimpleNamespace(state=SimpleNamespace(
        config=SimpleNamespace(OPENAI_API_BASE_URLS=[], OPENAI_API_CONFIGS={}), OPENAI_MODELS={},
    )))
    executor.run = _Run(id=run_id, session_id="conversation-" + user.id, harness_session_id="native-" + user.id,
                        model_id="reading-model", protocol="anthropic-messages")
    executor.user, executor.model = user, _model()
    executor.form_data, executor.metadata, executor.connection = {}, {}, {}
    executor.client = client
    executor._refresh_provider_identity()
    executor._settings_namespace = AsyncMock(return_value={"revision": 1})
    return executor


@pytest.mark.asyncio
@pytest.mark.parametrize("second_flag,second_size", [(True, 640), (False, 480)])
async def test_two_accounts_concurrent_run_and_flash_routes_remain_isolated(monkeypatch, second_flag, second_size):
    users = {"alice": _user("alice", imageCompression=True, imageCompressionSize=320),
             "bob": _user("bob", imageCompression=second_flag, imageCompressionSize=second_size)}
    monkeypatch.setattr(harness_runtime.Users, "get_user_by_id", users.get)
    child_model = _model(provider="deepseek", protocol="openai-completions")
    child_model.update(id="Managed Flash", catalogModelId="deepseek-v4-flash")
    monkeypatch.setattr(harness_runtime, "authorized_subagent_child_models", lambda *_: [("deepseek-flash", child_model["id"], child_model)])
    profiles, bindings = {}, {}

    async def rpc(method, payload, **_):
        if method == "settings.mutate":
            assert payload["ns"] == "llm-pi-ai"
            for op in payload["ops"]:
                assert op["path"][0] == "providers"
                if op["op"] == "set":
                    profiles[op["path"][1]] = copy.deepcopy(op["value"])
        elif method == "session.bindModel":
            bindings[payload["sessionId"]] = payload["selection"]
        return {}

    client = SimpleNamespace(rpc=rpc)
    executors = [_executor(user, client, run_id="run-" + user.id) for user in users.values()]
    await asyncio.gather(*(executor._configure_provider("fixture-token") for executor in executors))
    assert len(profiles) == 4
    for executor in executors:
        expected = harness_runtime._user_reading_image_pixel_budget(executor.user)
        for route in (executor.provider, harness_runtime.harness_flash_provider_name(executor.run.id)):
            profile = profiles[route]
            assert profile.get("requestImagePixelBudget") == expected
            assert "requestImageMaxBytes" not in profile
            assert "imagePixelBudget" not in profile["models"][0]
        assert bindings[executor.run.harness_session_id]["provider"] == executor.provider
    assert executors[0].provider != executors[1].provider
    assert profiles[harness_runtime.harness_flash_provider_name("run-alice")]["catalogProvider"] == "deepseek"


@pytest.mark.asyncio
async def test_run_reads_newly_saved_preference_instead_of_stale_user_snapshot(monkeypatch):
    stale = _user("account", imageCompression=True, imageCompressionSize=640)
    saved = _user("account", imageCompression=False, imageCompressionSize=320)
    monkeypatch.setattr(harness_runtime.Users, "get_user_by_id", lambda _: saved)
    monkeypatch.setattr(harness_runtime, "authorized_subagent_child_models", lambda *_: [])
    client = SimpleNamespace(rpc=AsyncMock(return_value={}))
    executor = _executor(stale, client, run_id="latest-setting-run")
    await executor._configure_provider("fixture-token")
    write = next(call.args[1] for call in client.rpc.call_args_list if call.args[0] == "settings.mutate")
    parent = next(op["value"] for op in write["ops"] if op["op"] == "set")
    assert "requestImagePixelBudget" not in parent
    assert stale.settings["ui"]["imageCompressionSize"] == 640


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [320, 480, 640])
async def test_native_prompt_binds_account_route_before_sending_original_upload(monkeypatch, size):
    user = _user(imageCompressionSize={"width": size, "height": size})
    monkeypatch.setattr(harness_runtime.Users, "get_user_by_id", lambda _: user)
    monkeypatch.setattr(harness_runtime, "authorized_subagent_child_models", lambda *_: [])
    monkeypatch.setattr(harness_runtime, "get_event_emitter", lambda *_a, **_k: None)
    monkeypatch.setattr(harness_runtime, "_schedule_openwebui_title_task", Mock())
    monkeypatch.setattr(harness_runtime.Chats, "touch_chat_by_id_and_user_id", Mock())
    buffer = io.BytesIO()
    Image.new("RGB", (1600, 900), "navy").save(buffer, "PNG")
    raw = buffer.getvalue()
    content = [{"type": "text", "text": "Read this upload"}, {
        "type": "image", "mediaType": "image/png", "data": base64.b64encode(raw).decode(),
    }]
    calls, profiles, bindings = [], {}, {}

    async def rpc(method, payload, **_):
        calls.append(method)
        if method == "settings.mutate":
            for op in payload["ops"]:
                if op["op"] == "set":
                    profiles[op["path"][1]] = op["value"]
        elif method == "session.bindModel" and payload["selection"] is not None:
            bindings[payload["sessionId"]] = payload["selection"]
        elif method == "session.prompt":
            bound = bindings[payload["sessionId"]]
            assert bound["provider"].startswith("wanglab-run-")
            assert profiles[bound["provider"]]["requestImagePixelBudget"] == size * size
            assert payload["content"] == content
            assert base64.b64decode(payload["content"][1]["data"]) == raw
        return {}

    client = SimpleNamespace(rpc=rpc)
    seed = _executor(user, client, run_id="native-reading-" + str(size))
    seed.run.__dict__.update(config={}, lease_owner=None, lease_generation=0, chat_id="saved-chat", created_at=100_000)
    instance = harness_runtime.HarnessRunExecutor(
        request=seed.request, run=seed.run, user=user, model=seed.model,
        form_data={"dsh_prompt": {"requestId": "native-upload", "mode": "queue", "content": content}},
        metadata={"dsh_native": True}, client=client, connection={},
    )
    for name in (
        "_synchronize_harness_epoch", "_prepare_harness_session", "_start_streams", "_stop_streams",
        "_drain_until_subscribed", "_repair_history", "_consume", "_checkpoint_context", "_emit",
        "_refresh_subagent_catalog", "_cleanup_relay_credentials", "_append_event",
    ):
        setattr(instance, name, AsyncMock())
    instance._settings_namespace = AsyncMock(return_value={"revision": 1})
    instance._session_tool_definitions = AsyncMock(return_value=[])
    instance._usage_totals = AsyncMock(return_value={})
    assert (await instance.execute("fixture-token"))["status"] is True
    assert calls.index("settings.mutate") < calls.index("session.bindModel") < calls.index("session.prompt")


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [320, 480, 640, None])
async def test_manual_compaction_and_next_prompt_bind_fresh_account_image_routes(monkeypatch, size):
    user = _user(imageCompression=size is not None, imageCompressionSize=size or 480)
    monkeypatch.setattr(harness_runtime.Users, "get_user_by_id", lambda _: user)
    monkeypatch.setattr(harness_runtime, "authorized_subagent_child_models", lambda *_: [])
    monkeypatch.setattr(harness_runtime, "get_event_emitter", lambda *_a, **_k: None)
    monkeypatch.setattr(harness_runtime.Agents, "get_event_by_dedupe_key", Mock(return_value=None))
    monkeypatch.setattr(harness_runtime, "_schedule_openwebui_title_task", Mock())
    monkeypatch.setattr(harness_runtime.Chats, "touch_chat_by_id_and_user_id", Mock())
    buffer = io.BytesIO()
    Image.new("RGB", (1600, 900), "navy").save(buffer, "PNG")
    raw = buffer.getvalue()
    content = [{"type": "text", "text": "Continue after compaction"}, {
        "type": "image", "mediaType": "image/png", "data": base64.b64encode(raw).decode(),
    }]
    calls, profiles, bindings, routed = [], {}, {}, []
    execution = {"commandId": "cmd-1", "result": {"kind": "success", "text": "Summary result"}}

    async def rpc(method, payload, **_):
        calls.append(method)
        if method == "settings.mutate":
            for op in payload["ops"]:
                if op["op"] == "set":
                    profiles[op["path"][1]] = copy.deepcopy(op["value"])
        elif method == "session.bindModel":
            bindings[payload["sessionId"]] = payload["selection"]
        elif method in {"commands/execute", "session.prompt"}:
            bound = bindings["native-" + user.id]
            assert bound["provider"].startswith("wanglab-run-")
            profile = profiles[bound["provider"]]
            expected = harness_runtime._user_reading_image_pixel_budget(user)
            assert profile.get("requestImagePixelBudget") == expected
            routed.append(bound["provider"])
            if method == "commands/execute":
                assert payload["args"] == {"agentId": "native-" + user.id, "line": "/compact", "submittedAttachments": []}
                return execution
            assert payload["content"] == content
            assert base64.b64decode(payload["content"][1]["data"]) == raw
            assert profile["catalogProvider"] == "deepseek"
        return {}

    client = SimpleNamespace(rpc=rpc)

    def make_instance(run_id, form_data, model=None):
        seed = _executor(user, client, run_id=run_id)
        seed.run.__dict__.update(config={}, lease_owner=None, lease_generation=0, chat_id="saved-chat", created_at=100_000)
        instance = harness_runtime.HarnessRunExecutor(
            request=seed.request, run=seed.run, user=user, model=model or seed.model,
            form_data=form_data, metadata={"dsh_native": True}, client=client, connection={},
        )
        for name in (
            "_synchronize_harness_epoch", "_prepare_harness_session", "_start_streams", "_stop_streams",
            "_drain_until_subscribed", "_repair_history", "_consume", "_checkpoint_context", "_emit",
            "_refresh_subagent_catalog", "_cleanup_relay_credentials", "_append_event", "_session_event",
            "_initialize_projection_baseline",
        ):
            setattr(instance, name, AsyncMock())
        instance._settings_namespace = AsyncMock(return_value={"revision": 1})
        instance._session_tool_definitions = AsyncMock(return_value=[])
        instance._usage_totals = AsyncMock(return_value={"input_tokens": 321, "output_tokens": 37})
        return instance

    manual = make_instance("compact-image-" + str(size), {"dsh_command": {"rpcId": "compact-rpc", "line": "/compact"}})
    events = [
        {"seq": 10, "type": "turn/end", "data": {}},
        {"seq": 11, "type": "command/run", "data": {"commandId": "cmd-1", "name": "compact"}},
        {"seq": 12, "type": "compaction/start", "data": {"compactionId": "summary-1", "sourceCommandId": "cmd-1"}},
        {"seq": 13, "type": "command/done", "data": {"commandId": "cmd-1", "kind": "success", "text": "Summary result"}},
    ]
    manual._history = AsyncMock(side_effect=[events[:1], events])
    assert (await manual.execute("fixture-token"))["usage"] == {"input_tokens": 321, "output_tokens": 37}
    assert "session.prompt" not in calls
    assert calls.index("settings.mutate") < calls.index("session.bindModel") < calls.index("commands/execute")
    old_profile = copy.deepcopy(profiles[routed[0]])

    # Saving a preference and selecting another model takes effect on the new run.
    user.settings["ui"].update(imageCompression=True, imageCompressionSize=640 if size != 640 else 320)
    next_model = _model(provider="deepseek", protocol="openai-completions")
    following = make_instance("after-compact-image-" + str(size), {
        "dsh_prompt": {"requestId": "after-compaction", "mode": "queue", "content": content},
    }, next_model)
    assert (await following.execute("fixture-token"))["status"] is True
    assert routed[0] != routed[1]
    assert profiles[routed[0]] == old_profile
    assert bindings["native-" + user.id] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [320, 480, 640])
async def test_compressed_conversation_generation_tool_keeps_original_reference_and_output(
    monkeypatch, size,
):
    conversation = _model()
    reading_user = _user(imageCompression=True, imageCompressionSize={"width": size, "height": size})
    assert harness_runtime._dsh_profile_overrides(conversation, user=reading_user)[0]["requestImagePixelBudget"] == size * size
    generated_model = {"id": "gpt-image-2.6-flare", "is_image_model": True}
    request = Request({
        "type": "http", "method": "POST", "scheme": "http", "headers": [],
        "server": ("testserver", 80), "path": "/tools/execute", "query_string": b"",
        "app": Starlette(routes=[Route("/api/v1/files/{id}/content", lambda request: None, name="get_file_content_by_id")]),
    })
    user = SimpleNamespace(id="fixture-user", role="user", settings=reading_user.settings)
    run = SimpleNamespace(id="fixture-run", model_id=conversation["id"], chat_id="fixture-chat", message_id="fixture-message")

    def png(width, height):
        buffer = io.BytesIO()
        Image.new("RGB", (width, height), "navy").save(buffer, "PNG")
        return buffer.getvalue()

    original = png(1600, 900)
    output = png(1024, 1024)
    original_uri = "data:image/png;base64," + base64.b64encode(original).decode()
    output_uri = "data:image/png;base64," + base64.b64encode(output).decode()
    loader = Mock(return_value=original_uri)
    upload = Mock(return_value=SimpleNamespace(id="generated-fixture", filename="output.png"))
    monkeypatch.setattr(middleware, "get_image_base64_from_url", loader)
    monkeypatch.setattr(agents, "_resolve_authorized_relay_model", AsyncMock(return_value=(generated_model["id"], generated_model)))
    monkeypatch.setattr(dsh_web, "_authorized_model_catalog", lambda *_: {generated_model["id"]: generated_model})
    monkeypatch.setattr(agents, "BYPASS_MODEL_ACCESS_CONTROL", True)
    monkeypatch.setattr(agents, "ensure_sufficient_credit", Mock())
    monkeypatch.setattr(agents.Files, "get_file_by_id_and_user_id", Mock(return_value=SimpleNamespace(meta={"content_type": "image/png"})))
    monkeypatch.setattr(agents, "load_agent_run_payload", Mock(return_value={"metadata": {"image_generation": {"resolution": "4K"}}}))
    monkeypatch.setattr(agents, "_record_relay_usage", AsyncMock())
    monkeypatch.setattr(files, "get_conversation_workspace_target", Mock(return_value=None))
    monkeypatch.setattr(files, "save_generated_images_to_workspace", AsyncMock())
    monkeypatch.setattr(files, "upload_file_handler", upload)
    monkeypatch.setattr(files.Chats, "insert_chat_files", Mock())

    async def generate(_request, payload, _user):
        assert payload["image_generation"] == {"resolution": "1K", "aspectRatio": "auto"}
        supplied = payload["messages"][0]["content"][1]["image_url"]["url"]
        assert supplied == original_uri
        assert base64.b64decode(supplied.split(",", 1)[1]) == original
        assert Image.open(io.BytesIO(original)).size == (1600, 900)
        return {"id": "fixture-image", "model": generated_model["id"], "choices": [{"message": {"content": output_uri}}]}

    monkeypatch.setattr(agents, "generate_image_completion", generate)
    result = await agents.execute_image_generation_tool(request, run, user, {"prompt": "fixture", "reference_image_ids": ["reference-fixture"]}, call_id="fixture-call")
    loader.assert_called_once_with("/api/v1/files/reference-fixture/content", user)
    saved = upload.call_args.kwargs["file"].file.getvalue()
    assert saved == output
    assert Image.open(io.BytesIO(saved)).size == (1024, 1024)
    assert run.model_id == conversation["id"]
    assert result["model"] == generated_model["id"]
    assert "?attachment=true" in result["content"]
