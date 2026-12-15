import json

import pytest

from open_webui.utils.openai_responses import iter_responses_events
from open_webui.utils.responses_api import (
    chat_response_to_responses,
    chat_stream_to_responses,
    responses_request_to_chat,
)


@pytest.mark.asyncio
@pytest.mark.parametrize("prefix", ["data: ", ""])
async def test_responses_split_unicode(prefix):
    event = {"delta": "学习曲线 α 🔬"}

    async def chunks():
        for byte in (prefix + json.dumps(event, ensure_ascii=False) + "\n\n").encode():
            yield bytes([byte])

    assert [item async for item in iter_responses_events(chunks())] == [event]


def test_responses_request_maps_messages_tools_and_options():
    payload = {
        "model": "model-1",
        "instructions": "be concise",
        "input": [
            {
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": "hello"}],
            },
            {
                "type": "function_call_output",
                "call_id": "call-1",
                "output": {"ok": True},
            },
        ],
        "tools": [
            {
                "type": "function",
                "name": "lookup",
                "description": "look up a value",
                "parameters": {"type": "object"},
            }
        ],
        "tool_choice": {"type": "function", "name": "lookup"},
        "max_output_tokens": 32,
        "reasoning": {"effort": "high"},
        "metadata": {"trace": "keep"},
    }

    result = responses_request_to_chat(payload)

    assert result["model"] == "model-1"
    assert result["messages"][0] == {"role": "system", "content": "be concise"}
    assert result["messages"][1]["content"] == [{"type": "text", "text": "hello"}]
    assert result["messages"][2] == {
        "role": "tool",
        "tool_call_id": "call-1",
        "content": '{"ok": true}',
    }
    assert result["tools"][0]["function"]["name"] == "lookup"
    assert result["tool_choice"] == {
        "type": "function",
        "function": {"name": "lookup"},
    }
    assert result["max_tokens"] == 32
    assert result["reasoning_effort"] == "high"
    assert result["responses_options"]["metadata"] == {"trace": "keep"}
    assert "stream_options" not in result["responses_options"]


def test_chat_response_preserves_provider_total_without_synthesizing_one():
    result = chat_response_to_responses(
        {
            "id": "chat-1",
            "created": 123,
            "model": "model-1",
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "done",
                        "reasoning_content": "checked",
                    },
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": 10,
                "completion_tokens": 2,
                "input_tokens": 10,
                "output_tokens": 2,
            },
        }
    )

    assert result["object"] == "response"
    assert result["output_text"] == "done"
    assert result["output"][0]["type"] == "reasoning"
    assert result["usage"]["input_tokens"] == 10
    assert result["usage"]["output_tokens"] == 2
    assert "total_tokens" not in result["usage"]


def test_chat_response_flattens_content_parts_for_output_text():
    result = chat_response_to_responses(
        {
            "id": "chat-parts",
            "model": "model-1",
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": [
                            {"type": "text", "text": "first"},
                            {"type": "text", "text": " second"},
                        ],
                    }
                }
            ],
        }
    )

    assert result["output_text"] == "first second"
    assert result["output"][0]["content"][0]["text"] == "first second"


def test_chat_response_projects_caller_owned_tool_calls_without_tool_outputs():
    result = chat_response_to_responses(
        {
            "id": "chat-tool",
            "created": 123,
            "model": "model-1",
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call-1",
                                "type": "function",
                                "function": {
                                    "name": "lookup",
                                    "arguments": '{"q":"x"}',
                                },
                            }
                        ],
                    },
                    "finish_reason": "tool_calls",
                }
            ],
            "usage": {},
        }
    )

    assert result["stop_reason"] == "tool_calls"
    assert result["output"] == [
        {
            "type": "function_call",
            "id": "call-1",
            "call_id": "call-1",
            "name": "lookup",
            "arguments": '{"q":"x"}',
            "status": "completed",
        }
    ]
    assert result["output_text"] == ""


@pytest.mark.asyncio
async def test_chat_stream_emits_responses_lifecycle_and_deltas():
    async def source():
        yield b'data: {"id":"chat-1","choices":[{"delta":{"content":"OK"},"finish_reason":null}]}\n\n'
        yield b'data: {"id":"chat-1","choices":[{"delta":{},"finish_reason":"stop"}],"usage":{"prompt_tokens":3,"completion_tokens":1}}\n\n'
        yield b"data: [DONE]\n\n"

    frames = []
    async for chunk in chat_stream_to_responses(source(), model="model-1"):
        frames.extend(chunk.decode().strip().split("\n\n"))

    events = [json.loads(frame.split("data:", 1)[1].strip()) for frame in frames if "data:" in frame]
    assert events[0]["type"] == "response.created"
    assert any(event["type"] == "response.output_text.delta" and event["delta"] == "OK" for event in events)
    completed = [event for event in events if event["type"] == "response.completed"]
    assert len(completed) == 1
    assert completed[0]["response"]["id"] == events[0]["response"]["id"]
    assert completed[0]["response"]["output_text"] == "OK"
    assert completed[0]["response"]["usage"]["input_tokens"] == 3


@pytest.mark.asyncio
async def test_chat_stream_projects_function_call_deltas_and_no_fake_message():
    async def source():
        yield b'data: {"id":"chat-tool","choices":[{"delta":{"tool_calls":[{"index":0,"id":"call-1","type":"function","function":{"name":"lookup","arguments":"{\\"q\\":\\"x\\"}"}}]},"finish_reason":null}]}' + b"\n\n"
        yield b'data: {"id":"chat-tool","choices":[{"delta":{},"finish_reason":"tool_calls"}]}' + b"\n\n"
        yield b"data: [DONE]\n\n"

    events = []
    async for chunk in chat_stream_to_responses(source(), model="model-1"):
        for frame in chunk.decode().strip().split("\n\n"):
            if "data:" in frame:
                events.append(json.loads(frame.split("data:", 1)[1].strip()))

    assert any(event["type"] == "response.function_call_arguments.delta" for event in events)
    completed = next(event for event in events if event["type"] == "response.completed")
    assert completed["response"]["stop_reason"] == "tool_calls"
    assert [item["type"] for item in completed["response"]["output"]] == ["function_call"]


def test_streaming_responses_force_provider_usage_projection():
    result = responses_request_to_chat(
        {"model": "model-1", "input": "hello", "stream": True}
    )

    assert result["stream_options"] == {"include_usage": True}


@pytest.mark.asyncio
async def test_chat_stream_accepts_crlf_and_preserves_provider_cost():
    async def source():
        yield (
            'data: {"choices":[{"delta":{"content":"OK"}}]}\r\n\r\n'
            'data: {"choices":[{"delta":{},"finish_reason":"stop"}],'
            '"usage":{"prompt_tokens":2,"completion_tokens":1,"total_cost":0.5}}\r\n\r\n'
        )

    events = []
    async for chunk in chat_stream_to_responses(source(), model="model-1"):
        for frame in chunk.decode().strip().split("\n\n"):
            if "data:" in frame:
                events.append(json.loads(frame.split("data:", 1)[1].strip()))

    completed = next(event for event in events if event["type"] == "response.completed")
    assert completed["response"]["output_text"] == "OK"
    assert completed["response"]["usage"]["total_cost"] == 0.5


@pytest.mark.asyncio
async def test_stream_response_id_reuses_durable_chat_id_for_follow_up():
    async def source():
        yield b'data: {"id":"chatcmpl-durable","choices":[{"delta":{"content":"first"}}]}\n\n'
        yield b'data: {"id":"chatcmpl-durable","choices":[{"delta":{},"finish_reason":"stop"}]}\n\n'
        yield b"data: [DONE]\n\n"

    events = []
    async for chunk in chat_stream_to_responses(source(), model="model-1"):
        for frame in chunk.decode().strip().split("\n\n"):
            if "data:" in frame:
                events.append(json.loads(frame.split("data:", 1)[1].strip()))

    created = next(event for event in events if event["type"] == "response.created")
    completed = next(event for event in events if event["type"] == "response.completed")
    assert created["response"]["id"] == "chatcmpl-durable"
    assert completed["response"]["id"] == "chatcmpl-durable"
