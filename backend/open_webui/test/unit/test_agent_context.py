import asyncio
import os
from types import SimpleNamespace

os.environ.setdefault("ENABLE_DB_MIGRATIONS", "False")

import pytest
from starlette.responses import JSONResponse

import open_webui.utils.agent_context as agent_context
from open_webui.utils.agent_context import (
    _select_compaction_region,
    _select_compaction_region_for_attempt,
    _tool_pairing_balanced_cuts,
    apply_context_checkpoint,
    is_context_overflow_error,
)


def _message(message_id: str, role: str, **values) -> dict:
    return {"id": message_id, "role": role, "content": "", **values}


def test_compaction_cut_keeps_tool_call_and_result_together():
    messages = [
        _message("u1", "user", content="first"),
        _message(
            "a1",
            "assistant",
            tool_calls=[
                {
                    "id": "call-1",
                    "type": "function",
                    "function": {"name": "terminal", "arguments": "{}"},
                }
            ],
        ),
        _message("t1", "tool", tool_call_id="call-1", content="result"),
        _message("a2", "assistant", content="done"),
        _message("u2", "user", content="next"),
        _message("a3", "assistant", content="answer"),
    ]

    assert _tool_pairing_balanced_cuts(messages) == [1, 3, 4, 5, 6]
    prefix, tail, through_id, source_ids = _select_compaction_region(messages, 3)

    assert [message["id"] for message in prefix] == ["u1", "a1", "t1"]
    assert [message["id"] for message in tail] == ["a2", "u2", "a3"]
    assert through_id == "t1"
    assert source_ids == ["u1", "a1", "t1"]


def test_compaction_prefers_completed_assistant_turn():
    messages = [
        _message("u1", "user"),
        _message("a1", "assistant"),
        _message("u2", "user"),
        _message("a2", "assistant"),
        _message("u3", "user"),
        _message("a3", "assistant"),
    ]

    prefix, tail, through_id, _ = _select_compaction_region(messages, 3)

    assert [message["id"] for message in prefix] == ["u1", "a1"]
    assert [message["id"] for message in tail] == ["u2", "a2", "u3", "a3"]
    assert through_id == "a1"


def test_checkpoint_is_not_applied_to_a_different_branch():
    state = {
        "summary": "checkpoint",
        "through_message_id": "a2",
        "source_message_ids": ["u1", "a1", "u2", "a2"],
    }
    branched_messages = [
        _message("u1", "user"),
        _message("a1-alternate", "assistant"),
        _message("u2", "user"),
        _message("a2", "assistant"),
        _message("u3", "user"),
    ]

    applied, changed = apply_context_checkpoint(branched_messages, state)

    assert changed is False
    assert applied is branched_messages


def test_checkpoint_replaces_only_the_recorded_branch_prefix():
    state = {
        "summary": "checkpoint",
        "through_message_id": "a2",
        "source_message_ids": ["u1", "a1", "u2", "a2"],
    }
    messages = [
        _message("system", "system", content="rules"),
        _message("u1", "user"),
        _message("a1", "assistant"),
        _message("u2", "user"),
        _message("a2", "assistant"),
        _message("u3", "user", content="continue"),
    ]

    applied, changed = apply_context_checkpoint(messages, state)

    assert changed is True
    assert applied[0] == messages[0]
    assert applied[1]["role"] == "user"
    assert "checkpoint" in applied[1]["content"]
    assert applied[2] == messages[-1]


def test_checkpoint_with_cumulative_source_ids_applies_after_recompaction():
    state = {
        "summary": "new checkpoint",
        "through_message_id": "a2",
        "source_message_ids": ["u1", "a1", "u2", "a2"],
    }
    messages = [
        _message("u1", "user"),
        _message("a1", "assistant"),
        _message("u2", "user"),
        _message("a2", "assistant"),
        _message("u3", "user"),
    ]

    applied, changed = apply_context_checkpoint(messages, state)

    assert changed is True
    assert applied[-1] == messages[-1]


def test_checkpoint_application_is_idempotent():
    state = {
        "summary": "checkpoint",
        "through_message_id": "a1",
        "source_message_ids": ["u1", "a1"],
    }
    messages = [
        _message("u1", "user"),
        _message("a1", "assistant"),
        _message("u2", "user"),
    ]

    applied, changed = apply_context_checkpoint(messages, state)
    applied_again, changed_again = apply_context_checkpoint(applied, state)

    assert changed is True
    assert changed_again is True
    assert applied_again is applied


def test_forced_compaction_can_recompact_an_applied_checkpoint(monkeypatch):
    monkeypatch.setattr(agent_context, "AGENT_CONTEXT_KEEP_RECENT_MESSAGES", 10)
    state = {
        "summary": "old checkpoint",
        "through_message_id": "a2",
        "source_message_ids": ["u1", "a1", "u2", "a2"],
    }
    messages = [
        _message("u1", "user"),
        _message("a1", "assistant"),
        _message("u2", "user"),
        _message("a2", "assistant"),
        _message("u3", "user"),
        _message("a3", "assistant"),
        _message("u4", "user"),
        _message("a4", "assistant"),
        _message("u5", "user"),
    ]
    applied, _ = apply_context_checkpoint(messages, state)

    regular = _select_compaction_region_for_attempt(applied, force=False)
    prefix, tail, through_id, source_ids = _select_compaction_region_for_attempt(
        applied, force=True
    )

    assert regular[0] == []
    assert through_id == "a3"
    assert source_ids == ["u3", "a3"]
    assert any("old checkpoint" in message.get("content", "") for message in prefix)
    assert [message.get("id") for message in tail] == ["u4", "a4", "u5"]


@pytest.mark.parametrize(
    "provider_error",
    [
        JSONResponse(
            status_code=400,
            content={
                "error": {
                    "type": "invalid_request_error",
                    "code": "context_length_exceeded",
                    "message": "This model's maximum context length was exceeded.",
                }
            },
        ),
        {
            "error": {
                "type": "invalid_request_error",
                "message": (
                    "This model's maximum context length is 65536 tokens, "
                    "but the request contained 70000 tokens."
                ),
            }
        },
        {
            "type": "error",
            "error": {
                "type": "invalid_request_error",
                "message": "prompt is too long: 201000 tokens > 200000 maximum",
            },
        },
        JSONResponse(
            status_code=400,
            content={
                "error": {
                    "code": 400,
                    "status": "INVALID_ARGUMENT",
                    "message": (
                        "The input token count (1048577) exceeds the maximum "
                        "number of tokens allowed (1048576)."
                    ),
                }
            },
        ),
        {"error": {"code": "CONTEXT_WINDOW_EXCEEDED", "message": "too large"}},
        {"error": {"message": "context-window-overflowed"}},
        {"error": {"message": "input is too long for this model"}},
        {"error": {"message": "request too large for model context"}},
    ],
    ids=[
        "openai",
        "deepseek",
        "anthropic",
        "gemini",
        "canonical-code",
        "hyphenated-code",
        "input-too-long",
        "request-too-large",
    ],
)
def test_context_overflow_provider_formats_are_detected(provider_error):
    assert is_context_overflow_error(provider_error) is True


@pytest.mark.parametrize(
    "response",
    [
        JSONResponse(
            status_code=429,
            content={
                "error": {
                    "status": "RESOURCE_EXHAUSTED",
                    "message": "Quota exceeded. Try again later.",
                }
            },
        ),
        JSONResponse(
            status_code=400,
            content={
                "error": {
                    "type": "invalid_request_error",
                    "message": "max_tokens must be greater than zero",
                }
            },
        ),
        {"error": {"message": "input exceeds maximum allowed value"}},
        {"error": {"message": "context window size must be positive"}},
        {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "tool_calls": [{"id": "call-1", "function": {"name": "x"}}],
                    },
                    "finish_reason": "tool_calls",
                }
            ]
        },
        {
            "choices": [
                {
                    "message": {"role": "assistant", "content": "partial"},
                    "finish_reason": "length",
                }
            ]
        },
    ],
    ids=[
        "quota",
        "ordinary-400",
        "generic-maximum",
        "context-configuration",
        "tool-call",
        "output-token-limit",
    ],
)
def test_non_context_errors_and_successes_are_not_detected(response):
    assert is_context_overflow_error(response) is False


def test_context_overflow_is_retried_once_per_provider_call(monkeypatch):
    from open_webui.utils import middleware

    class UncopyableRuntimeObject:
        def __deepcopy__(self, memo):
            raise AssertionError("runtime metadata must not be deep-copied")

    compactions = []
    provider_failures = []
    provider_requests = []

    async def compact(request, form_data, user, metadata, model, *, force=False):
        compactions.append(force)
        form_data["messages"] = [{"role": "user", "content": "checkpoint"}]
        return form_data, {"status": "completed"}

    async def generate(request, form_data, user, *, bypass_system_prompt=False):
        provider_requests.append((form_data, bypass_system_prompt))
        return {"choices": [{"message": {"content": "ok"}}]}

    monkeypatch.setattr(middleware, "maybe_compact_agent_context", compact)
    monkeypatch.setattr(middleware, "generate_chat_completion", generate)
    monkeypatch.setattr(
        middleware,
        "record_provider_failed",
        lambda metadata, **values: provider_failures.append(values),
    )
    monkeypatch.setattr(
        middleware,
        "next_provider_step",
        lambda metadata, *, purpose, request_payload: ("retry-call", 1, 3),
    )

    metadata = {
        "agent_run_id": "run-1",
        "runtime_object": UncopyableRuntimeObject(),
    }
    form_data = {
        "model": "provider-model",
        "messages": [{"id": "u1", "role": "user", "content": "original"}],
        "metadata": metadata,
    }
    overflow = JSONResponse(
        status_code=400,
        content={"error": {"code": "context_length_exceeded"}},
    )

    result = asyncio.run(
        middleware.maybe_retry_agent_context_overflow(
            object(),
            overflow,
            form_data,
            object(),
            metadata,
            {},
            ("initial-call", 1, 1),
        )
    )
    second_result = asyncio.run(
        middleware.maybe_retry_agent_context_overflow(
            object(),
            overflow,
            form_data,
            object(),
            metadata,
            {},
            ("second-call", 1, 4),
        )
    )
    duplicate_result = asyncio.run(
        middleware.maybe_retry_agent_context_overflow(
            object(),
            overflow,
            form_data,
            object(),
            metadata,
            {},
            ("second-call", 1, 4),
        )
    )

    assert result is not None
    response, retry_form_data, retry_call = result
    assert response["choices"][0]["message"]["content"] == "ok"
    assert retry_form_data["messages"][0]["content"] == "checkpoint"
    assert retry_call == ("retry-call", 1, 3)
    assert form_data["messages"][0]["content"] == "original"
    assert second_result is not None
    assert duplicate_result is None
    assert compactions == [True, True]
    assert provider_requests[0][1] is True
    assert provider_failures[0]["retryable"] is True
    assert metadata["_agent_context_overflow_retry_calls"] == [
        "initial-call",
        "second-call",
    ]


@pytest.mark.parametrize(
    "event",
    [
        {"error": {"code": "provider_error", "message": "failed"}},
        {"type": "error", "message": "failed"},
        {"type": "response.failed", "response": {"error": {"message": "failed"}}},
        {"type": "response.incomplete", "response": {"status": "incomplete"}},
    ],
)
def test_agent_provider_stream_terminal_errors_are_not_completion(event):
    from open_webui.utils.middleware import (
        ProviderStreamError,
        _inspect_provider_stream_event,
    )

    with pytest.raises(ProviderStreamError):
        _inspect_provider_stream_event(event, has_provider_output=False)


def test_context_stream_error_is_retry_safe_only_before_provider_output():
    from open_webui.utils.middleware import (
        ProviderStreamError,
        _inspect_provider_stream_event,
    )

    failure = {"error": {"code": "context_length_exceeded"}}
    with pytest.raises(ProviderStreamError) as before_output:
        _inspect_provider_stream_event(failure, has_provider_output=False)
    with pytest.raises(ProviderStreamError) as after_output:
        _inspect_provider_stream_event(failure, has_provider_output=True)

    assert before_output.value.retry_safe is True
    assert after_output.value.retry_safe is False


def test_agent_provider_stream_requires_explicit_completion_marker():
    from open_webui.utils.middleware import (
        ProviderStreamError,
        _require_agent_stream_completion,
    )

    with pytest.raises(ProviderStreamError, match="completion marker"):
        _require_agent_stream_completion({"agent_run_id": "run-1"}, False)

    _require_agent_stream_completion({"agent_run_id": "run-1"}, True)
    _require_agent_stream_completion({}, False)


def test_non_streaming_tool_calls_execute_until_final_response(monkeypatch):
    from open_webui.utils import middleware

    tool_invocations = []
    provider_requests = []

    async def tool(query):
        tool_invocations.append(query)
        return f"result:{query}"

    async def generate(_request, form_data, _user, *, bypass_system_prompt=False):
        provider_requests.append(form_data)
        assert bypass_system_prompt is True
        return {
            "id": "resp-final",
            "choices": [{"message": {"role": "assistant", "content": "final answer"}}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 2},
        }

    async def emit(_event, **_kwargs):
        return None

    async def terminal_event(*_args, **_kwargs):
        return None

    monkeypatch.setattr(middleware, "generate_chat_completion", generate)
    monkeypatch.setattr(
        middleware,
        "verify_and_trim_messages",
        lambda _model, messages, **_kwargs: {
            "messages": messages,
            "truncated": False,
        },
    )
    monkeypatch.setattr(
        middleware,
        "process_tool_result",
        lambda *_args, **_kwargs: (_args[2], [], []),
    )
    monkeypatch.setattr(middleware, "terminal_event_handler", terminal_event)

    metadata = {
        "tools": {
            "search": {
                "callable": tool,
                "spec": {
                    "parameters": {
                        "type": "object",
                        "properties": {"query": {"type": "string"}},
                    }
                },
            }
        }
    }
    form_data = {
        "model": "provider-model",
        "messages": [{"role": "user", "content": "find it"}],
        "metadata": metadata,
    }
    initial = {
        "id": "resp-tool",
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-1",
                            "type": "function",
                            "function": {
                                "name": "search",
                                "arguments": '{"query":"needle"}',
                            },
                        }
                    ],
                }
            }
        ],
        "usage": {"prompt_tokens": 2, "completion_tokens": 1},
    }
    ctx = {
        "request": object(),
        "form_data": form_data,
        "user": object(),
        "model": {},
        "metadata": metadata,
        "event_emitter": emit,
        "event_caller": emit,
    }

    _, completed = asyncio.run(
        middleware.complete_non_streaming_tool_calls(initial, initial, ctx)
    )

    assert tool_invocations == ["needle"]
    assert completed["choices"][0]["message"]["content"] == "final answer"
    assert any(
        item.get("type") == "function_call_output" for item in completed["output"]
    )
    followup_messages = provider_requests[0]["messages"]
    assert any(message.get("tool_call_id") == "call-1" for message in followup_messages)


def test_completed_agent_job_is_replayed_without_tool_side_effect(monkeypatch):
    from open_webui.utils import middleware

    invocations = []

    async def tool():
        invocations.append(True)
        return "should not run"

    async def emit(_event, **_kwargs):
        return None

    completed_job = SimpleNamespace(
        finished_at=1,
        status="completed",
        result={"output": "cached", "files": [{"id": "file-1"}]},
        error=None,
    )
    monkeypatch.setattr(
        middleware, "record_tool_call", lambda *_args, **_kwargs: completed_job
    )

    metadata = {
        "agent_run_id": "run-1",
        "tools": {
            "side_effect": {
                "callable": tool,
                "spec": {"parameters": {"type": "object", "properties": {}}},
            }
        },
    }
    results = asyncio.run(
        middleware.execute_native_tool_calls(
            object(),
            {"messages": []},
            object(),
            metadata,
            emit,
            emit,
            [
                {
                    "id": "call-1",
                    "function": {"name": "side_effect", "arguments": "{}"},
                }
            ],
        )
    )

    assert invocations == []
    assert results == [
        {
            "tool_call_id": "call-1",
            "content": "cached",
            "files": [{"id": "file-1"}],
        }
    ]


def test_grok_tool_followup_preserves_previous_response_anchor():
    from open_webui.utils import middleware
    from open_webui.utils.misc import convert_output_to_messages

    response = {
        "provider_response_id": "resp-grok-1",
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-1",
                            "function": {"name": "search", "arguments": "{}"},
                        }
                    ],
                }
            }
        ],
    }
    output, _, _ = middleware.response_output_items(response)
    middleware.append_tool_results(
        output,
        response["choices"][0]["message"]["tool_calls"],
        [{"tool_call_id": "call-1", "content": "done"}],
    )
    messages = convert_output_to_messages(output, raw=True)

    assert messages[0]["role"] == "assistant"
    assert messages[0]["provider_response_id"] == "resp-grok-1"
    assert messages[1]["role"] == "tool"


def test_background_agent_oauth_uses_persisted_session_id():
    from open_webui.utils import middleware

    calls = []

    class OAuthManager:
        async def get_oauth_token(self, user_id, session_id):
            calls.append((user_id, session_id))
            return {"access_token": "token"}

    request = SimpleNamespace(
        state=SimpleNamespace(oauth_session_id="oauth-session"),
        cookies={},
        app=SimpleNamespace(state=SimpleNamespace(oauth_manager=OAuthManager())),
    )
    user = SimpleNamespace(id="user-a")

    token = asyncio.run(middleware.get_system_oauth_token(request, user))

    assert token == {"access_token": "token"}
    assert calls == [("user-a", "oauth-session")]
