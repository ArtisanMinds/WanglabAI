from __future__ import annotations

import codecs
import json
import time
import uuid
from copy import deepcopy
from typing import Any, AsyncIterator, Dict, List, Optional

import aiohttp


def _reasoning_text_parts(item: dict) -> List[str]:
    source = item.get("summary", []) or item.get("content", [])
    parts: List[str] = []

    if not isinstance(source, list):
        return parts

    for part in source:
        if not isinstance(part, dict):
            continue
        text = part.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        text = text.strip()
        if text not in parts:
            parts.append(text)

    return parts


def normalize_responses_output_for_display(output: Any) -> List[dict]:
    """Merge provider-specific consecutive reasoning items for display.

    Responses-compatible providers can emit multiple reasoning items for one
    visible reasoning phase, including completed placeholders with no summary
    and duplicate item IDs. Keep the original response output intact, but
    expose one display item per consecutive reasoning phase.
    """
    if not isinstance(output, list):
        return []

    normalized: List[dict] = []
    reasoning_texts: List[List[str]] = []

    for raw_item in output:
        if not isinstance(raw_item, dict):
            continue

        if raw_item.get("type") != "reasoning":
            normalized.append(raw_item)
            reasoning_texts.append([])
            continue

        item = dict(raw_item)
        item_texts = _reasoning_text_parts(item)
        if normalized and normalized[-1].get("type") == "reasoning":
            merged = normalized[-1]
            texts = reasoning_texts[-1]
            for text in item_texts:
                if text not in texts:
                    texts.append(text)

            # The last item carries the provider's final state. Preserve the
            # first stable ID while accepting completion/timing from later
            # placeholders in the same reasoning phase.
            if item.get("status") is not None:
                merged["status"] = item["status"]
            started_at = [
                value
                for value in (merged.get("started_at"), item.get("started_at"))
                if isinstance(value, (int, float))
            ]
            ended_at = [
                value
                for value in (merged.get("ended_at"), item.get("ended_at"))
                if isinstance(value, (int, float))
            ]
            durations = [
                value
                for value in (merged.get("duration"), item.get("duration"))
                if isinstance(value, (int, float))
            ]

            if started_at:
                merged["started_at"] = min(started_at)
            if ended_at:
                merged["ended_at"] = max(ended_at)
            if started_at and ended_at:
                durations.append(max(0, int(max(ended_at) - min(started_at))))
            if durations:
                merged["duration"] = max(durations)
            continue

        normalized.append(item)
        reasoning_texts.append(item_texts)

    display_output: List[dict] = []
    for idx, item in enumerate(normalized):
        if item.get("type") != "reasoning":
            display_output.append(item)
            continue

        texts = reasoning_texts[idx]
        if texts:
            item["summary"] = [{"type": "summary_text", "text": "\n".join(texts)}]
            display_output.append(item)
            continue

        is_last_item = idx == len(normalized) - 1
        status = item.get("status", "in_progress")
        if (
            status == "completed"
            or item.get("duration") is not None
            or not is_last_item
        ):
            continue

        # Preserve the live empty placeholder so streaming can still show the
        # in-progress reasoning indicator before any summary text arrives.
        display_output.append(item)

    return display_output


def _stringify_tool_call_args(arguments: Any) -> str:
    if arguments is None:
        return ""
    if isinstance(arguments, str):
        return arguments
    try:
        return json.dumps(arguments, ensure_ascii=False)
    except Exception:
        return str(arguments)


def _tool_call_id_from_item(item: Any, event: Optional[dict] = None) -> str:
    if not isinstance(item, dict):
        item = {}
    event = event or {}
    return (
        item.get("call_id")
        or item.get("id")
        or item.get("item_id")
        or event.get("item_id")
        or event.get("call_id")
        or ""
    )


def _tool_call_name_from_item(item: Any) -> str:
    if not isinstance(item, dict):
        return ""
    return (
        item.get("name")
        or item.get("function_name")
        or item.get("tool_name")
        or item.get("function", {}).get("name")
        or ""
    )


def _tool_call_args_from_item(item: Any) -> Any:
    if not isinstance(item, dict):
        return ""
    return (
        item.get("arguments")
        or item.get("parameters")
        or item.get("args")
        or item.get("function", {}).get("arguments")
        or item.get("function", {}).get("parameters")
        or ""
    )


def _stringify_message_content(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, bytes):
        try:
            return content.decode("utf-8", errors="replace")
        except Exception:
            return ""
    if isinstance(content, list):
        parts: List[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
                continue
            if not isinstance(item, dict):
                continue
            item_type = item.get("type", "")
            if item_type in ("text", "output_text", "input_text"):
                text = item.get("text") or ""
                if text:
                    parts.append(text)
                    continue
            text = item.get("content") or item.get("value") or ""
            if text:
                parts.append(str(text))
        return "".join(parts)
    if isinstance(content, dict):
        return (
            content.get("text")
            or content.get("content")
            or content.get("value")
            or ""
        )
    return ""


def convert_tools_chat_to_responses(tools: Any) -> Any:
    if not isinstance(tools, list):
        return tools

    out: List[dict] = []
    for tool in tools:
        if not isinstance(tool, dict):
            continue

        if tool.get("type") == "function":
            fn = tool.get("function")
            if isinstance(fn, dict) and fn.get("name") and fn.get("parameters") is not None:
                out.append(
                    {
                        "type": "function",
                        "name": fn["name"],
                        **(
                            {"description": fn.get("description")}
                            if fn.get("description")
                            else {}
                        ),
                        "parameters": fn["parameters"],
                        **({"strict": fn.get("strict")} if "strict" in fn else {}),
                    }
                )
                continue

            if tool.get("name") and tool.get("parameters") is not None:
                out.append(tool)
                continue

        tool_type = str(tool.get("type") or "")
        if tool_type.startswith("web_search"):
            out.append({**tool, "type": "web_search"})
            continue

        out.append(tool)

    return out


def convert_tool_choice_chat_to_responses(tool_choice: Any) -> Any:
    if isinstance(tool_choice, str):
        return tool_choice
    if not isinstance(tool_choice, dict):
        return tool_choice

    if tool_choice.get("type") == "function":
        fn = tool_choice.get("function")
        if isinstance(fn, dict) and fn.get("name"):
            return {"type": "function", "name": fn["name"]}
        if tool_choice.get("name"):
            return {"type": "function", "name": tool_choice.get("name")}

    return tool_choice


def convert_response_format_chat_to_responses_text(response_format: Any) -> Optional[dict]:
    if not isinstance(response_format, dict):
        return None

    format_type = str(response_format.get("type") or "").strip()
    if not format_type:
        return None

    if format_type == "json_schema":
        json_schema = response_format.get("json_schema")
        if isinstance(json_schema, dict):
            out: dict[str, Any] = {"type": "json_schema"}
            for key in ("name", "description", "schema", "strict"):
                if key in json_schema:
                    out[key] = json_schema[key]
            return {"format": out}

        out = {"type": "json_schema"}
        for key in ("name", "description", "schema", "strict"):
            if key in response_format:
                out[key] = response_format[key]
        return {"format": out}

    if format_type in {"json_object", "text"}:
        return {"format": {"type": format_type}}

    return {"format": {**response_format, "type": format_type}}


def _content_chat_to_responses(content: Any, *, role: str = "user") -> Any:
    text_part_type = "output_text" if role == "assistant" else "input_text"

    if isinstance(content, str):
        return [{"type": text_part_type, "text": content}]

    if isinstance(content, list):
        parts: List[dict] = []
        for item in content:
            if isinstance(item, str):
                if item:
                    parts.append({"type": text_part_type, "text": item})
                continue
            if not isinstance(item, dict):
                continue

            item_type = item.get("type")
            if item_type in ("text", "input_text", "output_text"):
                parts.append({"type": text_part_type, "text": item.get("text") or ""})
                continue

            if item_type in ("image_url", "image", "input_image"):
                if role == "assistant":
                    parts.append(
                        {
                            "type": text_part_type,
                            "text": f"[image] {_stringify_message_content(item)}".strip(),
                        }
                    )
                    continue

                image_url = item.get("image_url")
                if isinstance(image_url, dict):
                    image_url = image_url.get("url")
                if image_url:
                    parts.append({"type": "input_image", "image_url": image_url})
                continue

            if item_type in ("file", "input_file"):
                continue

        if not parts:
            return [{"type": text_part_type, "text": _stringify_message_content(content)}]
        return parts

    return [{"type": text_part_type, "text": _stringify_message_content(content)}]


def _responses_finish_reason(output: Any) -> str:
    if not isinstance(output, list):
        return "stop"

    for item in reversed(output):
        if not isinstance(item, dict):
            continue
        item_type = item.get("type", "")
        if item_type in ("function_call", "tool_call"):
            return "tool_calls"
        if item_type in ("reasoning", "function_call_output"):
            continue
        return "stop"

    return "stop"


def convert_chat_completions_to_responses_payload(
    chat_payload: Dict[str, Any],
) -> Dict[str, Any]:
    responses_payload: Dict[str, Any] = {}

    model = chat_payload.get("model")
    if model:
        responses_payload["model"] = model

    instructions_parts: List[str] = []
    input_items: List[dict] = []

    for msg in chat_payload.get("messages", []) or []:
        if not isinstance(msg, dict):
            continue

        role = msg.get("role", "user")
        content = msg.get("content", "")

        provider_output = msg.get("output")
        if (
            role == "assistant"
            and msg.get("provider_response_id")
            and isinstance(provider_output, list)
        ):
            reusable_output = [
                deepcopy(item)
                for item in provider_output
                if isinstance(item, dict)
                and item.get("type") in {"message", "reasoning", "function_call"}
            ]
            if reusable_output:
                input_items.extend(reusable_output)
                continue

        if role == "system":
            text = _stringify_message_content(content)
            if text:
                instructions_parts.append(text)
            continue

        if role in ("tool", "function"):
            call_id = msg.get("tool_call_id") or msg.get("id") or msg.get("name") or ""
            if not call_id:
                call_id = f"call_{uuid.uuid4().hex}"
            output = (
                content
                if isinstance(content, str)
                else json.dumps(content, ensure_ascii=False, default=str)
            )
            input_items.append(
                {
                    "type": "function_call_output",
                    "call_id": call_id,
                    "output": output,
                }
            )
            continue

        if role not in ("user", "assistant", "developer"):
            role = "user"

        input_items.append(
            {
                "type": "message",
                "role": role,
                "content": _content_chat_to_responses(content, role=role),
            }
        )

        tool_calls = msg.get("tool_calls")
        if isinstance(tool_calls, list):
            for tool_call in tool_calls:
                if not isinstance(tool_call, dict):
                    continue
                tool_call_id = (
                    tool_call.get("id") or tool_call.get("call_id") or f"call_{uuid.uuid4().hex}"
                )
                fn = tool_call.get("function") or {}
                name = fn.get("name") if isinstance(fn, dict) else ""
                args = fn.get("arguments") if isinstance(fn, dict) else ""
                input_items.append(
                    {
                        "type": "function_call",
                        "call_id": tool_call_id,
                        "name": name or "",
                        "arguments": _stringify_tool_call_args(args),
                    }
                )

    if instructions_parts:
        responses_payload["instructions"] = "\n\n".join(instructions_parts)

    responses_payload["input"] = input_items

    if "stream" in chat_payload:
        responses_payload["stream"] = bool(chat_payload.get("stream"))

    max_tokens = chat_payload.get("max_tokens")
    if max_tokens is None and chat_payload.get("max_completion_tokens") is not None:
        max_tokens = chat_payload.get("max_completion_tokens")
    if max_tokens is not None:
        responses_payload["max_output_tokens"] = max_tokens

    for key in ("temperature", "top_p"):
        if key in chat_payload:
            responses_payload[key] = chat_payload[key]

    text_format = convert_response_format_chat_to_responses_text(
        chat_payload.get("response_format")
    )
    if text_format:
        responses_payload["text"] = text_format

    reasoning_effort = chat_payload.get("reasoning_effort")
    if isinstance(reasoning_effort, str) and reasoning_effort.strip():
        normalized_effort = reasoning_effort.strip().lower()
        if normalized_effort == "none":
            responses_payload["reasoning"] = {"effort": normalized_effort}
        elif normalized_effort in ("minimal", "low", "medium", "high", "xhigh", "max"):
            responses_payload["reasoning"] = {"effort": normalized_effort, "summary": "auto"}

    responses_payload["store"] = False

    if "tools" in chat_payload:
        responses_payload["tools"] = convert_tools_chat_to_responses(
            chat_payload.get("tools")
        )
    if "tool_choice" in chat_payload:
        responses_payload["tool_choice"] = convert_tool_choice_chat_to_responses(
            chat_payload.get("tool_choice")
        )

    return responses_payload


def convert_responses_to_chat_completions(
    responses_data: Dict[str, Any], model_id: str
) -> Dict[str, Any]:
    output = responses_data.get("output", []) or []
    content = ""
    reasoning_content = ""
    tool_calls: List[dict] = []
    tool_call_index = 0

    for item in output:
        if not isinstance(item, dict):
            continue
        item_type = item.get("type", "")
        if item_type == "message":
            for part in item.get("content", []) or []:
                if isinstance(part, dict) and part.get("type") in ("output_text", "text"):
                    content += part.get("text", "") or ""
        elif item_type == "reasoning":
            for summary in item.get("summary", []) or []:
                if isinstance(summary, dict) and summary.get("type") == "summary_text":
                    reasoning_content += summary.get("text", "") or ""
        elif item_type in ("tool_call", "function_call"):
            call_id = _tool_call_id_from_item(item)
            name = _tool_call_name_from_item(item)
            args = _stringify_tool_call_args(_tool_call_args_from_item(item))
            tool_calls.append(
                {
                    "index": tool_call_index,
                    "id": call_id or f"call_{uuid.uuid4().hex}",
                    "type": "function",
                    "function": {"name": name, "arguments": args},
                }
            )
            tool_call_index += 1

    if not content:
        for key in ("output_text", "text"):
            value = responses_data.get(key)
            if isinstance(value, str) and value:
                content = value
                break

    usage = responses_data.get("usage", {}) or {}
    if isinstance(usage, dict):
        usage = dict(usage)
        if usage.get("input_tokens") is not None and usage.get("prompt_tokens") is None:
            usage["prompt_tokens"] = usage.get("input_tokens", 0)
        if usage.get("output_tokens") is not None and usage.get("completion_tokens") is None:
            usage["completion_tokens"] = usage.get("output_tokens", 0)

    finish_reason = _responses_finish_reason(output)
    if responses_data.get("status") == "incomplete":
        reason = (responses_data.get("incomplete_details") or {}).get("reason")
        finish_reason = "content_filter" if reason == "content_filter" else "length"

    message: dict[str, Any] = {
        "role": "assistant",
        "content": content,
    }
    if reasoning_content:
        message["reasoning_content"] = reasoning_content
    if finish_reason == "tool_calls" and tool_calls:
        message["tool_calls"] = tool_calls

    return {
        "id": responses_data.get("id", f"chatcmpl-{uuid.uuid4().hex}"),
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model_id,
        **(
            {"provider_response_id": responses_data.get("id")}
            if responses_data.get("id")
            else {}
        ),
        **(
            {"output": responses_data.get("output")}
            if isinstance(responses_data.get("output"), list)
            else {}
        ),
        "choices": [
            {
                "index": 0,
                "message": message,
                "finish_reason": finish_reason,
            }
        ],
        "usage": usage,
    }


def _openai_chunk(
    stream_id: str,
    model_id: str,
    *,
    content: str = "",
    reasoning_content: str = "",
    tool_calls: Optional[list] = None,
    finish_reason: Optional[str] = None,
    usage: Optional[dict] = None,
    provider_response_id: str = "",
    output: Optional[list] = None,
) -> str:
    delta: dict[str, Any] = {}
    if content:
        delta["content"] = content
    if reasoning_content:
        delta["reasoning_content"] = reasoning_content
    if tool_calls:
        delta["tool_calls"] = tool_calls

    data: dict[str, Any] = {
        "id": stream_id,
        "object": "chat.completion.chunk",
        "created": int(time.time()),
        "model": model_id,
        "choices": [
            {
                "index": 0,
                "delta": delta,
                "finish_reason": finish_reason,
            }
        ],
    }
    if usage:
        data["usage"] = usage
    if provider_response_id:
        data["provider_response_id"] = provider_response_id
    if isinstance(output, list):
        data["output"] = output
    return f"data: {json.dumps(data, ensure_ascii=False)}\n\n"


def _openai_error_chunk(stream_id: str, model_id: str, error: Any) -> str:
    if isinstance(error, dict):
        message = (
            error.get("message")
            or error.get("code")
            or error.get("type")
            or json.dumps(error, ensure_ascii=False)
        )
        error_type = error.get("type") or "api_error"
    else:
        message = str(error or "Provider stream failed")
        error_type = "api_error"

    data = {
        "id": stream_id,
        "object": "chat.completion.chunk",
        "created": int(time.time()),
        "model": model_id,
        "choices": [],
        "error": {"message": str(message), "type": str(error_type)},
    }
    return f"data: {json.dumps(data, ensure_ascii=False)}\n\n"


def _try_json_loads(text: str) -> Optional[dict]:
    try:
        obj = json.loads(text)
    except Exception:
        return None
    return obj if isinstance(obj, dict) else None


async def iter_responses_events(
    byte_iter: AsyncIterator[bytes],
    *,
    content_type: str = "",
) -> AsyncIterator[dict]:
    buffer = ""
    mode = "sse" if "text/event-stream" in (content_type or "").lower() else "ndjson"
    done_seen = False
    decoder = codecs.getincrementaldecoder("utf-8")()

    async for chunk in byte_iter:
        if not chunk:
            continue
        if done_seen:
            continue
        buffer += decoder.decode(chunk)

        if mode != "sse" and "data:" in buffer[:20]:
            mode = "sse"

        if mode == "sse":
            while True:
                if "\n\n" in buffer:
                    frame, buffer = buffer.split("\n\n", 1)
                    data_lines: List[str] = []
                    for raw in frame.splitlines():
                        line = raw.strip()
                        if not line or line.startswith(":"):
                            continue
                        if line.startswith("data:"):
                            data_lines.append(line[5:].strip())
                    if not data_lines:
                        continue
                    data = "\n".join(data_lines).strip()
                    if data == "[DONE]":
                        done_seen = True
                        continue
                    event = _try_json_loads(data)
                    if event is not None:
                        yield event
                    continue

                if "\n" not in buffer:
                    break
                line, buffer = buffer.split("\n", 1)
                line = line.strip()
                if not line or not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    done_seen = True
                    continue
                event = _try_json_loads(data)
                if event is not None:
                    yield event
            if done_seen:
                buffer = ""
            continue

        while "\n" in buffer:
            line, buffer = buffer.split("\n", 1)
            line = line.strip()
            if not line:
                continue
            event = _try_json_loads(line)
            if event is not None:
                yield event

    buffer += decoder.decode(b"", final=True)
    if buffer.strip():
        event = _try_json_loads(buffer.strip())
        if event is not None:
            yield event


async def responses_events_to_chat_completions_sse(
    events: AsyncIterator[dict],
    *,
    model_id: str,
) -> AsyncIterator[bytes]:
    stream_id = f"chatcmpl-{uuid.uuid4().hex[:12]}"
    tool_call_index = -1
    tool_calls_by_output: dict[int, dict] = {}
    tool_calls_by_item_id: dict[str, dict] = {}
    tool_call_arguments_seen: set[int] = set()
    provider_response_id = ""
    done_sent = False
    reasoning_timing_by_id: dict[str, dict[str, float]] = {}
    reasoning_timing_by_index: dict[int, dict[str, float]] = {}
    reasoning_phase_started_at: Optional[float] = None

    def begin_reasoning_phase() -> None:
        nonlocal reasoning_phase_started_at
        reasoning_phase_started_at = time.time()

    def reasoning_timing(item: Any, event: dict, *, create: bool) -> Optional[dict]:
        nonlocal reasoning_phase_started_at

        item = item if isinstance(item, dict) else {}
        item_id = item.get("id") or event.get("item_id")
        output_index = event.get("output_index")

        timing = None
        if isinstance(output_index, int):
            timing = reasoning_timing_by_index.get(output_index)
        if timing is None and item_id is not None:
            candidate = reasoning_timing_by_id.get(str(item_id))
            if (
                candidate is not None
                and candidate.get("started_at") == reasoning_phase_started_at
            ):
                timing = candidate
        if timing is None and create:
            started_at = reasoning_phase_started_at
            if started_at is None:
                started_at = time.time()
                reasoning_phase_started_at = started_at
            timing = {"started_at": started_at}

        if timing is not None:
            if item_id is not None:
                reasoning_timing_by_id[str(item_id)] = timing
            if isinstance(output_index, int):
                reasoning_timing_by_index[output_index] = timing
        return timing

    def start_reasoning_timing(item: Any, event: dict) -> None:
        reasoning_timing(item, event, create=True)

    def finish_reasoning_timing(item: Any, event: dict) -> None:
        timing = reasoning_timing(item, event, create=True)
        if timing is not None and "ended_at" not in timing:
            timing["ended_at"] = time.time()

    def attach_reasoning_timings(output: Any) -> Any:
        if not isinstance(output, list):
            return output

        completed_at = time.time()
        result = list(output)
        for output_index, raw_item in enumerate(output):
            if not isinstance(raw_item, dict) or raw_item.get("type") != "reasoning":
                continue

            timing = reasoning_timing_by_index.get(output_index)
            if timing is None:
                timing = reasoning_timing_by_id.get(str(raw_item.get("id") or ""))
            if timing is None:
                continue

            started_at = timing["started_at"]
            ended_at = timing.get("ended_at", completed_at)
            item = dict(raw_item)
            item["started_at"] = started_at
            item["ended_at"] = ended_at
            item["duration"] = max(0, int(ended_at - started_at))
            result[output_index] = item

        return result

    def register_tool_call(item: dict, event: dict) -> tuple[dict, bool]:
        nonlocal tool_call_index

        output_index = event.get("output_index")
        item_id = item.get("id") or event.get("item_id")
        call_id = _tool_call_id_from_item(item, event)

        tool_info = None
        if output_index is not None:
            tool_info = tool_calls_by_output.get(output_index)
        for alias in (item_id, call_id):
            if tool_info is None and alias:
                tool_info = tool_calls_by_item_id.get(str(alias))

        if tool_info is not None:
            if output_index is not None:
                tool_calls_by_output[output_index] = tool_info
            for alias in (item_id, call_id):
                if alias:
                    tool_calls_by_item_id[str(alias)] = tool_info
            return tool_info, False

        tool_call_index += 1
        tool_info = {
            "index": tool_call_index,
            "id": call_id or item_id or f"call_{uuid.uuid4().hex[:12]}",
            "name": _tool_call_name_from_item(item),
        }
        if output_index is None:
            output_index = tool_call_index
        tool_calls_by_output[output_index] = tool_info
        for alias in (item_id, call_id, tool_info["id"]):
            if alias:
                tool_calls_by_item_id[str(alias)] = tool_info
        return tool_info, True

    async for event in events:
        event_type = event.get("type", "")
        response = event.get("response")
        if isinstance(response, dict) and response.get("model"):
            model_id = response["model"]

        if event.get("error") or event_type in {"response.failed", "response.incomplete"}:
            if not done_sent:
                response = event.get("response") if isinstance(event.get("response"), dict) else {}
                error = (
                    event.get("error")
                    or response.get("error")
                    or response.get("incomplete_details")
                )
                yield _openai_error_chunk(stream_id, model_id, error).encode()
                yield b"data: [DONE]\n\n"
                done_sent = True
            return

        if done_sent:
            continue

        if event_type == "response.created":
            response = event.get("response", {})
            if isinstance(response, dict) and response.get("id"):
                provider_response_id = str(response["id"])
            begin_reasoning_phase()
            continue

        if event_type == "response.output_text.delta":
            delta_text = event.get("delta", "")
            if isinstance(delta_text, dict):
                delta_text = delta_text.get("text") or delta_text.get("content") or ""
            if delta_text:
                yield _openai_chunk(stream_id, model_id, content=delta_text).encode()
            continue

        if event_type in (
            "response.reasoning_text.delta",
            "response.reasoning_summary_text.delta",
            "response.reasoning.delta",
        ):
            start_reasoning_timing({}, event)
            delta_text = event.get("delta", "")
            if delta_text:
                yield _openai_chunk(
                    stream_id, model_id, reasoning_content=delta_text
                ).encode()
            continue

        if event_type == "response.output_item.added":
            item = event.get("item", {})
            if isinstance(item, dict) and item.get("type") == "reasoning":
                start_reasoning_timing(item, event)
            if isinstance(item, dict) and item.get("type") == "function_call":
                tool_info, created = register_tool_call(item, event)
                if not created:
                    continue
                arguments = _stringify_tool_call_args(_tool_call_args_from_item(item))
                if arguments:
                    tool_call_arguments_seen.add(tool_info["index"])
                yield _openai_chunk(
                    stream_id,
                    model_id,
                    tool_calls=[
                        {
                            "index": tool_info["index"],
                            "id": tool_info["id"],
                            "type": "function",
                            "function": {
                                "name": tool_info["name"],
                                "arguments": arguments,
                            },
                        }
                    ],
                ).encode()
            continue

        if event_type == "response.output_item.done":
            item = event.get("item", {})
            if isinstance(item, dict) and item.get("type") == "reasoning":
                finish_reasoning_timing(item, event)
            if isinstance(item, dict) and item.get("type") == "function_call":
                tool_info, created = register_tool_call(item, event)
                arguments = _stringify_tool_call_args(_tool_call_args_from_item(item))
                if created:
                    if arguments:
                        tool_call_arguments_seen.add(tool_info["index"])
                    yield _openai_chunk(
                        stream_id,
                        model_id,
                        tool_calls=[
                            {
                                "index": tool_info["index"],
                                "id": tool_info["id"],
                                "type": "function",
                                "function": {
                                    "name": tool_info["name"],
                                    "arguments": arguments,
                                },
                            }
                        ],
                    ).encode()
                elif arguments and tool_info["index"] not in tool_call_arguments_seen:
                    tool_call_arguments_seen.add(tool_info["index"])
                    yield _openai_chunk(
                        stream_id,
                        model_id,
                        tool_calls=[
                            {
                                "index": tool_info["index"],
                                "function": {"arguments": arguments},
                            }
                        ],
                    ).encode()
            continue

        if event_type == "response.function_call_arguments.delta":
            delta_args = event.get("delta", "")
            output_index = event.get("output_index")
            item_id = event.get("item_id") or event.get("call_id")
            tool_info = None
            if output_index is not None:
                tool_info = tool_calls_by_output.get(output_index)
            if tool_info is None and item_id:
                tool_info = tool_calls_by_item_id.get(str(item_id))
            if delta_args and tool_info:
                tool_call_arguments_seen.add(tool_info["index"])
                yield _openai_chunk(
                    stream_id,
                    model_id,
                    tool_calls=[
                        {
                            "index": tool_info["index"],
                            "function": {"arguments": delta_args},
                        }
                    ],
                ).encode()
            continue

        if event_type == "response.function_call_arguments.done":
            item_id = event.get("item_id") or event.get("call_id")
            tool_info = tool_calls_by_item_id.get(str(item_id or ""))
            if tool_info is None:
                continue
            name = event.get("name") or tool_info.get("name") or ""
            arguments = _stringify_tool_call_args(event.get("arguments"))
            if tool_info["index"] in tool_call_arguments_seen:
                continue
            tool_call_arguments_seen.add(tool_info["index"])
            yield _openai_chunk(
                stream_id,
                model_id,
                tool_calls=[
                    {
                        "index": tool_info["index"],
                        "id": tool_info["id"],
                        "type": "function",
                        "function": {"name": name, "arguments": arguments},
                    }
                ],
            ).encode()
            continue

        if event_type == "response.completed":
            response = event.get("response", {})
            usage = response.get("usage", {}) if isinstance(response, dict) else {}
            if isinstance(response, dict) and response.get("id"):
                provider_response_id = str(response["id"])
            usage_obj = None
            if isinstance(usage, dict):
                usage_obj = dict(usage)
                if usage.get("input_tokens") is not None:
                    usage_obj.setdefault("prompt_tokens", usage.get("input_tokens", 0))
                if usage.get("output_tokens") is not None:
                    usage_obj.setdefault("completion_tokens", usage.get("output_tokens", 0))
                input_details = usage.get("input_tokens_details", {})
                if isinstance(input_details, dict) and input_details.get("cached_tokens") is not None:
                    usage_obj.setdefault(
                        "prompt_tokens_details",
                        {"cached_tokens": input_details.get("cached_tokens", 0) or 0},
                    )

            response_output = (
                response.get("output")
                if isinstance(response, dict)
                and isinstance(response.get("output"), list)
                else None
            )
            response_output = attach_reasoning_timings(response_output)

            yield _openai_chunk(
                stream_id,
                model_id,
                finish_reason="tool_calls" if tool_call_index >= 0 else "stop",
                usage=usage_obj,
                provider_response_id=provider_response_id,
                output=response_output,
            ).encode()
            yield b"data: [DONE]\n\n"
            done_sent = True
            continue

        if event_type in {
            "response.web_search_call.in_progress",
            "response.web_search_call.completed",
        }:
            completed = event_type.endswith(".completed")
            if completed:
                begin_reasoning_phase()
            yield (
                "data: "
                + json.dumps(
                    {
                        "event": {
                            "type": "status",
                            "data": {
                                "action": "web_search",
                                "description": (
                                    "Searched the web"
                                    if completed
                                    else "Searching the web"
                                ),
                                "done": completed,
                            },
                        }
                    },
                    ensure_ascii=False,
                )
                + "\n\n"
            ).encode()

    if not done_sent:
        yield b"data: [DONE]\n\n"


async def responses_stream_to_chat_completions(
    response: aiohttp.ClientResponse,
    model: str,
) -> AsyncIterator[bytes]:
    events = iter_responses_events(
        response.content.iter_any(),
        content_type=response.headers.get("Content-Type", ""),
    )
    async for chunk in responses_events_to_chat_completions_sse(
        events, model_id=model
    ):
        yield chunk
