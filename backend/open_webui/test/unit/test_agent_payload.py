import os

os.environ.setdefault("ENABLE_DB_MIGRATIONS", "False")

from unittest.mock import patch

from cryptography.fernet import Fernet

from open_webui.utils import agent_runtime
from open_webui.models.agents import AgentRunModel


def test_non_image_models_use_agent_runtime_by_default():
    assert agent_runtime.should_use_agent_runtime(
        model={"id": "gpt-5.1"}, chat_id="chat-a", message_id="msg-a"
    )
    assert agent_runtime.should_use_agent_runtime(
        model={"api_type": "gemini", "id": "gemini-3.7-flash"},
        chat_id=None,
        message_id=None,
    )


def test_image_models_bypass_agent_runtime():
    assert not agent_runtime.should_use_agent_runtime(
        model={"type": "image_generation", "id": "dall-e"},
        chat_id="chat-a",
        message_id="msg-a",
    )
    assert agent_runtime.should_use_agent_runtime(
        model={"info": {"meta": {"capabilities": {"image_generation": True}}}},
        chat_id="chat-a",
        message_id="msg-a",
    )


def test_image_generation_capability_does_not_hide_conversation_runtime():
    model = {
        "id": "multimodal-chat",
        "info": {
            "meta": {
                "capabilities": {
                    "image_generation": True,
                    "is_image_model": False,
                }
            }
        },
    }

    assert agent_runtime.is_image_model(model) is False
    assert agent_runtime.should_use_agent_runtime(
        model=model, chat_id=None, message_id=None
    )


    payload = {"messages": [{"role": "user", "content": "context " * 10_000}]}

    token = agent_runtime.encrypt_json(payload)

    assert agent_runtime.decrypt_json(token) == payload
    assert len(token) < len(payload["messages"][0]["content"])


def test_agent_payload_reader_accepts_legacy_raw_json_token():
    payload = b'{"version":1,"value":"legacy"}'
    with patch.object(
        agent_runtime, "_fernet", return_value=Fernet(Fernet.generate_key())
    ) as factory:
        token = factory.return_value.encrypt(payload).decode("ascii")
        assert agent_runtime.decrypt_json(token) == {"version": 1, "value": "legacy"}


def test_agent_payload_keeps_only_current_harness_input():
    payload = agent_runtime._minimal_agent_payload(
        model_id="model-1",
        form_data={
            "model": "model-1",
            "messages": [
                {"role": "user", "content": "old turn"},
                {"role": "assistant", "content": "old answer"},
                {
                    "role": "user",
                    "content": "current turn",
                    "files": [
                        {
                            "type": "workspace_file",
                            "path": "uploads/report.pdf",
                            "status": "ready",
                            "url": "https://legacy.invalid/report.pdf",
                        },
                        {"type": "file", "id": "legacy-rag-file"},
                    ],
                },
            ],
            "params": {
                "reasoning_effort": "high",
                "temperature": 0.9,
                "system": "legacy system",
            },
            "features": {"web_search": True},
            "tool_ids": ["legacy-tool"],
            "skill_ids": ["legacy-skill"],
        },
        metadata={
            "user_id": "user-1",
            "chat_id": "chat-1",
            "message_id": "assistant-1",
            "parent_message_id": "user-2",
            "session_id": "socket-1",
            "direct": True,
            "features": {"code_interpreter": True},
        },
        api_request=False,
    )

    assert payload["form_data"] == {
        "model": "model-1",
        "messages": [
            {
                "role": "user",
                "content": "current turn",
                "files": [
                    {
                        "type": "workspace_file",
                        "path": "uploads/report.pdf",
                        "status": "ready",
                    }
                ],
            }
        ],
        "tool_ids": ["legacy-tool"],
    }
    assert "model" not in payload["metadata"]
    assert "features" not in payload["metadata"]


def test_public_api_snapshot_preserves_native_provider_extensions():
    source = {
        "model": "wanglab-alias",
        "messages": [
            {
                "role": "assistant",
                "content": [
                    {
                        "type": "thinking",
                        "thinking": "opaque reasoning",
                        "signature": "provider-signature",
                    },
                    {
                        "type": "future-content-block",
                        "payload": {"cache_control": {"type": "ephemeral"}},
                    },
                ],
                "tool_calls": [
                    {
                        "id": "call-1",
                        "type": "function",
                        "function": {"name": "lookup", "arguments": "{}"},
                    }
                ],
            }
        ],
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": "lookup",
                    "parameters": {"type": "object"},
                    "x-provider-extension": {"cache": "long"},
                },
            }
        ],
        "thinking": {"type": "enabled", "budget_tokens": 4096},
        "cache_control": {"type": "ephemeral"},
        "future_request_field": {"opaque": [1, None, {"x": True}]},
    }

    payload = agent_runtime._minimal_agent_payload(
        model_id="provider-model",
        form_data=source,
        metadata={"user_id": "user-1"},
        api_request=True,
    )

    assert payload["form_data"]["model"] == "provider-model"
    assert payload["form_data"]["messages"] == source["messages"]
    assert payload["form_data"]["tools"] == source["tools"]
    assert payload["form_data"]["thinking"] == source["thinking"]
    assert payload["form_data"]["cache_control"] == source["cache_control"]
    assert payload["form_data"]["future_request_field"] == source[
        "future_request_field"
    ]


def test_browser_dsh_snapshot_still_contains_only_current_prompt():
    payload = agent_runtime._minimal_agent_payload(
        model_id="model-1",
        form_data={
            "model": "model-1",
            "messages": [
                {"role": "user", "content": "old"},
                {"role": "assistant", "content": "answer"},
                {"role": "user", "content": "current"},
            ],
            "future_request_field": {"should_not": "be_replayed"},
        },
        metadata={"parent_message": {"role": "user", "content": "current"}},
        api_request=False,
    )

    assert payload["form_data"]["messages"] == [
        {"role": "user", "content": "current"}
    ]
    assert "future_request_field" not in payload["form_data"]


def test_browser_dsh_snapshot_preserves_native_prompt_transport_fields():
    native_prompt = {
        "mode": "steer",
        "content": [
            {
                "type": "image",
                "mediaType": "image/png",
                "data": "iVBORw0KGgo=",
                "name": "pixel.png",
            },
            {"type": "text", "text": "describe this"},
        ],
        "clientTimeZone": "Asia/Shanghai",
    }

    payload = agent_runtime._minimal_agent_payload(
        model_id="vision-model",
        form_data={
            "model": "vision-model",
            "messages": [{"role": "user", "content": "legacy projection"}],
            "dsh_prompt": native_prompt,
        },
        metadata={
            "dsh_native": True,
            "parent_message": {"role": "user", "content": "legacy projection"},
        },
        api_request=False,
    )

    assert payload["form_data"]["dsh_prompt"] == native_prompt
    assert payload["form_data"]["dsh_prompt"] is not native_prompt
    assert "messages" not in payload["form_data"]
    assert "parent_message" not in payload["metadata"]


def test_public_api_compatibility_boundary_does_not_include_native_web_routes():
    assert agent_runtime.is_public_api_compat_path("/api/v1/chat/completions")
    assert agent_runtime.is_public_api_compat_path("/api/v1/messages")
    assert agent_runtime.is_public_api_compat_path("/api/message")
    assert agent_runtime.is_public_api_compat_path("/api/v1/responses")
    assert not agent_runtime.is_public_api_compat_path("/api/chat/completions")
    assert not agent_runtime.is_public_api_compat_path("/api/v1/wanglab/dsh")


def test_agent_runtime_forces_native_tool_calling_after_resume():
    metadata = {"params": {"function_calling": "default"}}
    run = AgentRunModel(
        id="run-1",
        session_id="session-1",
        user_id="user-1",
        chat_id="chat-1",
        harness_session_id="harness-session-1",
        message_id="message-1",
        model_id="model-1",
        protocol="openai-completions",
        status="running",
        task_id="agent:task-1",
        current_turn=1,
        current_step=2,
        cancel_requested=False,
        lease_owner="worker-1",
        lease_generation=1,
        lease_expires_at=10_000,
        config={},
        error=None,
        created_at=1,
        started_at=2,
        updated_at=3,
        finished_at=None,
    )

    agent_runtime.attach_run_metadata(metadata, run)

    assert metadata["params"]["function_calling"] == "native"
    assert metadata["agent_lease_generation"] == 1


def test_missing_tool_call_id_is_stable_for_canonical_arguments():
    metadata = {"agent_turn": 2, "agent_step": 4}

    first = agent_runtime.stable_tool_call_id(
        metadata,
        name="run_command",
        call_id="",
        arguments='{"cwd":"/workspace","command":"pwd"}',
        call_index=0,
    )
    reordered = agent_runtime.stable_tool_call_id(
        metadata,
        name="run_command",
        call_id=None,
        arguments='{"command":"pwd","cwd":"/workspace"}',
        call_index=0,
    )
    second_index = agent_runtime.stable_tool_call_id(
        metadata,
        name="run_command",
        call_id="",
        arguments='{"command":"pwd","cwd":"/workspace"}',
        call_index=1,
    )

    assert first == reordered
    assert first.startswith("call_")
    assert second_index != first
    assert (
        agent_runtime.tool_idempotency_key(metadata, call_id=first, call_index=0)
        == f"tool:2:4:0:{first}"
    )
