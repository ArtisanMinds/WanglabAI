import json
import os
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from starlette.requests import Request

os.environ.setdefault("ENABLE_DB_MIGRATIONS", "False")

from open_webui.routers.anthropic import (
    _anthropic_response_to_openai,
    _anthropic_stream_to_openai,
    _openai_messages_to_anthropic,
)
from open_webui.utils.anthropic import (
    convert_anthropic_to_openai_payload,
    convert_openai_to_anthropic_response,
    openai_stream_to_anthropic_stream,
)
from open_webui.utils.anthropic_replay import (
    ANTHROPIC_REPLAY_FIELD,
    ANTHROPIC_REPLAY_OUTPUT_TYPE,
    strip_anthropic_private_fields,
)
from open_webui.utils.misc import convert_output_to_messages
from open_webui.utils.middleware import non_streaming_chat_response_handler

THINKING_BLOCK = {
    "type": "thinking",
    "thinking": "Use the weather tool.",
    "signature": "sig-part-1sig-part-2",
}
REDACTED_BLOCK = {
    "type": "redacted_thinking",
    "data": "encrypted-reasoning",
}


class _ChunkedContent:
    def __init__(self, payload: bytes):
        self.payload = payload

    async def iter_any(self):
        split_points = (7, 41, 103, 211, len(self.payload))
        start = 0
        for end in split_points:
            if end > start:
                yield self.payload[start:end]
            start = end


class _FakeResponse:
    def __init__(self, events: list[dict]):
        payload = b"".join(
            f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode()
            for event in events
        )
        self.content = _ChunkedContent(payload)


def _openai_stream_payloads(chunks: list[bytes]) -> list[dict]:
    payloads = []
    for chunk in chunks:
        data = chunk.decode().strip()
        if not data.startswith("data:") or data == "data: [DONE]":
            continue
        payloads.append(json.loads(data.removeprefix("data:").strip()))
    return payloads


@pytest.mark.asyncio
async def test_stream_preserves_fragmented_signature_and_redacted_thinking():
    response = _FakeResponse(
        [
            {
                "type": "message_start",
                "message": {"usage": {"input_tokens": 12}},
            },
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "thinking", "thinking": ""},
            },
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "thinking_delta", "thinking": "Use the "},
            },
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "thinking_delta", "thinking": "weather tool."},
            },
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "signature_delta", "signature": "sig-part-1"},
            },
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "signature_delta", "signature": "sig-part-2"},
            },
            {"type": "content_block_stop", "index": 0},
            {
                "type": "content_block_start",
                "index": 1,
                "content_block": REDACTED_BLOCK,
            },
            {"type": "content_block_stop", "index": 1},
            {
                "type": "content_block_start",
                "index": 2,
                "content_block": {
                    "type": "tool_use",
                    "id": "toolu_weather",
                    "name": "weather",
                    "input": {},
                },
            },
            {
                "type": "content_block_delta",
                "index": 2,
                "delta": {
                    "type": "input_json_delta",
                    "partial_json": '{"city":"Shanghai"}',
                },
            },
            {"type": "content_block_stop", "index": 2},
            {
                "type": "message_delta",
                "delta": {"stop_reason": "tool_use"},
                "usage": {"output_tokens": 20},
            },
            {"type": "message_stop"},
        ]
    )

    chunks = [
        chunk async for chunk in _anthropic_stream_to_openai(response, "claude-test")
    ]
    payloads = _openai_stream_payloads(chunks)
    final_delta = next(
        payload["choices"][0]["delta"]
        for payload in payloads
        if payload.get("choices")
        and ANTHROPIC_REPLAY_FIELD in payload["choices"][0]["delta"]
    )

    assert final_delta[ANTHROPIC_REPLAY_FIELD] == {
        "version": 1,
        "thinking_blocks": [THINKING_BLOCK, REDACTED_BLOCK],
        "tool_call_ids": ["toolu_weather"],
    }
    assert final_delta.get("content") is None
    assert payloads[-1]["choices"][0]["finish_reason"] == "tool_calls"


@pytest.mark.asyncio
async def test_anthropic_compatibility_stream_restores_signature_events_in_order():
    response = _FakeResponse(
        [
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "thinking", "thinking": ""},
            },
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "thinking_delta", "thinking": "Think."},
            },
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "signature_delta", "signature": "opaque-sig"},
            },
            {"type": "content_block_stop", "index": 0},
            {
                "type": "content_block_start",
                "index": 1,
                "content_block": REDACTED_BLOCK,
            },
            {"type": "content_block_stop", "index": 1},
            {
                "type": "content_block_start",
                "index": 2,
                "content_block": {
                    "type": "tool_use",
                    "id": "toolu_weather",
                    "name": "weather",
                    "input": {},
                },
            },
            {
                "type": "content_block_delta",
                "index": 2,
                "delta": {"type": "input_json_delta", "partial_json": "{}"},
            },
            {"type": "content_block_stop", "index": 2},
            {
                "type": "message_delta",
                "delta": {"stop_reason": "tool_use"},
                "usage": {"output_tokens": 8},
            },
            {"type": "message_stop"},
        ]
    )
    openai_chunks = [
        chunk async for chunk in _anthropic_stream_to_openai(response, "claude-test")
    ]

    async def openai_stream():
        for chunk in openai_chunks:
            yield chunk

    converted = [
        chunk
        async for chunk in openai_stream_to_anthropic_stream(
            openai_stream(), "claude-test"
        )
    ]
    events = []
    for chunk in converted:
        for line in chunk.decode().splitlines():
            if line.startswith("data:"):
                events.append(json.loads(line.removeprefix("data:").strip()))

    block_events = [
        event for event in events if event.get("type", "").startswith("content_block_")
    ]
    assert block_events[:7] == [
        {
            "type": "content_block_start",
            "index": 0,
            "content_block": {"type": "thinking", "thinking": ""},
        },
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "thinking_delta", "thinking": "Think."},
        },
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "signature_delta", "signature": "opaque-sig"},
        },
        {"type": "content_block_stop", "index": 0},
        {
            "type": "content_block_start",
            "index": 1,
            "content_block": REDACTED_BLOCK,
        },
        {"type": "content_block_stop", "index": 1},
        {
            "type": "content_block_start",
            "index": 2,
            "content_block": {
                "type": "tool_use",
                "id": "toolu_weather",
                "name": "weather",
                "input": {},
            },
        },
    ]


def test_hidden_output_rebuilds_provider_replay_without_visible_duplication():
    output = [
        {
            "type": "reasoning",
            "content": [{"type": "output_text", "text": THINKING_BLOCK["thinking"]}],
            "start_tag": "<think>",
            "end_tag": "</think>",
        },
        {
            "type": ANTHROPIC_REPLAY_OUTPUT_TYPE,
            "replay": {
                "version": 1,
                "thinking_blocks": [THINKING_BLOCK, REDACTED_BLOCK],
                "tool_call_ids": ["toolu_weather"],
            },
        },
        {
            "type": "function_call",
            "call_id": "toolu_weather",
            "name": "weather",
            "arguments": '{"city":"Shanghai"}',
        },
        {
            "type": "function_call_output",
            "call_id": "toolu_weather",
            "output": [{"type": "input_text", "text": "24 C"}],
        },
    ]

    messages = convert_output_to_messages(output, raw=True)

    assert messages[0]["content"] == "<think>Use the weather tool.</think>"
    assert messages[0][ANTHROPIC_REPLAY_FIELD]["visible_content"] == ""
    assert messages[0][ANTHROPIC_REPLAY_FIELD]["thinking_blocks"] == [
        THINKING_BLOCK,
        REDACTED_BLOCK,
    ]
    assert messages[1] == {
        "role": "tool",
        "tool_call_id": "toolu_weather",
        "content": "24 C",
    }


@pytest.mark.asyncio
async def test_replay_is_restored_before_tool_use_and_result():
    openai_messages = [
        {
            "role": "assistant",
            "content": "<think>This tagged copy must not be replayed.</think>",
            "tool_calls": [
                {
                    "id": "toolu_weather",
                    "type": "function",
                    "function": {
                        "name": "weather",
                        "arguments": '{"city":"Shanghai"}',
                    },
                }
            ],
            ANTHROPIC_REPLAY_FIELD: {
                "version": 1,
                "thinking_blocks": [THINKING_BLOCK, REDACTED_BLOCK],
                "tool_call_ids": ["toolu_weather"],
                "visible_content": "",
            },
        },
        {"role": "tool", "tool_call_id": "toolu_weather", "content": "24 C"},
    ]

    _, messages = await _openai_messages_to_anthropic(openai_messages)

    assert messages == [
        {
            "role": "assistant",
            "content": [
                THINKING_BLOCK,
                REDACTED_BLOCK,
                {
                    "type": "tool_use",
                    "id": "toolu_weather",
                    "name": "weather",
                    "input": {"city": "Shanghai"},
                },
            ],
        },
        {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "toolu_weather",
                    "content": "24 C",
                }
            ],
        },
    ]


def test_non_streaming_and_anthropic_compatibility_round_trip_replay():
    anthropic_response = {
        "id": "msg_1",
        "model": "claude-test",
        "stop_reason": "tool_use",
        "content": [
            THINKING_BLOCK,
            REDACTED_BLOCK,
            {
                "type": "tool_use",
                "id": "toolu_weather",
                "name": "weather",
                "input": {"city": "Shanghai"},
            },
        ],
        "usage": {"input_tokens": 12, "output_tokens": 20},
    }

    openai_response = _anthropic_response_to_openai(anthropic_response, "claude-test")
    message = openai_response["choices"][0]["message"]
    assert message[ANTHROPIC_REPLAY_FIELD]["thinking_blocks"] == [
        THINKING_BLOCK,
        REDACTED_BLOCK,
    ]

    converted_response = convert_openai_to_anthropic_response(
        openai_response, "claude-test"
    )
    assert converted_response["content"] == anthropic_response["content"]

    converted_request = convert_anthropic_to_openai_payload(
        {
            "model": "claude-test",
            "messages": [
                {"role": "assistant", "content": anthropic_response["content"]}
            ],
        }
    )
    converted_message = converted_request["messages"][0]
    assert converted_message[ANTHROPIC_REPLAY_FIELD]["thinking_blocks"] == [
        THINKING_BLOCK,
        REDACTED_BLOCK,
    ]

    streamed_request = convert_anthropic_to_openai_payload(
        {
            "model": "claude-test",
            "stream": True,
            "messages": [{"role": "user", "content": "hello"}],
        }
    )
    assert streamed_request["stream_options"] == {"include_usage": True}


def test_non_streaming_harness_reasoning_becomes_anthropic_thinking():
    converted = convert_openai_to_anthropic_response(
        {
            "id": "chatcmpl-harness",
            "model": "model-1",
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "reasoning_content": "Check the workspace first.",
                        "content": "The report is ready.",
                    },
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        },
        "model-1",
    )

    assert converted["content"] == [
        {"type": "thinking", "thinking": "Check the workspace first."},
        {"type": "text", "text": "The report is ready."},
    ]


@pytest.mark.asyncio
async def test_harness_stream_error_stays_an_anthropic_error():
    async def stream():
        yield (
            'data: {"error":{"message":"Harness failed",'
            '"type":"agent_runtime_error"}}\n\n'
        ).encode()
        yield b"data: [DONE]\n\n"

    converted = [
        chunk
        async for chunk in openai_stream_to_anthropic_stream(stream(), "model-1")
    ]
    text = b"".join(converted).decode()

    assert 'event: error\ndata: {"type": "error"' in text
    assert '"message": "Harness failed"' in text
    assert "event: message_stop" not in text


@pytest.mark.asyncio
async def test_harness_stream_reassembles_frames_with_anthropic_delta_usage():
    payload = (
        'data: {"choices":[{"delta":{"reasoning_content":"Check."},'
        '"finish_reason":null}]}\n\n'
        'data: {"choices":[{"delta":{"content":"Done."},'
        '"finish_reason":"stop"}]}\n\n'
        'data: {"choices":[],"usage":{"prompt_tokens":10,'
        '"completion_tokens":3,"prompt_tokens_details":'
        '{"cached_tokens":4,"cached_tokens_write":2}}}\n\n'
        "data: [DONE]\n\n"
    ).encode()

    start = 0

    async def stream():
        nonlocal start
        for end in (9, 37, 81, 143, len(payload)):
            if end > start:
                yield payload[start:end]
            start = end

    converted = [
        chunk
        async for chunk in openai_stream_to_anthropic_stream(stream(), "model-1")
    ]
    events = [
        json.loads(line.removeprefix("data:").strip())
        for line in b"".join(converted).decode().splitlines()
        if line.startswith("data:")
    ]

    assert any(
        event.get("delta") == {"type": "thinking_delta", "thinking": "Check."}
        for event in events
    )
    message_delta = next(event for event in events if event["type"] == "message_delta")
    assert message_delta["usage"] == {"output_tokens": 3}
    assert events[-1]["type"] == "message_stop"


@pytest.mark.asyncio
async def test_stream_transport_failure_is_not_reported_as_success():
    async def stream():
        yield b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n'
        raise RuntimeError("transport closed")

    converted = [
        chunk
        async for chunk in openai_stream_to_anthropic_stream(stream(), "model-1")
    ]
    text = b"".join(converted).decode()

    assert '"type": "error"' in text
    assert '"message": "transport closed"' in text
    assert "event: message_stop" not in text


def test_private_replay_is_removed_before_non_anthropic_forwarding():
    messages = [
        {
            "role": "assistant",
            "content": "answer",
            ANTHROPIC_REPLAY_FIELD: {
                "version": 1,
                "thinking_blocks": [THINKING_BLOCK],
            },
            "_anthropic_stream_event": {"type": "content_block_stop"},
        }
    ]

    strip_anthropic_private_fields(messages)

    assert messages == [{"role": "assistant", "content": "answer"}]


@pytest.mark.asyncio
async def test_non_streaming_handler_does_not_emit_private_replay_fields():
    replay = {
        "version": 1,
        "thinking_blocks": [THINKING_BLOCK],
        "visible_content": "answer",
    }
    response = {
        "id": "msg_1",
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": "answer",
                    ANTHROPIC_REPLAY_FIELD: replay,
                    "_anthropic_stream_event": {"type": "content_block_stop"},
                }
            }
        ],
    }
    emitted: list[dict] = []

    async def emit(event: dict) -> None:
        emitted.append(json.loads(json.dumps(event)))

    ctx = {
        "request": Request({"type": "http", "method": "POST", "path": "/api/chat/completions", "headers": []}),
        "form_data": {"model": "claude-test", "messages": []},
        "user": SimpleNamespace(id="user-1"),
        "metadata": {"chat_id": "", "message_id": "message-1"},
        "tasks": None,
        "events": [],
        "event_emitter": emit,
        "is_image_model": False,
    }

    with patch(
        "open_webui.utils.middleware.process_assistant_output_images",
        return_value=False,
    ):
        result = await non_streaming_chat_response_handler(response, ctx)

    raw_completion = next(
        event
        for event in emitted
        if event.get("type") == "chat:completion"
        and isinstance(event.get("data"), dict)
        and event["data"].get("choices")
    )
    emitted_message = raw_completion["data"]["choices"][0]["message"]
    returned_message = result["choices"][0]["message"]
    assert ANTHROPIC_REPLAY_FIELD not in emitted_message
    assert "_anthropic_stream_event" not in emitted_message
    assert ANTHROPIC_REPLAY_FIELD not in returned_message
    assert "_anthropic_stream_event" not in returned_message

    final_completion = emitted[-1]["data"]
    assert final_completion["done"] is True
    assert final_completion["content"] == "answer"
    assert any(
        item.get("type") == "message"
        and item.get("content") == [{"type": "output_text", "text": "answer"}]
        for item in final_completion["output"]
    )
    assert any(
        item.get("type") == ANTHROPIC_REPLAY_OUTPUT_TYPE
        for item in final_completion["output"]
    )
