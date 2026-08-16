import asyncio
import json
import os

os.environ.setdefault("ENABLE_DB_MIGRATIONS", "False")

from open_webui.routers.anthropic import _anthropic_stream_to_openai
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
