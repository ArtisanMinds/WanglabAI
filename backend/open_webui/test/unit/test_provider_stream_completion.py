import asyncio
import json
import os

os.environ.setdefault("ENABLE_DB_MIGRATIONS", "False")

from open_webui.routers.anthropic import (
    _anthropic_response_to_openai,
    _anthropic_stream_to_openai,
)
from open_webui.routers.gemini import (
    _gemini_response_to_openai,
    _gemini_stream_to_openai,
)


class _ChunkedContent:
    def __init__(self, payload: bytes):
        self.payload = payload

    async def iter_any(self):
        for start in range(0, len(self.payload), 17):
            yield self.payload[start : start + 17]


class _FakeResponse:
    def __init__(self, events: list[dict]):
        payload = b"".join(
            f"data: {json.dumps(event)}\n\n".encode() for event in events
        )
        self.content = _ChunkedContent(payload)


def _collect(converter, events: list[dict]) -> list[bytes]:
    async def collect():
        return [chunk async for chunk in converter(_FakeResponse(events), "test-model")]

    return asyncio.run(collect())


def _payloads(chunks: list[bytes]) -> tuple[list[dict], bool]:
    payloads = []
    done = False
    for chunk in chunks:
        data = chunk.decode().strip()
        if data == "data: [DONE]":
            done = True
        elif data.startswith("data:"):
            payloads.append(json.loads(data.removeprefix("data:").strip()))
    return payloads, done


def test_responses_stream_preserves_returned_model_instead_of_requested_alias():
    from open_webui.utils.openai_responses import responses_events_to_chat_completions_sse

    async def collect():
        async def events():
            yield {"type": "response.created", "response": {"id": "resp-image", "model": "actual-provider-model"}}
            yield {"type": "response.output_text.delta", "delta": "image ready"}
            yield {"type": "response.completed", "response": {
                "id": "resp-image", "model": "final-provider-model", "output": [],
                "usage": {"input_tokens": 2, "output_tokens": 3},
            }}

        return [chunk async for chunk in responses_events_to_chat_completions_sse(events(), model_id="configured-alias")]

    payloads, done = _payloads(asyncio.run(collect()))
    assert done
    assert payloads[0]["model"] == "actual-provider-model"
    assert payloads[-1]["model"] == "final-provider-model"
    assert all(item["model"] != "configured-alias" for item in payloads)


def test_anthropic_requires_message_stop_before_done():
    chunks = _collect(
        _anthropic_stream_to_openai,
        [
            {
                "type": "message_delta",
                "delta": {"stop_reason": "end_turn"},
                "usage": {"output_tokens": 3},
            }
        ],
    )
    payloads, done = _payloads(chunks)

    assert done is False
    assert payloads[-1]["error"] == {
        "message": "Anthropic stream ended before message_stop",
        "type": "upstream_stream_incomplete",
    }


def test_anthropic_upstream_error_does_not_emit_done():
    chunks = _collect(
        _anthropic_stream_to_openai,
        [{"type": "error", "error": {"type": "overloaded_error", "message": "busy"}}],
    )
    payloads, done = _payloads(chunks)

    assert done is False
    assert payloads[-1]["error"] == {
        "message": "busy",
        "type": "overloaded_error",
    }


def test_anthropic_message_stop_emits_done():
    chunks = _collect(
        _anthropic_stream_to_openai,
        [
            {
                "type": "message_delta",
                "delta": {"stop_reason": "end_turn"},
                "usage": {"output_tokens": 3},
            },
            {"type": "message_stop"},
        ],
    )
    payloads, done = _payloads(chunks)

    assert done is True
    assert not any("error" in payload for payload in payloads)
    assert payloads[-1]["choices"][0]["finish_reason"] == "stop"


def test_anthropic_usage_is_disjoint_and_does_not_invent_total():
    chunks = _collect(
        _anthropic_stream_to_openai,
        [
            {
                "type": "message_start",
                "message": {
                    "usage": {
                        "input_tokens": 7,
                        "cache_read_input_tokens": 11,
                        "cache_creation_input_tokens": 3,
                    }
                },
            },
            {
                "type": "message_delta",
                "delta": {"stop_reason": "end_turn"},
                "usage": {"output_tokens": 5},
            },
            {"type": "message_stop"},
        ],
    )
    payloads, done = _payloads(chunks)
    usage = next(payload["usage"] for payload in payloads if payload.get("usage"))

    assert done is True
    assert usage["input_tokens"] == 21
    assert usage["uncached_input_tokens"] == 7
    assert usage["cache_read_tokens"] == 11
    assert usage["cache_write_tokens"] == 3
    assert usage["output_tokens"] == 5
    assert usage["provider_usage"] == {
        "input_tokens": 7,
        "cache_read_input_tokens": 11,
        "cache_creation_input_tokens": 3,
        "output_tokens": 5,
    }
    assert "total_tokens" not in usage

    response = _anthropic_response_to_openai(
        {
            "id": "msg-1",
            "content": [{"type": "text", "text": "answer"}],
            "stop_reason": "end_turn",
            "usage": {
                "input_tokens": 7,
                "cache_read_input_tokens": 11,
                "cache_creation_input_tokens": 3,
                "output_tokens": 5,
            },
        },
        "test-model",
    )
    assert response["usage"]["input_tokens"] == 21
    assert response["usage"]["uncached_input_tokens"] == 7
    assert "total_tokens" not in response["usage"]


def test_gemini_requires_explicit_finish_reason_before_done():
    chunks = _collect(
        _gemini_stream_to_openai,
        [{"candidates": [{"content": {"parts": [{"text": "partial"}]}}]}],
    )
    payloads, done = _payloads(chunks)

    assert done is False
    assert payloads[-1]["error"] == {
        "message": "Gemini stream ended before an explicit finish reason",
        "type": "upstream_stream_incomplete",
    }


def test_gemini_unspecified_finish_reason_is_not_success():
    chunks = _collect(
        _gemini_stream_to_openai,
        [
            {
                "candidates": [
                    {
                        "content": {"parts": [{"text": "partial"}]},
                        "finishReason": "FINISH_REASON_UNSPECIFIED",
                    }
                ]
            }
        ],
    )
    payloads, done = _payloads(chunks)

    assert done is False
    assert payloads[-1]["error"]["type"] == "upstream_stream_incomplete"


def test_gemini_upstream_error_does_not_emit_done():
    chunks = _collect(
        _gemini_stream_to_openai,
        [{"error": {"status": "UNAVAILABLE", "message": "try later"}}],
    )
    payloads, done = _payloads(chunks)

    assert done is False
    assert payloads[-1]["error"] == {
        "message": "try later",
        "type": "UNAVAILABLE",
    }


def test_gemini_image_keeps_inline_bytes_returned_identity_and_finish_reason():
    event = {
        "responseId": "image-receipt", "modelVersion": "gemini-image-actual",
        "candidates": [{
            "content": {"parts": [{"inlineData": {"mimeType": "image/png", "data": "aW1hZ2U="}}]},
            "finishReason": "MAX_TOKENS",
        }],
        "usageMetadata": {"promptTokenCount": 3, "candidatesTokenCount": 7},
    }
    response = _gemini_response_to_openai(event, "display-alias")
    assert response["id"] == "image-receipt"
    assert response["model"] == "gemini-image-actual"
    assert response["choices"][0]["finish_reason"] == "length"
    assert "data:image/png;base64,aW1hZ2U=" in response["choices"][0]["message"]["content"]
    payloads, done = _payloads(_collect(_gemini_stream_to_openai, [event]))
    assert done
    assert all(payload["model"] == "gemini-image-actual" for payload in payloads)
    assert all(payload["id"] == "image-receipt" for payload in payloads)
    assert payloads[-1]["choices"][0]["finish_reason"] == "length"
    assert len([payload for payload in payloads if payload.get("usage")]) == 1


def test_gemini_empty_event_does_not_fabricate_zero_usage():
    payloads, done = _payloads(_collect(_gemini_stream_to_openai, [
        {"candidates": [{"content": {"parts": [{"text": "answer"}]}}]},
        {"candidates": [{"finishReason": "STOP"}]},
    ]))
    assert done
    assert not any(payload.get("usage") for payload in payloads)


def test_gemini_thoughts_remain_separate_from_answer_in_both_response_modes():
    event = {
        "candidates": [{
            "content": {"parts": [
                {"thought": True, "text": "First thought. "},
                {"thought": True, "text": "Second thought."},
                {"text": "The answer.", "thoughtSignature": "signed-answer"},
            ]},
            "finishReason": "STOP",
        }],
        "usageMetadata": {
            "promptTokenCount": 3, "candidatesTokenCount": 4,
            "thoughtsTokenCount": 7, "totalTokenCount": 14,
        },
    }
    response = _gemini_response_to_openai(event, "gemini-3.8-flash")
    assert response["choices"][0]["message"] == {
        "role": "assistant", "content": "The answer.",
        "reasoning_content": "First thought. Second thought.",
    }
    payloads, done = _payloads(_collect(_gemini_stream_to_openai, [event]))
    assert done
    deltas = [payload["choices"][0]["delta"] for payload in payloads if payload.get("choices")]
    assert "".join(delta.get("content", "") for delta in deltas) == "The answer."
    assert "".join(delta.get("reasoning_content", "") for delta in deltas) == "First thought. Second thought."
    assert response["usage"]["completion_tokens_details"] == {"reasoning_tokens": 7}
    assert next(payload["usage"] for payload in payloads if payload.get("usage")) == response["usage"]


def test_gemini_explicit_finish_reason_emits_done_and_preserves_semantics():
    chunks = _collect(
        _gemini_stream_to_openai,
        [
            {
                "candidates": [
                    {
                        "content": {"parts": [{"text": "partial"}]},
                        "finishReason": "MAX_TOKENS",
                    }
                ]
            }
        ],
    )
    payloads, done = _payloads(chunks)

    assert done is True
    assert not any("error" in payload for payload in payloads)
    assert payloads[-1]["choices"][0]["finish_reason"] == "length"


def test_gemini_stream_keeps_reasoning_separate_and_does_not_invent_total():
    chunks = _collect(
        _gemini_stream_to_openai,
        [
            {
                "candidates": [{"finishReason": "STOP"}],
                "usageMetadata": {
                    "promptTokenCount": 50,
                    "candidatesTokenCount": 10,
                    "thoughtsTokenCount": 5,
                    "cachedContentTokenCount": 30,
                },
            }
        ],
    )
    payloads, done = _payloads(chunks)
    usage = next(payload["usage"] for payload in payloads if payload.get("usage"))

    assert done is True
    assert usage["prompt_tokens"] == 50
    assert usage["completion_tokens"] == 10
    assert usage["completion_tokens_details"]["reasoning_tokens"] == 5
    assert "total_tokens" not in usage


def test_gemini_response_does_not_invent_total_tokens():
    response = _gemini_response_to_openai(
        {
            "candidates": [{"content": {"parts": [{"text": "answer"}]}}],
            "usageMetadata": {
                "promptTokenCount": 50,
                "candidatesTokenCount": 10,
                "thoughtsTokenCount": 5,
            },
        },
        "test-model",
    )

    assert response["usage"]["completion_tokens"] == 10
    assert response["usage"]["completion_tokens_details"] == {
        "reasoning_tokens": 5
    }
    assert "total_tokens" not in response["usage"]


def test_gemini_missing_tool_id_is_deterministic():
    response = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {
                            "functionCall": {
                                "name": "run_command",
                                "args": {"command": "pwd", "cwd": "/workspace"},
                            }
                        }
                    ]
                }
            }
        ]
    }

    first = _gemini_response_to_openai(response, "test-model")
    second = _gemini_response_to_openai(response, "test-model")
    first_id = first["choices"][0]["message"]["tool_calls"][0]["id"]
    second_id = second["choices"][0]["message"]["tool_calls"][0]["id"]

    assert first_id == second_id
    assert first_id.startswith("call_")
