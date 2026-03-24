from __future__ import annotations

import codecs
import json
import logging
import re
import time
import uuid
from typing import Any, AsyncIterator, Optional
from urllib.parse import urljoin, urlsplit, urlunsplit

import aiohttp
from fastapi import Request
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse

from open_webui.env import (
    AIOHTTP_CLIENT_READ_BUFFER_SIZE,
    AIOHTTP_CLIENT_SESSION_SSL,
    AIOHTTP_CLIENT_TIMEOUT,
    ENABLE_FORWARD_USER_INFO_HEADERS,
)
from open_webui.models.users import UserModel
from open_webui.utils.credit.usage import CreditDeduct
from open_webui.utils.headers import include_user_info_headers
from open_webui.utils.misc import stream_chunks_handler, stream_wrapper
from open_webui.utils.provider_models import resolve_connection_model

log = logging.getLogger(__name__)

DEFAULT_ANTHROPIC_VERSION = "2023-06-01"
FIXED_CACHE_CONTROL = {"type": "ephemeral", "ttl": "1h"}
ALL_EFFORT_LEVELS = ["low", "medium", "high", "max"]

MODEL_EFFORT_MAP: dict[str, list[str]] = {
    "claude-sonnet-4-6": ["low", "medium", "high", "max"],
    "claude-opus-4-6": ["low", "medium", "high", "max"],
}

DATA_URL_RE = re.compile(r"^data:(?P<mime>[^;]+);base64,(?P<data>.+)$", re.DOTALL)


def _normalize_anthropic_api_base(url: str) -> str:
    base = (url or "").strip().rstrip("/")
    if not base:
        return base

    parts = urlsplit(base)
    path = parts.path.rstrip("/")
    path = f"{path}/v1" if path else "/v1"

    return urlunsplit(
        (parts.scheme, parts.netloc, path, parts.query, parts.fragment)
    ).rstrip("/")


def _normalize_effort(value: Optional[str]) -> str:
    effort = str(value or "").strip().lower()
    if not effort or effort in ("none", "chat"):
        return "Chat"
    if effort == "xhigh":
        return "max"
    if effort in ALL_EFFORT_LEVELS:
        return effort
    return "Chat"


def _validate_effort(model: str, effort: str) -> str:
    family = None
    for key in sorted(MODEL_EFFORT_MAP, key=len, reverse=True):
        if model.startswith(key):
            family = key
            break

    if family is None or effort not in ALL_EFFORT_LEVELS:
        return effort

    allowed = MODEL_EFFORT_MAP[family]
    if effort in allowed:
        return effort

    requested_idx = ALL_EFFORT_LEVELS.index(effort)
    candidate = allowed[0]
    for level in allowed:
        if ALL_EFFORT_LEVELS.index(level) <= requested_idx:
            candidate = level
    return candidate


def _resolve_anthropic_target_model(
    api_config: Optional[dict], requested_model: str, effort: str
) -> tuple[str, str]:
    mapping = resolve_connection_model(
        "anthropic", (api_config or {}).get("model_ids", []), requested_model
    )
    if not mapping:
        return requested_model, effort

    if effort == "Chat":
        if mapping.get("chat_model"):
            return str(mapping["chat_model"]), "Chat"
        if mapping.get("messages_model"):
            return str(mapping["messages_model"]), "low"

    if mapping.get("messages_model"):
        return str(mapping["messages_model"]), effort
    if mapping.get("chat_model"):
        return str(mapping["chat_model"]), "Chat"

    return requested_model, effort


def _clean_beta_values(values: Any) -> list[str]:
    if values is None:
        return []
    if isinstance(values, str):
        return [item.strip() for item in values.split(",") if item.strip()]
    if isinstance(values, list):
        return [str(item).strip() for item in values if str(item).strip()]
    value = str(values).strip()
    return [value] if value else []


def _build_anthropic_headers(
    key: str,
    api_config: Optional[dict],
    *,
    user: Optional[UserModel] = None,
    extra_beta: Optional[list[str]] = None,
) -> dict:
    cfg = api_config or {}
    headers: dict[str, str] = {"Content-Type": "application/json", "Accept": "application/json"}

    custom_headers = cfg.get("headers")
    if isinstance(custom_headers, dict):
        for header_key, header_value in custom_headers.items():
            if header_value is not None:
                headers[str(header_key)] = str(header_value)

    lower_keys = {key_name.lower(): key_name for key_name in headers.keys()}
    if "anthropic-version" not in lower_keys:
        headers["anthropic-version"] = str(
            cfg.get("anthropic_version") or DEFAULT_ANTHROPIC_VERSION
        )

    auth_type = str(cfg.get("auth_type") or "x-api-key").strip().lower()
    if key and "authorization" not in lower_keys and "x-api-key" not in lower_keys:
        if auth_type in ("bearer", "authorization", "openai"):
            headers["Authorization"] = f"Bearer {key}"
            headers["x-api-key"] = key
        elif auth_type not in ("none", "custom", "manual"):
            headers["x-api-key"] = key

    beta_values: list[str] = []
    beta_values.extend(_clean_beta_values(cfg.get("anthropic_beta")))
    beta_values.extend(_clean_beta_values(extra_beta))
    if beta_values:
        merged: list[str] = []
        seen: set[str] = set()
        for beta in beta_values:
            if beta in seen:
                continue
            seen.add(beta)
            merged.append(beta)
        headers["anthropic-beta"] = ",".join(merged)

    if ENABLE_FORWARD_USER_INFO_HEADERS and user:
        headers = include_user_info_headers(headers, user)

    return headers


async def _content_to_anthropic_blocks(content: Any) -> list[dict]:
    if content is None:
        return []
    if isinstance(content, str):
        return [{"type": "text", "text": content}] if content else []
    if not isinstance(content, list):
        return [{"type": "text", "text": str(content)}]

    blocks: list[dict] = []
    for part in content:
        if not isinstance(part, dict):
            blocks.append({"type": "text", "text": str(part)})
            continue

        part_type = part.get("type")
        if part_type == "text":
            text = part.get("text") or ""
            if text:
                blocks.append({"type": "text", "text": text})
            continue

        if part_type == "image_url":
            image_url = part.get("image_url")
            url = image_url.get("url") if isinstance(image_url, dict) else str(image_url or "")
            if not url:
                continue
            match = DATA_URL_RE.match(url)
            if match:
                blocks.append(
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": match.group("mime") or "image/png",
                            "data": match.group("data") or "",
                        },
                    }
                )
            elif url.startswith("http://") or url.startswith("https://"):
                blocks.append(
                    {
                        "type": "image",
                        "source": {"type": "url", "url": url},
                    }
                )
            continue

        if part_type in ("file", "input_file"):
            continue

        blocks.append({"type": "text", "text": str(part)})

    return blocks


async def _openai_messages_to_anthropic(
    messages: list[dict],
) -> tuple[list[dict], list[dict]]:
    system_blocks: list[dict] = []
    anthropic_messages: list[dict] = []

    for message in messages or []:
        if not isinstance(message, dict):
            continue

        role = message.get("role", "user")
        content = message.get("content")

        if role == "system":
            for block in await _content_to_anthropic_blocks(content):
                if block.get("type") == "text" and block.get("text"):
                    system_blocks.append(block)
            continue

        if role in ("tool", "function"):
            tool_call_id = message.get("tool_call_id") or message.get("id") or ""
            tool_output = content
            if not isinstance(tool_output, str):
                tool_output = json.dumps(tool_output, ensure_ascii=False, default=str)
            anthropic_messages.append(
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": str(tool_call_id),
                            "content": str(tool_output or ""),
                        }
                    ],
                }
            )
            continue

        blocks = await _content_to_anthropic_blocks(content)
        if role == "assistant":
            tool_calls = message.get("tool_calls") or []
            for tool_call in tool_calls:
                if not isinstance(tool_call, dict):
                    continue
                function = tool_call.get("function") or {}
                arguments = function.get("arguments", "{}") if isinstance(function, dict) else "{}"
                try:
                    parsed_arguments = (
                        json.loads(arguments) if isinstance(arguments, str) else arguments
                    )
                except Exception:
                    parsed_arguments = {"_raw": str(arguments)}
                blocks.append(
                    {
                        "type": "tool_use",
                        "id": str(tool_call.get("id") or f"toolu_{uuid.uuid4().hex[:24]}"),
                        "name": str(function.get("name") if isinstance(function, dict) else ""),
                        "input": parsed_arguments or {},
                    }
                )

        if blocks:
            anthropic_messages.append(
                {
                    "role": "assistant" if role == "assistant" else "user",
                    "content": blocks,
                }
            )

    return system_blocks, anthropic_messages


def _openai_tools_to_anthropic(tools: list[dict]) -> list[dict]:
    anthropic_tools: list[dict] = []
    for tool in tools or []:
        if not isinstance(tool, dict):
            continue
        if tool.get("type") == "function":
            function = tool.get("function") or {}
            if not isinstance(function, dict) or not function.get("name"):
                continue
            anthropic_tools.append(
                {
                    "name": str(function["name"]),
                    "description": str(function.get("description", "")),
                    "input_schema": function.get(
                        "parameters", {"type": "object", "properties": {}}
                    ),
                }
            )
            continue
        if tool.get("name"):
            anthropic_tools.append(tool)
    return anthropic_tools


def _openai_tool_choice_to_anthropic(tool_choice: Any) -> Optional[dict]:
    if tool_choice is None:
        return None
    if isinstance(tool_choice, str):
        value = tool_choice.strip().lower()
        if value == "auto":
            return {"type": "auto"}
        if value in ("any", "required"):
            return {"type": "any"}
        return None
    if isinstance(tool_choice, dict) and tool_choice.get("type") == "function":
        function = tool_choice.get("function") or {}
        if isinstance(function, dict) and function.get("name"):
            return {"type": "tool", "name": str(function["name"])}
    return None


def _openai_chunk(
    stream_id: str,
    model: str,
    *,
    content: str = "",
    reasoning_content: str = "",
    tool_calls: Optional[list] = None,
    finish_reason: Optional[str] = None,
    usage: Optional[dict] = None,
) -> str:
    delta: dict[str, Any] = {}
    if content:
        delta["content"] = content
    if reasoning_content:
        delta["reasoning_content"] = reasoning_content
    if tool_calls:
        delta["tool_calls"] = tool_calls

    payload: dict[str, Any] = {
        "id": stream_id,
        "object": "chat.completion.chunk",
        "created": int(time.time()),
        "model": model,
        "choices": [
            {
                "index": 0,
                "delta": delta,
                "finish_reason": finish_reason,
            }
        ],
    }
    if usage:
        payload["usage"] = usage
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


async def _post_with_redirect(
    session: aiohttp.ClientSession,
    url: str,
    *,
    json_data: dict,
    headers: dict,
) -> aiohttp.ClientResponse:
    current_url = url
    for _ in range(5):
        response = await session.post(
            current_url,
            json=json_data,
            headers=headers,
            ssl=AIOHTTP_CLIENT_SESSION_SSL,
            allow_redirects=False,
        )
        if response.status in (301, 302, 307, 308) and response.headers.get("Location"):
            redirect_url = urljoin(current_url, response.headers["Location"])
            response.release()
            current_url = redirect_url
            continue
        return response
    raise RuntimeError(f"Too many redirects from {url}")


async def _anthropic_stream_to_openai(
    response: aiohttp.ClientResponse,
    model: str,
) -> AsyncIterator[bytes]:
    stream_id = f"chatcmpl-{uuid.uuid4().hex[:12]}"
    decoder = codecs.getincrementaldecoder("utf-8")()
    buffer = ""

    tool_call_index = -1
    tool_calls_by_block_index: dict[int, dict[str, Any]] = {}

    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None

    async for raw in response.content.iter_any():
        if not raw:
            continue
        chunk = decoder.decode(raw, False)
        if not chunk:
            continue
        buffer += chunk

        while "\n\n" in buffer:
            frame, buffer = buffer.split("\n\n", 1)
            if not frame.strip():
                continue

            data_lines: list[str] = []
            for raw_line in frame.splitlines():
                line = raw_line.rstrip("\r")
                if line.startswith("data:"):
                    data_lines.append(line[5:].lstrip())
            if not data_lines:
                continue

            try:
                event = json.loads("\n".join(data_lines).strip())
            except Exception:
                continue

            if not isinstance(event, dict):
                continue

            event_type = event.get("type", "")
            if event_type == "ping":
                continue

            if event_type == "message_start":
                usage = event.get("message", {}).get("usage") or {}
                if isinstance(usage, dict) and usage.get("input_tokens") is not None:
                    prompt_tokens = int(usage.get("input_tokens") or 0)
                continue

            if event_type == "content_block_start":
                block = event.get("content_block") or {}
                block_index = event.get("index")
                if (
                    isinstance(block, dict)
                    and block.get("type") == "tool_use"
                    and isinstance(block_index, int)
                ):
                    tool_call_index += 1
                    tool_info = {
                        "index": tool_call_index,
                        "id": str(block.get("id") or f"toolu_{uuid.uuid4().hex[:24]}"),
                        "name": str(block.get("name") or ""),
                    }
                    tool_calls_by_block_index[block_index] = tool_info
                    yield _openai_chunk(
                        stream_id,
                        model,
                        tool_calls=[
                            {
                                "index": tool_info["index"],
                                "id": tool_info["id"],
                                "type": "function",
                                "function": {
                                    "name": tool_info["name"],
                                    "arguments": "",
                                },
                            }
                        ],
                    ).encode()
                continue

            if event_type == "content_block_delta":
                delta = event.get("delta") or {}
                delta_type = delta.get("type", "")
                block_index = event.get("index")

                if delta_type == "thinking_delta":
                    thinking = delta.get("thinking") or ""
                    if thinking:
                        yield _openai_chunk(
                            stream_id, model, reasoning_content=thinking
                        ).encode()
                    continue

                if delta_type == "text_delta":
                    text = delta.get("text") or ""
                    if text:
                        yield _openai_chunk(stream_id, model, content=text).encode()
                    continue

                if delta_type == "input_json_delta":
                    partial_json = delta.get("partial_json") or ""
                    tool_info = (
                        tool_calls_by_block_index.get(block_index)
                        if isinstance(block_index, int)
                        else None
                    )
                    if partial_json and tool_info:
                        yield _openai_chunk(
                            stream_id,
                            model,
                            tool_calls=[
                                {
                                    "index": tool_info["index"],
                                    "function": {"arguments": partial_json},
                                }
                            ],
                        ).encode()
                continue

            if event_type == "message_delta":
                delta = event.get("delta") or {}
                usage = event.get("usage") or {}
                if isinstance(usage, dict) and usage.get("output_tokens") is not None:
                    completion_tokens = int(usage.get("output_tokens") or 0)

                finish_reason = {
                    "end_turn": "stop",
                    "max_tokens": "length",
                    "tool_use": "tool_calls",
                }.get(delta.get("stop_reason"), "stop")

                usage_payload = None
                if prompt_tokens is not None and completion_tokens is not None:
                    cache_read = int(usage.get("cache_read_input_tokens") or 0)
                    cache_write = int(usage.get("cache_creation_input_tokens") or 0)
                    adjusted_input = prompt_tokens + cache_read + cache_write
                    usage_payload = {
                        "prompt_tokens": adjusted_input,
                        "completion_tokens": completion_tokens,
                        "total_tokens": adjusted_input + completion_tokens,
                        "prompt_tokens_details": {
                            "cached_tokens": cache_read,
                            "cached_tokens_write": cache_write,
                        },
                    }

                if delta.get("stop_reason"):
                    yield _openai_chunk(
                        stream_id,
                        model,
                        finish_reason=finish_reason,
                        usage=usage_payload,
                    ).encode()
                continue

            if event_type == "message_stop":
                yield b"data: [DONE]\n\n"
                return

    yield b"data: [DONE]\n\n"


def _anthropic_response_to_openai(response_data: dict, model: str) -> dict:
    content_text = ""
    reasoning_text = ""
    tool_calls: list[dict] = []
    tool_call_index = 0

    for block in response_data.get("content", []) or []:
        if not isinstance(block, dict):
            continue
        block_type = block.get("type", "")
        if block_type == "text":
            content_text += str(block.get("text") or "")
            continue
        if block_type == "thinking":
            reasoning_text += str(block.get("thinking") or "")
            continue
        if block_type == "tool_use":
            tool_calls.append(
                {
                    "id": str(block.get("id") or f"toolu_{uuid.uuid4().hex[:24]}"),
                    "type": "function",
                    "index": tool_call_index,
                    "function": {
                        "name": str(block.get("name") or ""),
                        "arguments": json.dumps(
                            block.get("input") or {}, ensure_ascii=False
                        ),
                    },
                }
            )
            tool_call_index += 1

    usage = response_data.get("usage") or {}
    input_tokens = int(usage.get("input_tokens") or 0)
    output_tokens = int(usage.get("output_tokens") or 0)
    cache_read = int(usage.get("cache_read_input_tokens") or 0)
    cache_write = int(usage.get("cache_creation_input_tokens") or 0)
    adjusted_input = input_tokens + cache_read + cache_write

    message: dict[str, Any] = {"role": "assistant", "content": content_text}
    if reasoning_text:
        message["reasoning_content"] = reasoning_text
    if tool_calls:
        message["tool_calls"] = tool_calls

    finish_reason = {
        "end_turn": "stop",
        "max_tokens": "length",
        "tool_use": "tool_calls",
    }.get(response_data.get("stop_reason"), "stop")

    return {
        "id": response_data.get("id", f"chatcmpl-{uuid.uuid4().hex[:12]}"),
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": message,
                "finish_reason": finish_reason,
            }
        ],
        "usage": {
            "prompt_tokens": adjusted_input,
            "completion_tokens": output_tokens,
            "total_tokens": adjusted_input + output_tokens,
            "prompt_tokens_details": {
                "cached_tokens": cache_read,
                "cached_tokens_write": cache_write,
            },
        },
    }


async def generate_chat_completion(
    request: Request,
    form_data: dict,
    user,
    *,
    url: str,
    key: str,
    api_config: Optional[dict] = None,
    model_id: str = "",
):
    payload = {**form_data}
    payload.pop("metadata", None)
    frontend_model = model_id or payload.get("model", "")
    requested_model = payload.get("model") or frontend_model
    stream = bool(payload.get("stream", True))

    cfg = api_config or {}
    effort = _normalize_effort(payload.pop("reasoning_effort", None))
    tools = payload.get("tools") or []

    if effort == "Chat" and tools:
        effort = "low"

    upstream_model, resolved_effort = _resolve_anthropic_target_model(
        cfg, requested_model, effort
    )
    api_base = _normalize_anthropic_api_base(url)

    if resolved_effort == "Chat":
        chat_payload = {
            "model": upstream_model,
            "messages": payload.get("messages", []),
            "stream": stream,
        }
        for key_name in ("max_tokens", "temperature", "top_p", "stop"):
            if key_name in payload:
                chat_payload[key_name] = payload[key_name]

        headers = _build_anthropic_headers(key, cfg, user=user)
        if key and not any(header.lower() == "authorization" for header in headers):
            headers["Authorization"] = f"Bearer {key}"

        session = None
        response = None
        streaming = False

        try:
            session = aiohttp.ClientSession(
                trust_env=True,
                timeout=aiohttp.ClientTimeout(total=AIOHTTP_CLIENT_TIMEOUT),
                read_bufsize=AIOHTTP_CLIENT_READ_BUFFER_SIZE,
            )
            response = await _post_with_redirect(
                session,
                f"{api_base}/chat/completions",
                json_data=chat_payload,
                headers=headers,
            )

            if "text/event-stream" in response.headers.get("Content-Type", ""):
                streaming = True
                return StreamingResponse(
                    stream_wrapper(
                        user, frontend_model, form_data, response, session, stream_chunks_handler
                    ),
                    status_code=response.status,
                    headers=dict(response.headers),
                )

            try:
                response_data = await response.json()
            except Exception:
                response_data = await response.text()

            if response.status >= 400:
                if isinstance(response_data, (dict, list)):
                    return JSONResponse(status_code=response.status, content=response_data)
                return PlainTextResponse(status_code=response.status, content=str(response_data))

            with CreditDeduct(
                user=user,
                model_id=frontend_model,
                body=form_data,
                is_stream=False,
            ) as credit_deduct:
                credit_deduct.run(response=response_data)
                return credit_deduct.add_usage_to_resp(response_data)
        finally:
            if not streaming:
                if response:
                    response.close()
                if session:
                    await session.close()

    system_blocks, anthropic_messages = await _openai_messages_to_anthropic(
        payload.get("messages", [])
    )

    anthropic_payload: dict[str, Any] = {
        "model": upstream_model,
        "messages": anthropic_messages,
        "max_tokens": payload.get("max_tokens", 64000),
        "stream": stream,
        "thinking": {"type": "adaptive"},
        "output_config": {"effort": _validate_effort(upstream_model, resolved_effort)},
        "cache_control": dict(FIXED_CACHE_CONTROL),
        "metadata": {"user_id": str(user.id if user else "anonymous")},
    }
    if system_blocks:
        anthropic_payload["system"] = system_blocks

    stop = payload.get("stop")
    if isinstance(stop, list) and stop:
        anthropic_payload["stop_sequences"] = stop
    elif isinstance(stop, str) and stop.strip():
        anthropic_payload["stop_sequences"] = [stop.strip()]

    anthropic_tools = _openai_tools_to_anthropic(tools)
    if anthropic_tools:
        anthropic_payload["tools"] = anthropic_tools
        tool_choice = _openai_tool_choice_to_anthropic(payload.get("tool_choice"))
        if tool_choice:
            anthropic_payload["tool_choice"] = tool_choice

    headers = _build_anthropic_headers(key, cfg, user=user)

    session = None
    response = None
    streaming = False

    try:
        session = aiohttp.ClientSession(
            trust_env=True,
            timeout=aiohttp.ClientTimeout(total=AIOHTTP_CLIENT_TIMEOUT),
            read_bufsize=AIOHTTP_CLIENT_READ_BUFFER_SIZE,
        )
        response = await _post_with_redirect(
            session,
            f"{api_base}/messages",
            json_data=anthropic_payload,
            headers=headers,
        )

        if response.status >= 400:
            try:
                error_body = await response.json()
            except Exception:
                error_body = await response.text()
            if isinstance(error_body, (dict, list)):
                return JSONResponse(status_code=response.status, content=error_body)
            return PlainTextResponse(status_code=response.status, content=str(error_body))

        if stream and "text/event-stream" in response.headers.get("Content-Type", ""):
            streaming = True

            async def _stream_generator():
                try:
                    with CreditDeduct(
                        user=user,
                        model_id=frontend_model,
                        body=form_data,
                        is_stream=True,
                    ) as credit_deduct:
                        async for chunk in _anthropic_stream_to_openai(
                            response, frontend_model
                        ):
                            credit_deduct.run(response=chunk)
                            yield chunk
                        yield credit_deduct.usage_message
                finally:
                    response.close()
                    await session.close()

            return StreamingResponse(
                _stream_generator(),
                media_type="text/event-stream",
                headers={
                    "Cache-Control": "no-cache",
                    "Connection": "keep-alive",
                    "X-Accel-Buffering": "no",
                },
            )

        response_data = await response.json()
        openai_response = _anthropic_response_to_openai(response_data, frontend_model)

        with CreditDeduct(
            user=user,
            model_id=frontend_model,
            body=form_data,
            is_stream=False,
        ) as credit_deduct:
            credit_deduct.run(response=openai_response)
            return credit_deduct.add_usage_to_resp(openai_response)
    finally:
        if not streaming:
            if response:
                response.close()
            if session:
                await session.close()
