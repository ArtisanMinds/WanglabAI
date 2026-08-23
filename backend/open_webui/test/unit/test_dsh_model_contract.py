import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from open_webui.routers import dsh_web


def _request(models, *, connections=None):
    for model_id, model in models.items():
        if not isinstance(model, dict):
            continue
        info = model.get("info")
        if isinstance(info, dict):
            info.setdefault("id", model_id)
        elif "info" not in model:
            model["info"] = {"id": model_id}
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


def test_workspace_bind_uses_owned_project_and_deterministic_session(monkeypatch):
    context = _model_context()
    context.session.project_id = None
    rebound = _model_context()
    rebound.session.project_id = 42
    request = SimpleNamespace(json=lambda: asyncio.sleep(0, result={"projectId": 42}))
    calls = []

    monkeypatch.setattr(
        dsh_web,
        "_resolve_chat_context",
        lambda *_args, **_kwargs: rebound if calls else context,
    )

    def bind(chat_id, **values):
        calls.append((chat_id, values))

    monkeypatch.setattr(dsh_web.Agents, "bind_empty_chat_workspace", bind)
    monkeypatch.setattr(
        dsh_web,
        "_workspace_binding_payload",
        lambda _user, value: {
            "projectId": getattr(value.session, "project_id", None),
            "root": value.workspace_root,
            "locked": False,
            "projects": [],
        },
    )

    result = asyncio.run(dsh_web.bind_dsh_chat_workspace(request, "chat-a", _user()))

    assert result["projectId"] == 42
    assert result["reload"] is True
    assert calls == [
        (
            "chat-a",
            {
                "user_id": "user-a",
                "project_id": 42,
                "harness_session_id": dsh_web._workspace_harness_session_id(
                    "user-a", "chat-a", 42
                ),
            },
        )
    ]


def test_workspace_open_keeps_a_browser_draft_ephemeral(monkeypatch):
    context = _model_context()
    context = dsh_web.DshChatContext(
        chat_id="draft-" + "a" * 32,
        chat=context.chat,
        session=context.session,
    )
    materialized = []

    async def materialize(given_context, user, model_id):
        materialized.append((given_context.chat_id, user.id, model_id))
        return given_context

    monkeypatch.setattr(
        dsh_web, "_resolve_chat_context", lambda *_args, **_kwargs: context
    )
    monkeypatch.setattr(dsh_web, "_materialize_dsh_draft", materialize)
    monkeypatch.setattr(
        dsh_web,
        "_workspace_binding_payload",
        lambda _user, value: {
            "projectId": None,
            "root": value.workspace_root,
            "locked": False,
            "projects": [],
        },
    )

    result = asyncio.run(
        dsh_web.dsh_chat_workspace(SimpleNamespace(), context.chat_id, _user())
    )

    assert result["root"] == context.workspace_root
    assert materialized == []


def test_terminal_lease_sets_scoped_cwd_and_deletes_on_close(monkeypatch):
    original = _model_context()
    context = dsh_web.DshChatContext(
        chat_id="draft-" + "b" * 32,
        chat=original.chat,
        session=original.session,
    )
    target = SimpleNamespace()
    calls = []
    materialized = []

    async def materialize(given_context, user, model_id):
        materialized.append((given_context.chat_id, user.id, model_id))
        return given_context

    async def resolve_target(*_args, **_kwargs):
        return target

    async def delete_terminal(given_target, terminal_id):
        calls.append(("delete", given_target, terminal_id, None))

    async def terminal_http(given_target, method, path, terminal_id, *, payload=None):
        calls.append((method, given_target, terminal_id, (path, payload)))
        if path == "api/terminals":
            return 200, json.dumps({"id": terminal_id}).encode()
        return 200, b"{}"

    monkeypatch.setattr(
        dsh_web, "_resolve_chat_context", lambda *_args, **_kwargs: context
    )
    monkeypatch.setattr(dsh_web, "_materialize_dsh_draft", materialize)
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", resolve_target)
    monkeypatch.setattr(dsh_web, "_delete_terminal", delete_terminal)
    monkeypatch.setattr(dsh_web, "_terminal_http", terminal_http)

    async def scenario():
        created = await dsh_web.create_dsh_chat_terminal(
            SimpleNamespace(), "chat-a", _user()
        )
        response = await dsh_web.close_dsh_chat_terminal(
            SimpleNamespace(query_params={"lease": created["lease"]}),
            "chat-a",
            _user(),
        )
        return created, response

    created, response = asyncio.run(scenario())
    terminal_id = dsh_web._terminal_session_id("user-a", context.chat_id)
    assert response.status_code == 204
    assert created["wsPath"].endswith(f"lease={created['lease']}")
    assert materialized == []
    assert calls == [
        ("delete", target, terminal_id, None),
        (
            "POST",
            target,
            terminal_id,
            ("files/mkdir", {"path": context.workspace_root}),
        ),
        ("POST", target, terminal_id, ("files/cwd", {"path": context.workspace_root})),
        ("POST", target, terminal_id, ("api/terminals", None)),
        ("delete", target, terminal_id, None),
    ]


def test_terminal_invalid_create_response_deletes_the_new_pty(monkeypatch):
    context = _model_context()
    deleted = []

    async def resolve_target(*_args, **_kwargs):
        return SimpleNamespace()

    async def delete_terminal(_target, terminal_id):
        deleted.append(terminal_id)

    async def terminal_http(_target, _method, path, _terminal_id, *, payload=None):
        return (200, b"not-json") if path == "api/terminals" else (200, b"{}")

    monkeypatch.setattr(
        dsh_web, "_resolve_chat_context", lambda *_args, **_kwargs: context
    )
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", resolve_target)
    monkeypatch.setattr(dsh_web, "_delete_terminal", delete_terminal)
    monkeypatch.setattr(dsh_web, "_terminal_http", terminal_http)

    with pytest.raises(HTTPException, match="Invalid terminal response"):
        asyncio.run(
            dsh_web.create_dsh_chat_terminal(SimpleNamespace(), "chat-a", _user())
        )

    terminal_id = dsh_web._terminal_session_id("user-a", "chat-a")
    assert deleted == [terminal_id, terminal_id]


def test_embedded_model_metadata_is_ready_before_directory_rpc(monkeypatch):
    model = {
        "id": "flash-alias",
        "name": "Claude Sonnet",
        "urlIdx": 1,
        "api_type": "responses",
        "info": {
            "id": "flash-alias",
            "meta": {
                "description": "Claude Sonnet: Fast coding model",
                "profile_image_url": "/irrelevant-admin-value",
            },
        },
    }
    request = _request({"flash-alias": model})
    monkeypatch.setattr(dsh_web, "_load_authorized_model", lambda *_args: model)

    metadata = dsh_web._embedded_model_metadata(request, _user(), _model_context())

    provider = dsh_web.managed_dsh_provider_name("flash-alias")
    icon_url = "/api/v1/models/model/profile/image?id=flash-alias"
    assert metadata == {
        "identity": {"provider": provider, "model": "flash-alias"},
        "description": "Fast coding model",
        "icon_url": icon_url,
        "icon_urls": {
            json.dumps([provider, "flash-alias"], separators=(",", ":")): icon_url,
            json.dumps(
                [dsh_web._public_dsh_group_name("flash-alias", model), "flash-alias"],
                separators=(",", ":"),
            ): icon_url,
        },
        "icon_by_id": {"flash-alias": icon_url},
    }

    html = dsh_web.rewrite_dsh_html(
        "<html><head></head><body></body></html>",
        session_id="dsh-a",
        embedded=True,
        model_icon_url=metadata["icon_url"],
        model_identity=metadata["identity"],
        model_description=metadata["description"],
        model_icon_urls=metadata["icon_urls"],
        model_icon_by_id=metadata["icon_by_id"],
    )
    assert "window.__DSH_MODEL_IDENTITY__" in html
    assert 'window.__DSH_MODEL_DESCRIPTION__ = "Fast coding model"' in html
    assert "window.__DSH_MODEL_ICON_URLS__" in html
    assert "wanghEmbeddedFetch" in html
    assert "body?.result?.value?.accepted !== true" in html
    assert "wangh:dsh:prompt-accepted" in html
    assert html.index("window.__DSH_MODEL_IDENTITY__") < html.index("</head>")


def test_initial_model_selection_uses_managed_route_and_remembers_user_effort(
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
    observed = []
    user = SimpleNamespace(
        id="user-a",
        settings={"wangh": {"reasoning_efforts": {"flash-alias": "max"}}},
    )

    async def target_rpc(_target, method, payload, *, rpc_id):
        observed.append((method, payload, rpc_id))
        return {"selected": payload}

    monkeypatch.setattr(dsh_web, "_load_authorized_model", lambda *_args: model)
    monkeypatch.setattr(dsh_web, "_target_rpc", target_rpc)
    monkeypatch.setattr(dsh_web.Users, "get_user_by_id", lambda _user_id: user)
    selected = asyncio.run(
        dsh_web._select_initial_context_model(SimpleNamespace(), request, user, context)
    )

    assert [item[0] for item in observed] == ["session.selectModel"]
    assert observed[0][1] == {
        "sessionId": "dsh-a",
        "provider": dsh_web.managed_dsh_provider_name("flash-alias"),
        "model": "flash-alias",
        "reasoningEffort": "max",
    }
    assert selected == observed[0][1]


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


def test_preferred_effort_reuses_per_user_model_choice_without_catalog_rpc(
    monkeypatch,
):
    user = SimpleNamespace(
        id="user-a",
        settings={"wangh": {"reasoning_efforts": {"flash-alias": "low"}}},
    )

    monkeypatch.setattr(dsh_web.Users, "get_user_by_id", lambda _user_id: user)

    effort = dsh_web._preferred_reasoning_effort(user, "flash-alias")

    assert effort == "low"


def test_preferred_effort_does_not_guess_when_user_has_no_choice(monkeypatch):
    user = SimpleNamespace(
        id="user-a",
        settings={"wangh": {"reasoning_efforts": {}}},
    )
    monkeypatch.setattr(dsh_web.Users, "get_user_by_id", lambda _user_id: user)

    assert dsh_web._preferred_reasoning_effort(user, "flash-alias") is None


def test_agent_preset_roster_exposes_only_two_public_modes():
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
    ]
    assert value["default"] == "standard"
    assert value["authorable"] is False
    assert value["hasDocument"] is False
    assert all(
        item["id"] not in {"code", "cordis", "mine"} for item in value["presets"]
    )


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


def test_session_models_projects_current_state_and_directory(monkeypatch):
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
        "provider": dsh_web._public_dsh_group_name("flash-alias", model),
        "model": "flash-alias",
    }
    assert value["routable"] is True
    assert len(value["groups"]) == 1
    assert value["groups"][0]["id"] == dsh_web._public_dsh_group_name(
        "flash-alias", model
    )
    assert [item["id"] for item in value["groups"][0]["models"]] == ["flash-alias"]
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


def test_model_directory_excludes_upstream_rows_without_an_admin_record(monkeypatch):
    models = {
        "managed": {
            "id": "managed",
            "name": "Managed",
            "urlIdx": 1,
            "api_type": "responses",
        },
        "discovered-only": {
            "id": "discovered-only",
            "name": "Discovered only",
            "urlIdx": 1,
            "api_type": "responses",
            "info": {"id": "another-model"},
        },
    }
    request = _request(models)
    monkeypatch.setattr(
        dsh_web, "_load_authorized_model", lambda *_args: models[_args[-1]]
    )

    assert list(dsh_web._authorized_model_catalog(request, _user())) == ["managed"]


def test_duplicate_generic_deepseek_alias_is_removed(monkeypatch):
    precise = {
        "id": "Deepseek v4 flash",
        "name": "Deepseek v4 flash",
        "urlIdx": 1,
        "api_type": "anthropic",
        "catalogModelId": "deepseek-v4-flash",
        "provider_family": "deepseek",
        "info": {"meta": {"tags": [{"name": "China"}]}},
    }
    generic = {
        **precise,
        "id": "Deepseek",
        "name": "Deepseek",
        "preset": True,
    }
    request = _request(
        {precise["id"]: precise, generic["id"]: generic},
        connections={1: {"enable": True, "api_type": "anthropic"}},
    )
    monkeypatch.setattr(
        dsh_web,
        "_load_authorized_model",
        lambda _request, _user, model_id: {
            precise["id"]: precise,
            generic["id"]: generic,
        }[model_id],
    )

    authorized = dsh_web._authorized_model_catalog(request, _user())

    assert list(authorized) == ["Deepseek v4 flash"]


def test_model_directory_groups_models_by_admin_tag(monkeypatch):
    claude_a = {
        "id": "claude-a",
        "name": "Claude A",
        "urlIdx": 1,
        "api_type": "anthropic",
        "catalogModelId": "claude-a",
        "provider_family": "claude",
        "info": {"meta": {"tags": [{"name": "Claude"}]}},
    }
    claude_b = {
        **claude_a,
        "id": "claude-b",
        "name": "Claude B",
        "catalogModelId": "claude-b",
        # Keep each administrator row's nested metadata independent.  A
        # shallow copy would let the catalog normalizer overwrite claude-a's
        # ``info.id`` while processing claude-b.
        "info": {"meta": {"tags": [{"name": "Claude"}]}},
    }
    models = {item["id"]: item for item in (claude_a, claude_b)}
    request = _request(
        models, connections={1: {"enable": True, "api_type": "anthropic"}}
    )
    monkeypatch.setattr(
        dsh_web,
        "_load_authorized_model",
        lambda _request, _user, model_id: models[model_id],
    )
    assert list(dsh_web._authorized_model_catalog(request, _user())) == [
        "claude-a",
        "claude-b",
    ]
    raw = {
        "type": "server-response",
        "rpcId": "group-test",
        "result": {
            "ok": True,
            "value": {
                "groups": [
                    {
                        "id": dsh_web.managed_dsh_provider_name("claude-a"),
                        "models": [{"id": "claude-a", "name": "claude-a"}],
                    },
                    {
                        "id": dsh_web.managed_dsh_provider_name("claude-b"),
                        "models": [{"id": "claude-b", "name": "claude-b"}],
                    },
                ],
                "failures": [],
            },
        },
    }

    value = json.loads(
        dsh_web._project_llm_models_response(json.dumps(raw).encode(), request, _user())
    )["result"]["value"]

    assert len(value["groups"]) == 1
    assert value["groups"][0]["label"] == "Claude"
    assert [model["id"] for model in value["groups"][0]["models"]] == [
        "claude-a",
        "claude-b",
    ]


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


def test_model_directory_recovers_connection_for_legacy_admin_alias(monkeypatch):
    model = {
        "id": "Claude sonnet 4.6",
        "name": "Claude sonnet 4.6",
        "info": {"id": "Claude sonnet 4.6"},
        # Older persisted rows did not retain the provider annotation.
    }
    request = _request(
        {model["id"]: model},
        connections={
            1: {
                "enable": True,
                "api_type": "anthropic",
                "model_ids": ["Claude sonnet 4.6;claude-sonnet-4-6"],
            }
        },
    )
    monkeypatch.setattr(dsh_web, "_load_authorized_model", lambda *_args: model)

    authorized = dsh_web._authorized_model_catalog(request, _user())

    assert list(authorized) == ["Claude sonnet 4.6"]
    assert authorized["Claude sonnet 4.6"]["urlIdx"] == 1
    assert authorized["Claude sonnet 4.6"]["api_type"] == "anthropic"
    assert authorized["Claude sonnet 4.6"]["catalogModelId"] == "claude-sonnet-4-6"


def test_model_directory_rebinds_stale_index_after_protocol_split(monkeypatch):
    model = {
        "id": "Deepseek v4 flash",
        "name": "Deepseek v4 flash",
        "urlIdx": 1,
        "info": {"id": "Deepseek v4 flash"},
    }
    request = _request(
        {model["id"]: model},
        connections={
            1: {
                "enable": True,
                "api_type": "anthropic",
                "model_ids": ["Claude opus 4.8;claude-opus-4-8"],
            },
            4: {
                "enable": True,
                "api_type": "openai",
                "models": [
                    {
                        "id": "deepseek-v4-flash",
                        "name": "Deepseek v4 flash",
                        "provider_family": "deepseek",
                        "catalogProvider": "deepseek",
                        "protocol": "openai-completions",
                    }
                ],
            },
        },
    )
    monkeypatch.setattr(dsh_web, "_load_authorized_model", lambda *_args: model)

    authorized = dsh_web._authorized_model_catalog(request, _user())

    assert authorized[model["id"]]["urlIdx"] == 4
    assert authorized[model["id"]]["api_type"] == "openai"
    assert authorized[model["id"]]["catalogModelId"] == "deepseek-v4-flash"
    assert authorized[model["id"]]["protocol"] == "openai-completions"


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

    assert profile["api"] == "openai-completions"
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


def test_shared_catalog_sync_never_unsets_a_model_hidden_from_one_user(monkeypatch):
    models = {
        "alpha": {"id": "alpha", "name": "Alpha", "api_type": "responses"},
        "beta": {"id": "beta", "name": "Beta", "api_type": "responses"},
    }
    target = dsh_web.DshProxyTarget(
        base_url="http://dsh-worker-1:8000/agent",
        headers={},
        connection={},
        policy_id="shared-dsh",
        context_id="default",
        direct=False,
    )
    beta_provider = dsh_web.managed_dsh_provider_name("beta")
    stale_provider = dsh_web.managed_dsh_provider_name("stale")
    observed = []

    async def target_rpc(_target, method, payload, *, rpc_id):
        observed.append((method, payload, rpc_id))
        if method == "settings.describe":
            return {
                "namespaces": [
                    {
                        "ns": "llm-pi-ai",
                        "revision": 7,
                        "value": {
                            "providers": {
                                beta_provider: dsh_web._managed_catalog_profile(
                                    "beta", models["beta"]
                                ),
                                stale_provider: {"displayName": "Stale"},
                            }
                        },
                    }
                ]
            }
        return {}

    monkeypatch.setattr(dsh_web, "_managed_model_catalog", lambda _request: models)
    monkeypatch.setattr(
        dsh_web,
        "_authorized_model_catalog",
        lambda _request, _user: {"alpha": models["alpha"]},
    )
    monkeypatch.setattr(dsh_web, "_target_rpc", target_rpc)
    monkeypatch.setattr(dsh_web, "_catalog_sync_locks", {})
    monkeypatch.setattr(dsh_web, "_catalog_sync_completed", {})

    asyncio.run(
        dsh_web._sync_managed_model_routes(
            SimpleNamespace(), _user(), _model_context(), target=target
        )
    )

    mutate = next(
        payload for method, payload, _rpc_id in observed if method == "settings.mutate"
    )
    unset_providers = {
        operation["path"][-1]
        for operation in mutate["ops"]
        if operation["op"] == "unset"
    }
    assert unset_providers == {stale_provider}
    assert beta_provider not in unset_providers


def test_shared_catalog_sync_drops_duplicate_generic_model_alias(monkeypatch):
    precise = {
        "id": "Deepseek v4 flash",
        "name": "Deepseek v4 flash",
        "api_type": "responses",
        "catalogProvider": "deepseek-official",
        "catalogModelId": "deepseek-v4-flash",
        "provider_family": "deepseek",
        "info": {"meta": {"tags": [{"name": "China"}]}},
    }
    generic = {
        **precise,
        "id": "Deepseek",
        "name": "Deepseek",
        "preset": True,
    }
    models = {model["id"]: model for model in (generic, precise)}
    target = dsh_web.DshProxyTarget(
        base_url="http://dsh-worker-1:8000/agent",
        headers={},
        connection={},
        policy_id="shared-dsh",
        context_id="default",
        direct=False,
    )
    observed = []
    generic_provider = dsh_web.managed_dsh_provider_name("Deepseek")

    async def target_rpc(_target, method, payload, *, rpc_id):
        observed.append((method, payload, rpc_id))
        if method == "settings.describe":
            return {
                "namespaces": [
                    {
                        "ns": "llm-pi-ai",
                        "revision": 1,
                        "value": {
                            "providers": {
                                generic_provider: dsh_web._managed_catalog_profile(
                                    "Deepseek", generic
                                )
                            }
                        },
                    }
                ]
            }
        return {}

    monkeypatch.setattr(dsh_web, "_managed_model_catalog", lambda _request: models)
    monkeypatch.setattr(dsh_web, "_target_rpc", target_rpc)
    monkeypatch.setattr(dsh_web, "_catalog_sync_locks", {})
    monkeypatch.setattr(dsh_web, "_catalog_sync_completed", {})

    asyncio.run(
        dsh_web._sync_managed_model_routes(
            SimpleNamespace(), _user(), _model_context(), target=target
        )
    )

    mutate = next(
        payload for method, payload, _rpc_id in observed if method == "settings.mutate"
    )
    set_providers = {
        operation["path"][-1] for operation in mutate["ops"] if operation["op"] == "set"
    }
    assert set_providers == {dsh_web.managed_dsh_provider_name("Deepseek v4 flash")}
    assert generic_provider not in set_providers
    assert {
        operation["path"][-1]
        for operation in mutate["ops"]
        if operation["op"] == "unset"
    } == {generic_provider}


def test_shared_catalog_sync_runs_once_for_each_worker(monkeypatch):
    models = {
        "alpha": {"id": "alpha", "name": "Alpha", "api_type": "responses"},
    }
    targets = [
        dsh_web.DshProxyTarget(
            base_url=f"http://dsh-worker-{index}:8000/agent",
            headers={},
            connection={},
            policy_id="shared-dsh",
            context_id="default",
            direct=False,
        )
        for index in (1, 2)
    ]
    calls = {target.base_url: [] for target in targets}

    async def target_rpc(target, method, payload, *, rpc_id):
        calls[target.base_url].append(method)
        if method == "settings.describe":
            return {
                "namespaces": [
                    {
                        "ns": "llm-pi-ai",
                        "revision": 1,
                        "value": {"providers": {}},
                    }
                ]
            }
        return {}

    monkeypatch.setattr(dsh_web, "_managed_model_catalog", lambda _request: models)
    monkeypatch.setattr(dsh_web, "_target_rpc", target_rpc)
    monkeypatch.setattr(dsh_web, "_catalog_sync_locks", {})
    monkeypatch.setattr(dsh_web, "_catalog_sync_completed", {})

    async def scenario():
        for target in targets:
            await dsh_web._sync_managed_model_routes(
                SimpleNamespace(), _user(), _model_context(), target=target
            )

    asyncio.run(scenario())

    assert calls == {
        target.base_url: ["settings.describe", "settings.mutate"] for target in targets
    }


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
        "protocol": "openai-completions",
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
