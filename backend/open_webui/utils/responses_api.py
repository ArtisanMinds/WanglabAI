"""OpenAI Responses compatibility helpers for the Wanglab Harness API.

The Harness runtime exposes an OpenAI Chat Completions projection internally
because that is the stable WebUI transport.  This module contains the small,
loss-aware boundary adapter used by the public ``/api/v1/responses`` route.
It deliberately does not call a provider: request execution remains owned by
the DSH-backed agent runtime.
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Any, AsyncIterator


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float, bool)):
        return str(value)
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                item_text = item.get("text") or item.get("content")
                if item_text is not None:
                    parts.append(str(item_text))
        return "".join(parts)
    if isinstance(value, dict):
        return str(value.get("text") or value.get("content") or value.get("value") or "")
    return ""


def _message_content(value: Any) -> Any:
    """Normalize Responses content parts to the Chat message representation."""
    if isinstance(value, str):
        return value
    if not isinstance(value, list):
        return _text(value)

    parts: list[dict[str, Any]] = []
    for part in value:
        if isinstance(part, str):
            parts.append({"type": "text", "text": part})
            continue
        if not isinstance(part, dict):
            continue
        part_type = str(part.get("type") or "")
        if part_type in {"input_text", "output_text", "text"}:
            parts.append({"type": "text", "text": str(part.get("text") or "")})
        elif part_type in {"input_image", "image_url"}:
            # Chat's multimodal schema uses ``image_url``. Preserve the URL
            # object rather than flattening it into text.
            image_url = part.get("image_url") or part.get("image") or part.get("url")
            parts.append({"type": "image_url", "image_url": image_url})
        elif "text" in part:
            parts.append({"type": "text", "text": str(part.get("text") or "")})
    return parts or _text(value)


def _response_tool_to_chat(tool: Any) -> Any:
    if not isinstance(tool, dict):
        return tool
    if tool.get("type") != "function":
        return tool
    # Responses uses name/parameters at the top level; Chat wraps them in
    # ``function``. Accept an already wrapped tool as well for idempotency.
    if isinstance(tool.get("function"), dict):
        return tool
    function: dict[str, Any] = {"name": tool.get("name") or ""}
    if tool.get("description") is not None:
        function["description"] = tool["description"]
    if tool.get("parameters") is not None:
        function["parameters"] = tool["parameters"]
    if "strict" in tool:
        function["strict"] = tool["strict"]
    return {"type": "function", "function": function}


def _response_tool_choice_to_chat(choice: Any) -> Any:
    """Map a Responses function selection to Chat's nested shape."""
    if not isinstance(choice, dict) or choice.get("type") != "function":
        return choice
    if isinstance(choice.get("function"), dict):
        return choice
    name = choice.get("name")
    if not name:
        return choice
    return {"type": "function", "function": {"name": str(name)}}


def responses_request_to_chat(payload: dict[str, Any]) -> dict[str, Any]:
    """Convert a Responses request into the DSH Chat projection.

    Only the transport shape is converted here.  Unknown fields are retained
    in ``responses_options`` so a later DSH adapter can consume them without
    making OpenWebUI own Responses semantics.
    """
    if not isinstance(payload, dict):
        raise TypeError("Responses payload must be an object")

    chat: dict[str, Any] = {}
    for key in (
        "model",
        "stream",
        "temperature",
        "top_p",
        "tools",
        "tool_choice",
        "stream_options",
    ):
        if key in payload:
            chat[key] = payload[key]

    # The Responses boundary always returns provider accounting in the final
    # event.  Chat's runtime gate is ``stream_options.include_usage``; force
    # that internal flag for streaming requests without changing the public
    # Responses contract (which has no required stream_options field).
    if payload.get("stream"):
        stream_options = chat.get("stream_options")
        stream_options = dict(stream_options) if isinstance(stream_options, dict) else {}
        stream_options["include_usage"] = True
        chat["stream_options"] = stream_options

    if "max_output_tokens" in payload:
        chat["max_tokens"] = payload["max_output_tokens"]
    elif "max_tokens" in payload:
        chat["max_tokens"] = payload["max_tokens"]

    reasoning = payload.get("reasoning")
    if isinstance(reasoning, dict) and reasoning.get("effort"):
        chat["reasoning_effort"] = reasoning["effort"]
    elif payload.get("reasoning_effort"):
        chat["reasoning_effort"] = payload["reasoning_effort"]

    if isinstance(chat.get("tools"), list):
        chat["tools"] = [_response_tool_to_chat(tool) for tool in chat["tools"]]
    if "tool_choice" in chat:
        chat["tool_choice"] = _response_tool_choice_to_chat(chat["tool_choice"])

    instructions = payload.get("instructions")
    messages: list[dict[str, Any]] = []
    if instructions:
        messages.append({"role": "system", "content": _text(instructions)})

    raw_input = payload.get("input", "")
    if isinstance(raw_input, str):
        messages.append({"role": "user", "content": raw_input})
    elif isinstance(raw_input, dict):
        raw_input = [raw_input]

    if isinstance(raw_input, list):
        for item in raw_input:
            if isinstance(item, str):
                messages.append({"role": "user", "content": item})
                continue
            if not isinstance(item, dict):
                continue

            item_type = str(item.get("type") or "message")
            if item_type == "function_call_output":
                output = item.get("output", "")
                if not isinstance(output, str):
                    output = json.dumps(output, ensure_ascii=False, default=str)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": item.get("call_id") or item.get("id") or "",
                        "content": output,
                    }
                )
                continue
            if item_type in {"function_call", "tool_call"}:
                call_id = item.get("call_id") or item.get("id") or f"call_{uuid.uuid4().hex}"
                arguments = item.get("arguments", item.get("parameters", ""))
                if not isinstance(arguments, str):
                    arguments = json.dumps(arguments, ensure_ascii=False, default=str)
                messages.append(
                    {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": call_id,
                                "type": "function",
                                "function": {
                                    "name": item.get("name") or item.get("function_name") or "",
                                    "arguments": arguments,
                                },
                            }
                        ],
                    }
                )
                continue

            role = str(item.get("role") or "user")
            if role not in {"user", "assistant", "developer", "system"}:
                role = "user"
            content = item.get("content", "")
            messages.append({"role": role, "content": _message_content(content)})

    chat["messages"] = messages

    # Responses metadata is not OpenWebUI's internal chat metadata. Keep it in
    # a namespaced field so chat_id/session_id supplied by the UI cannot be
    # accidentally overwritten by an external Responses caller.
    options = {
        key: value
        for key, value in payload.items()
        if key
        not in {
            "model",
            "input",
            "instructions",
            "stream",
            "temperature",
            "top_p",
            "tools",
            "tool_choice",
            "stream_options",
            "max_output_tokens",
            "max_tokens",
            "reasoning",
            "reasoning_effort",
        }
    }
    if options:
        chat["responses_options"] = options
    return chat


def _usage_to_responses(usage: Any) -> dict[str, Any]:
    if not isinstance(usage, dict):
        return {}
    result = dict(usage)
    if result.get("input_tokens") is None and result.get("prompt_tokens") is not None:
        result["input_tokens"] = result["prompt_tokens"]
    if result.get("output_tokens") is None and result.get("completion_tokens") is not None:
        result["output_tokens"] = result["completion_tokens"]
    # ``total_tokens`` is provider-owned. Do not synthesize it at this boundary.
    result.pop("prompt_tokens", None)
    result.pop("completion_tokens", None)
    return result


def chat_response_to_responses(response: dict[str, Any]) -> dict[str, Any]:
    """Project one DSH Chat completion into a Responses response object."""
    if not isinstance(response, dict):
        raise TypeError("Chat response must be an object")
    choices = response.get("choices") or []
    choice = choices[0] if choices and isinstance(choices[0], dict) else {}
    message = choice.get("message") if isinstance(choice, dict) else {}
    message = message if isinstance(message, dict) else {}
    # Chat-compatible providers may return either a plain string or an array
    # of content parts.  ``str(list)`` would leak Python representation syntax
    # into the public Responses ``output_text`` field, so use the same
    # loss-aware text projection as request normalization.
    content = _text(message.get("content"))
    output: list[dict[str, Any]] = []

    reasoning = message.get("reasoning_content")
    if reasoning:
        output.append(
            {
                "type": "reasoning",
                "id": f"reasoning_{response.get('id') or uuid.uuid4().hex}",
                "summary": [{"type": "summary_text", "text": str(reasoning)}],
                "status": "completed",
            }
        )

    tool_calls = message.get("tool_calls")
    if isinstance(tool_calls, list):
        for call in tool_calls:
            if not isinstance(call, dict):
                continue
            fn = call.get("function") if isinstance(call.get("function"), dict) else {}
            output.append(
                {
                    "type": "function_call",
                    "id": call.get("id") or f"call_{uuid.uuid4().hex}",
                    "call_id": call.get("id") or call.get("call_id") or "",
                    "name": fn.get("name") or call.get("name") or "",
                    "arguments": fn.get("arguments") or call.get("arguments") or "",
                    "status": "completed",
                }
            )

    if content or not output:
        output.append(
            {
                "type": "message",
                "id": f"msg_{response.get('id') or uuid.uuid4().hex}",
                "role": "assistant",
                "status": "completed",
                "content": [
                    {
                        "type": "output_text",
                        "text": content,
                        "annotations": [],
                    }
                ],
            }
        )

    response_id = str(response.get("id") or f"resp_{uuid.uuid4().hex}")
    result: dict[str, Any] = {
        "id": response_id,
        "object": "response",
        "created_at": int(response.get("created") or time.time()),
        "status": "completed",
        "model": response.get("model"),
        "output": output,
        "output_text": content,
        "usage": _usage_to_responses(response.get("usage")),
    }
    if response.get("provider_response_id"):
        result["provider_response_id"] = response["provider_response_id"]
    if choice.get("finish_reason"):
        result["stop_reason"] = choice["finish_reason"]
    return result


def _parse_sse_frame(frame: str) -> dict[str, Any] | None:
    data_lines = []
    for raw in frame.splitlines():
        line = raw.strip()
        if line.startswith("data:"):
            data_lines.append(line[5:].strip())
    if not data_lines:
        return None
    data = "\n".join(data_lines).strip()
    if not data or data == "[DONE]":
        return None
    try:
        value = json.loads(data)
    except (TypeError, ValueError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


async def chat_stream_to_responses(
    byte_iter: AsyncIterator[bytes | str], *, model: str = ""
) -> AsyncIterator[bytes]:
    """Translate DSH Chat SSE chunks into Responses SSE events."""
    response_id = f"resp_{uuid.uuid4().hex}"
    output_item_id = f"msg_{uuid.uuid4().hex}"
    created = int(time.time())
    content = ""
    reasoning = ""
    usage: dict[str, Any] = {}
    finish_reason = "stop"
    tool_calls: dict[int, dict[str, Any]] = {}
    buffer = ""
    created_emitted = False

    def emit(event_type: str, data: dict[str, Any]) -> bytes:
        payload = {"type": event_type, **data}
        return f"event: {event_type}\ndata: {json.dumps(payload, ensure_ascii=False, separators=(',', ':'))}\n\n".encode()

    def created_event() -> bytes:
        return emit(
            "response.created",
            {
                "response": {
                    "id": response_id,
                    "object": "response",
                    "created_at": created,
                    "status": "in_progress",
                    "model": model,
                    "output": [],
                }
            },
        )

    def adopt_provider_id(item: dict[str, Any]) -> None:
        """Use the durable Chat id so a streamed response can be resumed."""
        nonlocal response_id, output_item_id
        if created_emitted:
            return
        provider_id = item.get("id")
        if isinstance(provider_id, str) and provider_id:
            response_id = provider_id
            output_item_id = f"msg_{provider_id}"

    def tool_call_delta(raw: Any) -> list[tuple[int, dict[str, Any]]]:
        values = raw if isinstance(raw, list) else []
        result: list[tuple[int, dict[str, Any]]] = []
        for fallback_index, value in enumerate(values):
            if not isinstance(value, dict):
                continue
            try:
                index = int(value.get("index", fallback_index))
            except (TypeError, ValueError):
                index = fallback_index
            result.append((max(0, index), value))
        return result

    async for chunk in byte_iter:
        buffer += chunk.decode("utf-8", errors="replace") if isinstance(chunk, bytes) else str(chunk)
        # Providers commonly use CRLF SSE framing. Normalize it before
        # looking for the blank-line event delimiter, including when a
        # complete frame arrives in one chunk.
        buffer = buffer.replace("\r\n", "\n")
        while "\n\n" in buffer:
            frame, buffer = buffer.split("\n\n", 1)
            if "[DONE]" in frame:
                continue
            item = _parse_sse_frame(frame)
            if not item:
                continue
            adopt_provider_id(item)
            if not created_emitted:
                created_emitted = True
                yield created_event()
            if isinstance(item.get("error"), dict):
                yield emit("response.failed", {"response": {"id": response_id, "status": "failed", "error": item["error"]}})
                return
            if isinstance(item.get("usage"), dict):
                usage = _usage_to_responses(item["usage"])
            choices = item.get("choices") or []
            choice = choices[0] if choices and isinstance(choices[0], dict) else {}
            delta = choice.get("delta") if isinstance(choice, dict) else {}
            delta = delta if isinstance(delta, dict) else {}
            text_delta = str(delta.get("content") or "")
            reasoning_delta = str(delta.get("reasoning_content") or "")
            if text_delta:
                content += text_delta
                yield emit("response.output_text.delta", {"item_id": output_item_id, "output_index": 0, "content_index": 0, "delta": text_delta})
            if reasoning_delta:
                reasoning += reasoning_delta
                yield emit("response.reasoning_summary_text.delta", {"item_id": output_item_id, "output_index": 0, "summary_index": 0, "delta": reasoning_delta})
            for index, raw_call in tool_call_delta(delta.get("tool_calls")):
                function = raw_call.get("function") if isinstance(raw_call.get("function"), dict) else {}
                is_new_tool_call = index not in tool_calls
                state = tool_calls.setdefault(
                    index,
                    {
                        "id": str(raw_call.get("id") or raw_call.get("call_id") or f"call_{uuid.uuid4().hex}"),
                        "name": "",
                        "arguments": "",
                    },
                )
                if function.get("name") is not None:
                    state["name"] = str(function.get("name") or "")
                elif raw_call.get("name") is not None:
                    state["name"] = str(raw_call.get("name") or "")
                arguments = function.get("arguments")
                if arguments is None:
                    arguments = raw_call.get("arguments")
                arguments_delta = str(arguments or "")
                if is_new_tool_call:
                    # The first event is also the Responses output-item
                    # admission point. Keep this separate from argument deltas
                    # so clients can render a pending call immediately.
                    yield emit(
                        "response.output_item.added",
                        {
                            "output_index": index,
                            "item": {
                                "type": "function_call",
                                "id": state["id"],
                                "call_id": state["id"],
                                "name": state["name"],
                                "arguments": "",
                                "status": "in_progress",
                            },
                        },
                    )
                if arguments_delta:
                    state["arguments"] += arguments_delta
                    yield emit(
                        "response.function_call_arguments.delta",
                        {
                            "item_id": state["id"],
                            "output_index": index,
                            "delta": arguments_delta,
                        },
                    )
            if isinstance(choice, dict) and choice.get("finish_reason"):
                finish_reason = str(choice["finish_reason"])

    if buffer.strip():
        item = _parse_sse_frame(buffer)
        if item:
            adopt_provider_id(item)
            if not created_emitted:
                created_emitted = True
                yield created_event()
            if isinstance(item.get("usage"), dict):
                usage = _usage_to_responses(item["usage"])

    if not created_emitted:
        # A provider that emits only [DONE] still gets a valid lifecycle pair.
        created_emitted = True
        yield created_event()

    output: list[dict[str, Any]] = []
    if reasoning:
        output.append({"type": "reasoning", "id": output_item_id, "summary": [{"type": "summary_text", "text": reasoning}], "status": "completed"})
    for index in sorted(tool_calls):
        state = tool_calls[index]
        output.append(
            {
                "type": "function_call",
                "id": state["id"],
                "call_id": state["id"],
                "name": state["name"],
                "arguments": state["arguments"],
                "status": "completed",
            }
        )
        yield emit(
            "response.function_call_arguments.done",
            {"item_id": state["id"], "output_index": index, "arguments": state["arguments"]},
        )
        yield emit(
            "response.output_item.done",
            {
                "output_index": index,
                "item": {
                    "type": "function_call",
                    "id": state["id"],
                    "call_id": state["id"],
                    "name": state["name"],
                    "arguments": state["arguments"],
                    "status": "completed",
                },
            },
        )
    if content or not output:
        output.append({"type": "message", "id": output_item_id, "role": "assistant", "status": "completed", "content": [{"type": "output_text", "text": content, "annotations": []}]})
    final_response = {
        "id": response_id,
        "object": "response",
        "created_at": created,
        "status": "completed",
        "model": model,
        "output": output,
        "output_text": content,
        "usage": usage,
        "stop_reason": finish_reason,
    }
    yield emit("response.completed", {"response": final_response})
