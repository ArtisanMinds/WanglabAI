import os

os.environ.setdefault("ENABLE_DB_MIGRATIONS", "False")

from unittest.mock import patch

from cryptography.fernet import Fernet

from open_webui.utils import agent_runtime
from open_webui.models.agents import AgentRunModel


def test_agent_payload_round_trip_uses_compression_for_long_context():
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


def test_agent_runtime_forces_native_tool_calling_after_resume():
    metadata = {"params": {"function_calling": "default"}}
    run = AgentRunModel(
        id="run-1",
        session_id="session-1",
        user_id="user-1",
        chat_id="chat-1",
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
