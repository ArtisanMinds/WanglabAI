import asyncio
import json
from types import SimpleNamespace

from open_webui.routers import dsh_web


def _request(models, *, connections=None):
    connections = connections or {
        1: {"enable": True, "api_type": "responses"},
    }
    max_index = max(connections, default=-1)
    base_urls = [f"https://provider-{index}.test/v1" for index in range(max_index + 1)]
    api_configs = {str(index): config for index, config in connections.items()}
    config = SimpleNamespace(
        OPENAI_API_BASE_URLS=base_urls,
        OPENAI_API_CONFIGS=api_configs,
    )
    return SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(MODELS=models, config=config),
        )
    )


def _user():
    return SimpleNamespace(id="user-a", role="user")


def _model_context():
    return dsh_web.DshChatContext(
        chat_id="chat-a",
        chat=SimpleNamespace(user_id="user-a", chat={}),
        session=SimpleNamespace(
            id="agent-session-a",
            user_id="user-a",
            harness_session_id="dsh-a",
            model_id="flash-alias",
            context_state={},
        ),
    )


def test_chat_context_uses_one_terminal_and_an_opaque_chat_workspace():
    context = _model_context()
    context.session.context_state = {
        "project": {"terminal_context_id": "must-not-create-another-terminal"}
    }

    assert context.terminal_context_id == "default"
    assert context.workspace_root.startswith("/home/user/workspace/.wangh/chats/")
    assert "chat-a" not in context.workspace_root


def test_project_context_reuses_terminal_and_shares_project_workspace():
    context = _model_context()
    context.session.project_id = 42
    context.session.context_state = {"project": {"terminal_context_id": "project-42"}}

    assert context.terminal_context_id == "default"
    assert context.workspace_root == "/home/user/workspace/.projects/42"


def test_initial_model_selection_uses_managed_route_without_inventing_effort(
    monkeypatch,
):
    model = {
        "id": "flash-alias",
        "urlIdx": 1,
        "api_type": "responses",
        "catalogProvider": "deepseek-official",
        "catalogModelId": "deepseek-v4-flash",
    }
    request = _request({"flash-alias": model})
    context = _model_context()
    observed = {}

    async def target_rpc(_target, method, payload, *, rpc_id):
        observed.update(method=method, payload=payload, rpc_id=rpc_id)
        return {"selected": payload}

    monkeypatch.setattr(dsh_web, "_load_authorized_model", lambda *_args: model)
    monkeypatch.setattr(dsh_web, "_target_rpc", target_rpc)
    selected = asyncio.run(
        dsh_web._select_initial_context_model(
            SimpleNamespace(), request, _user(), context
        )
    )

    assert observed["method"] == "session.selectModel"
    assert observed["payload"] == {
        "sessionId": "dsh-a",
        "provider": dsh_web.managed_dsh_provider_name("flash-alias"),
        "model": "flash-alias",
    }
    assert "reasoningEffort" not in observed["payload"]
    assert selected == observed["payload"]


def test_session_create_selects_chat_model_before_returning_success(monkeypatch):
    context = _model_context()
    request_body = json.dumps(
        {
            "type": "client-request",
            "rpcId": "create-1",
            "method": "session.create",
            "payload": {},
        }
    ).encode()
    request = SimpleNamespace(
        method="POST",
        headers={},
        url=SimpleNamespace(query=""),
        body=lambda: asyncio.sleep(0, result=request_body),
    )
    target = dsh_web.DshProxyTarget(
        base_url="http://dsh.test",
        headers={},
        connection={},
        policy_id="policy-a",
        context_id="default",
        direct=False,
    )
    upstream_body = json.dumps(
        {
            "type": "server-response",
            "rpcId": "create-1",
            "result": {"ok": True, "value": {"sessionId": "dsh-a"}},
        }
    ).encode()
    selected = []

    class UpstreamResponse:
        status = 200
        headers = {"content-type": "application/json"}

        async def read(self):
            return upstream_body

        def release(self):
            return None

    class ProxySession:
        async def request(self, *_args, **_kwargs):
            return UpstreamResponse()

    async def resolve_target(*_args, **_kwargs):
        return target

    async def get_proxy_session():
        return ProxySession()

    async def ensure_catalog(*_args, **_kwargs):
        return None

    async def select_initial(*_args, **_kwargs):
        selected.append(True)
        return {"provider": "managed", "model": "flash-alias"}

    monkeypatch.setattr(dsh_web, "_resolve_target", resolve_target)
    monkeypatch.setattr(dsh_web, "_get_proxy_session", get_proxy_session)
    monkeypatch.setattr(dsh_web, "_ensure_model_catalog", ensure_catalog)
    monkeypatch.setattr(dsh_web, "_select_initial_context_model", select_initial)

    response = asyncio.run(
        dsh_web._proxy_http(request, "api/session.create", _user(), context=context)
    )

    assert selected == [True]
    assert response.status_code == 200
    assert json.loads(response.body) == json.loads(upstream_body)


def _llm_models_response(*, model_id="flash-alias", provider=None):
    provider = provider or dsh_web.managed_dsh_provider_name("flash-alias")
    return {
        "type": "server-response",
        "rpcId": "models-1",
        "result": {
            "ok": True,
            "value": {
                "groups": [
                    {
                        "id": provider,
                        "name": "DeepSeek",
                        "models": [
                            {
                                "id": model_id,
                                "name": "deepseek-v4-flash",
                                "description": "upstream description",
                                "inputModalities": ["text"],
                                "reasoning": {
                                    "efforts": [
                                        {"id": "off", "name": "Off"},
                                        {
                                            "id": "low",
                                            "name": "Low",
                                            "description": "provider supplied",
                                        },
                                        {"id": "high", "name": "High"},
                                        {"id": "max", "name": "Max"},
                                    ],
                                    "defaultEffort": "high",
                                },
                            }
                        ],
                    }
                ],
                "failures": [],
            },
        },
    }


def test_agent_preset_roster_exposes_only_three_public_modes():
    response = {
        "type": "server-response",
        "rpcId": "preset-list",
        "result": {
            "ok": True,
            "value": {
                "presets": [
                    {"id": "code", "trust": "system", "isDefault": False},
                    {"id": "minimal", "trust": "system", "isDefault": False},
                    {"id": "mine", "trust": "user", "isDefault": False},
                    {"id": "standard", "trust": "system", "isDefault": True},
                    {"id": "cordis", "trust": "system", "isDefault": False},
                ],
                "authorable": True,
                "hasDocument": True,
                "default": "standard",
            },
        },
    }

    rewritten = dsh_web._rewrite_agent_preset_roster(json.dumps(response).encode())
    assert rewritten is not None
    value = json.loads(rewritten)["result"]["value"]

    assert [item["id"] for item in value["presets"]] == [
        "minimal",
        "standard",
        "creator",
    ]
    assert value["default"] == "standard"
    assert value["authorable"] is False
    assert value["hasDocument"] is False
    assert all(item["id"] not in {"code", "mine"} for item in value["presets"])


def test_agent_preset_roster_does_not_invent_a_default():
    response = {
        "type": "server-response",
        "rpcId": "preset-list",
        "result": {
            "ok": True,
            "value": {
                "presets": [
                    {"id": "minimal", "trust": "system", "isDefault": False},
                    {"id": "standard", "trust": "system", "isDefault": False},
                    {"id": "cordis", "trust": "system", "isDefault": False},
                ],
                "authorable": False,
                "hasDocument": False,
                "default": "custom-default",
            },
        },
    }

    rewritten = dsh_web._rewrite_agent_preset_roster(json.dumps(response).encode())
    assert rewritten is not None
    assert "default" not in json.loads(rewritten)["result"]["value"]


def test_llm_models_preserves_dsh_reasoning_modalities_and_order(monkeypatch):
    model = {
        "id": "flash-alias",
        "name": "我的 DeepSeek Flash",
        "urlIdx": 1,
        "api_type": "responses",
        "catalogProvider": "deepseek-official",
        "catalogModelId": "deepseek-v4-flash",
        "info": {"meta": {"description": "模型页描述"}},
    }
    request = _request({"flash-alias": model})
    monkeypatch.setattr(dsh_web, "_load_authorized_model", lambda *_args: model)

    body = dsh_web._project_llm_models_response(
        json.dumps(_llm_models_response()).encode(), request, _user()
    )
    value = json.loads(body)["result"]["value"]
    displayed = value["groups"][0]["models"][0]

    assert displayed["id"] == "flash-alias"
    assert displayed["name"] == "我的 DeepSeek Flash"
    assert displayed["description"] == "模型页描述"
    assert displayed["iconUrl"].endswith("id=flash-alias")
    assert displayed["inputModalities"] == ["text"]
    assert [item["id"] for item in displayed["reasoning"]["efforts"]] == [
        "off",
        "low",
        "high",
        "max",
    ]
    assert displayed["reasoning"]["efforts"][1]["description"] == "provider supplied"
    assert displayed["reasoning"]["defaultEffort"] == "high"


def test_llm_models_does_not_invent_reasoning_from_model_page_fields(monkeypatch):
    model = {
        "id": "flash-alias",
        "name": "Flash",
        "urlIdx": 1,
        "api_type": "responses",
        "catalogProvider": "deepseek-official",
        "catalogModelId": "deepseek-v4-flash",
        "thinking_modes": ["instant", "deep"],
        "thinking_default": "instant",
        "reasoningEfforts": {"instant": "instant", "deep": "deep"},
    }
    request = _request({"flash-alias": model})
    monkeypatch.setattr(dsh_web, "_load_authorized_model", lambda *_args: model)
    raw = _llm_models_response()
    del raw["result"]["value"]["groups"][0]["models"][0]["reasoning"]

    displayed = json.loads(
        dsh_web._project_llm_models_response(json.dumps(raw).encode(), request, _user())
    )["result"]["value"]["groups"][0]["models"][0]

    assert "reasoning" not in displayed
    assert "thinking_modes" not in displayed
    assert "thinking_default" not in displayed
    assert "reasoningEfforts" not in displayed


def test_session_models_projects_only_current_state(monkeypatch):
    model = {
        "id": "flash-alias",
        "name": "Flash",
        "urlIdx": 1,
        "api_type": "responses",
        "catalogProvider": "deepseek-official",
        "catalogModelId": "deepseek-v4-flash",
    }
    request = _request({"flash-alias": model})
    monkeypatch.setattr(dsh_web, "_load_authorized_model", lambda *_args: model)
    response = _llm_models_response()
    response["result"]["value"].update(
        {
            "current": {
                "provider": "deepseek-official",
                "model": "deepseek-v4-flash",
                "reasoningEffort": "high",
            },
            "routable": True,
        }
    )

    value = json.loads(
        dsh_web._project_session_model_state_response(
            json.dumps(response).encode(), request, _user()
        )
    )["result"]["value"]

    assert value["current"] == {
        "provider": dsh_web.managed_dsh_provider_name("flash-alias"),
        "model": "flash-alias",
        "reasoningEffort": "high",
    }
    assert value["routable"] is True
    assert value["groups"] == []
    assert value["failures"] == []


def test_model_page_visibility_is_the_local_filter(monkeypatch):
    models = {
        "visible": {
            "id": "visible",
            "name": "Visible",
            "urlIdx": 1,
            "api_type": "responses",
        },
        "hidden": {
            "id": "hidden",
            "name": "Hidden",
            "urlIdx": 1,
            "api_type": "responses",
            "hidden": True,
        },
        "chatgpt-4o": {
            "id": "chatgpt-4o",
            "name": "ChatGPT 4o",
            "urlIdx": 1,
            "api_type": "responses",
        },
    }
    request = _request(models)
    monkeypatch.setattr(
        dsh_web, "_load_authorized_model", lambda *_args, **_kwargs: models[_args[-1]]
    )

    authorized = dsh_web._authorized_model_catalog(request, _user())

    assert list(authorized) == ["visible", "chatgpt-4o"]


def test_model_directory_requires_an_enabled_connection(monkeypatch):
    models = {
        "enabled": {
            "id": "enabled",
            "name": "Enabled",
            "urlIdx": 1,
            "api_type": "anthropic",
        },
        "disabled": {
            "id": "disabled",
            "name": "Disabled",
            "urlIdx": 2,
            "api_type": "responses",
        },
        "orphan": {
            "id": "orphan",
            "name": "Orphan",
            "api_type": "responses",
        },
        "unknown-index": {
            "id": "unknown-index",
            "name": "Unknown",
            "urlIdx": 8,
            "api_type": "responses",
        },
    }
    request = _request(
        models,
        connections={
            1: {"enable": True, "api_type": "anthropic"},
            2: {"enable": False, "api_type": "responses"},
        },
    )
    monkeypatch.setattr(
        dsh_web,
        "_load_authorized_model",
        lambda *_args, **_kwargs: models[_args[-1]],
    )

    authorized = dsh_web._authorized_model_catalog(request, _user())

    assert list(authorized) == ["enabled"]
    assert authorized["enabled"]["api_type"] == "anthropic"


def test_selection_maps_model_page_alias_and_leaves_effort_opaque(monkeypatch):
    model = {
        "id": "flash-alias",
        "name": "Flash",
        "urlIdx": 1,
        "api_type": "responses",
        "catalogProvider": "deepseek-official",
        "catalogModelId": "deepseek-v4-flash",
    }
    request = _request({"flash-alias": model})
    monkeypatch.setattr(dsh_web, "_load_authorized_model", lambda *_args: model)
    envelope = {
        "type": "client-request",
        "rpcId": "select-1",
        "method": "session.selectModel",
        "payload": {
            "sessionId": "dsh-a",
            "provider": "deepseek-official",
            "model": "flash-alias",
            "reasoningEffort": "adapter-owned-v9",
        },
    }

    normalized, match = dsh_web._normalize_session_model_selection(
        envelope, request, _user()
    )

    assert match == ("flash-alias", model)
    assert normalized["payload"] == {
        "sessionId": "dsh-a",
        "provider": dsh_web.managed_dsh_provider_name("flash-alias"),
        "model": "flash-alias",
        "reasoningEffort": "adapter-owned-v9",
    }


def test_managed_profile_uses_connection_wire_and_never_declares_reasoning():
    profile = dsh_web._managed_catalog_profile(
        "flash-alias",
        {
            "id": "flash-alias",
            "name": "Flash",
            "api_type": "anthropic",
            "catalogProvider": "deepseek-official",
            "catalogModelId": "deepseek-v4-flash",
            "thinking_modes": ["off", "high"],
            "reasoningEfforts": {"high": "high"},
        },
    )

    assert profile["api"] == "anthropic-messages"
    assert profile["catalogProvider"] == "deepseek"
    assert profile["models"] == [
        {
            "id": "flash-alias",
            "name": "Flash",
            "catalogModelId": "deepseek-v4-flash",
        }
    ]
    assert "reasoning" not in profile
    assert "reasoningEfforts" not in profile
    assert "reasoningEfforts" not in profile["models"][0]


def test_selection_persists_only_the_model_route(monkeypatch):
    model = {
        "id": "flash-alias",
        "name": "Flash",
        "urlIdx": 1,
        "api_type": "responses",
        "catalogProvider": "deepseek-official",
        "catalogModelId": "deepseek-v4-flash",
    }
    request = _request({"flash-alias": model})
    context = _model_context()
    monkeypatch.setattr(dsh_web, "_load_authorized_model", lambda *_args: model)
    persisted = {}

    def save(session_id, **values):
        persisted.update(session_id=session_id, **values)
        return object()

    monkeypatch.setattr(dsh_web.Agents, "set_session_model", save)
    response = {
        "type": "server-response",
        "rpcId": "select-1",
        "result": {
            "ok": True,
            "value": {
                "selected": {
                    "provider": "deepseek-official",
                    "model": "deepseek-v4-flash",
                    "reasoningEffort": "adapter-owned-v9",
                }
            },
        },
    }

    body, error = dsh_web._persist_dsh_selection_response(
        json.dumps(response).encode(), request, _user(), context
    )

    assert error is None
    assert persisted == {
        "session_id": "agent-session-a",
        "user_id": "user-a",
        "model_id": "flash-alias",
        "protocol": "openai-responses",
    }
    assert json.loads(body)["result"]["value"]["selected"]["model"] == "flash-alias"


def test_rejected_dsh_selection_is_not_persisted(monkeypatch):
    called = False

    def save(*_args, **_kwargs):
        nonlocal called
        called = True

    monkeypatch.setattr(dsh_web.Agents, "set_session_model", save)
    body = {
        "type": "server-response",
        "rpcId": "select-2",
        "result": {
            "ok": False,
            "error": {"code": "model-unavailable", "message": "unsupported effort"},
        },
    }

    returned, error = dsh_web._persist_dsh_selection_response(
        json.dumps(body).encode(), _request({}), _user(), _model_context()
    )

    assert error is None
    assert returned == json.dumps(body).encode()
    assert called is False
