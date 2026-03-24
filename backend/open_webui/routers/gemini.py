from __future__ import annotations

import codecs
import json
import logging
import re
import time
import uuid
from typing import Any, AsyncIterator, Optional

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

DATA_URL_RE = re.compile(r"^data:(?P<mime>[^;]+);base64,(?P<data>.+)$", re.DOTALL)

THINKING_BUDGET_MAP = {
    "low": 128,
    "medium": 512,
    "high": -1,
}

THINKING_LEVEL_MAP = {
    "low": "low",
    "medium": "high",
    "high": "high",
}


def _normalize_effort(value: Optional[str]) -> str:
    effort = str(value or "").strip().lower()
    if not effort or effort in ("none", "chat"):
        return "Chat"
    if effort == "flash":
        return "Flash"
    if effort in ("low", "medium", "high"):
        return effort
    return "Chat"


def _resolve_gemini_target_model(
    api_config: Optional[dict], requested_model: str, effort: str
) -> tuple[str, str]:
    mapping = resolve_connection_model(
        "gemini", (api_config or {}).get("model_ids", []), requested_model
    )
    if not mapping:
        return requested_model, effort

    if effort == "Flash":
        if mapping.get("flash_model"):
            return str(mapping["flash_model"]), "Flash"
        if mapping.get("chat_model"):
            return str(mapping["chat_model"]), "Chat"

    if effort == "Chat":
        if mapping.get("chat_model"):
            return str(mapping["chat_model"]), "Chat"
        if mapping.get("flash_model"):
            return str(mapping["flash_model"]), "Flash"
        if mapping.get("think_model"):
            return str(mapping["think_model"]), "low"

    if mapping.get("think_model"):
        return str(mapping["think_model"]), effort
    if mapping.get("chat_model"):
        return str(mapping["chat_model"]), "Chat"
    if mapping.get("flash_model"):
        return str(mapping["flash_model"]), "Flash"

    return requested_model, effort


def _resolve_gemini_bases(url: str) -> tuple[str, str, str]:
    base = (url or "").strip().rstrip("/")
    if not base:
        return "", "", ""
    return f"{base}/v1", f"{base}/v1beta", f"{base}/upload/v1beta"


def _build_gemini_headers(
    key: str,
    api_config: Optional[dict] = None,
    *,
    user: Optional[UserModel] = None,
) -> dict:
    cfg = api_config or {}
    headers: dict[str, str] = {"Content-Type": "application/json"}

    custom_headers = cfg.get("headers")
    if isinstance(custom_headers, dict):
        for header_key, header_value in custom_headers.items():
            if header_value is not None:
                headers[str(header_key)] = str(header_value)

    lower_keys = {header.lower(): header for header in headers.keys()}
    auth_type = str(cfg.get("auth_type") or "x-goog-api-key").strip().lower()
    if key and "authorization" not in lower_keys and "x-goog-api-key" not in lower_keys:
        if auth_type in ("bearer", "authorization", "openai"):
            headers["Authorization"] = f"Bearer {key}"
        elif auth_type not in ("none", "custom", "manual"):
            headers["x-goog-api-key"] = key

    if ENABLE_FORWARD_USER_INFO_HEADERS and user:
        headers = include_user_info_headers(headers, user)

    return headers


def _contains_native_web_tool(tools: list[dict]) -> bool:
    for tool in tools or []:
        if not isinstance(tool, dict):
            continue
        tool_type = str(tool.get("type") or "")
        if tool_type.startswith(("web_search", "web_fetch")):
            return True
    return False


def _openai_messages_to_gemini(messages: list[dict]) -> tuple[dict, list[dict]]:
    system_instruction = {"parts": []}
    contents: list[dict] = []

    for message in messages or []:
        if not isinstance(message, dict):
            continue

        role = message.get("role", "user")
        content = message.get("content")

        if role == "system":
            if isinstance(content, str):
                if content:
                    system_instruction["parts"].append({"text": content})
            elif isinstance(content, list):
                for part in content:
                    if isinstance(part, dict) and part.get("type") == "text":
                        text = part.get("text") or ""
                        if text:
                            system_instruction["parts"].append({"text": text})
            continue

        gemini_role = "model" if role == "assistant" else role
        parts: list[dict] = []

        if isinstance(content, str):
            if content:
                parts.append({"text": content})
        elif isinstance(content, list):
            for part in content:
                if not isinstance(part, dict):
                    parts.append({"text": str(part)})
                    continue

                part_type = part.get("type")
                if part_type == "text":
                    text = part.get("text") or ""
                    if text:
                        parts.append({"text": text})
                    continue

                if part_type == "image_url":
                    image_url = part.get("image_url")
                    url = image_url.get("url") if isinstance(image_url, dict) else str(image_url or "")
                    if not url:
                        continue
                    match = DATA_URL_RE.match(url)
                    if match:
                        parts.append(
                            {
                                "inline_data": {
                                    "mime_type": match.group("mime") or "image/png",
                                    "data": match.group("data") or "",
                                }
                            }
                        )
                    continue

                if part_type in ("file", "input_file"):
                    continue

                parts.append({"text": str(part)})
        elif content is not None:
            parts.append({"text": str(content)})

        if parts:
            contents.append({"role": gemini_role, "parts": parts})

    return system_instruction, contents


def _openai_tools_to_gemini(tools: list[dict]) -> list[dict]:
    function_declarations: list[dict] = []
    for tool in tools or []:
        if not isinstance(tool, dict):
            continue
        if tool.get("type") != "function":
            continue
        function = tool.get("function") or {}
        if not isinstance(function, dict) or not function.get("name"):
            continue
        declaration: dict[str, Any] = {
            "name": str(function["name"]),
            "description": str(function.get("description", "")),
        }
        if function.get("parameters") is not None:
            declaration["parameters"] = function["parameters"]
        function_declarations.append(declaration)

    return [{"function_declarations": function_declarations}] if function_declarations else []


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


async def _gemini_stream_to_openai(
    response: aiohttp.ClientResponse,
    model: str,
) -> AsyncIterator[bytes]:
    stream_id = f"chatcmpl-{uuid.uuid4().hex[:12]}"
    decoder = codecs.getincrementaldecoder("utf-8")()
    buffer = ""
    tool_call_index = -1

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

            for candidate in event.get("candidates", []) or []:
                content = candidate.get("content") or {}
                for part in content.get("parts", []) or []:
                    if not isinstance(part, dict):
                        continue

                    if part.get("thought") and part.get("text"):
                        yield _openai_chunk(
                            stream_id, model, reasoning_content=str(part["text"])
                        ).encode()
                        continue

                    if part.get("text"):
                        yield _openai_chunk(
                            stream_id, model, content=str(part["text"])
                        ).encode()

                    if "functionCall" in part:
                        function_call = part["functionCall"]
                        tool_call_index += 1
                        yield _openai_chunk(
                            stream_id,
                            model,
                            tool_calls=[
                                {
                                    "index": tool_call_index,
                                    "id": f"call_{uuid.uuid4().hex[:12]}",
                                    "type": "function",
                                    "function": {
                                        "name": str(function_call.get("name") or ""),
                                        "arguments": json.dumps(
                                            function_call.get("args") or {},
                                            ensure_ascii=False,
                                        ),
                                    },
                                }
                            ],
                        ).encode()

            usage_metadata = event.get("usageMetadata") or {}
            if isinstance(usage_metadata, dict):
                prompt_tokens = int(usage_metadata.get("promptTokenCount") or 0)
                completion_tokens = int(usage_metadata.get("candidatesTokenCount") or 0)
                thoughts_tokens = int(usage_metadata.get("thoughtsTokenCount") or 0)
                total_tokens = int(usage_metadata.get("totalTokenCount") or 0)
                completion_tokens += thoughts_tokens
                if total_tokens <= 0:
                    total_tokens = prompt_tokens + completion_tokens
                usage = {
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "total_tokens": total_tokens,
                    "prompt_tokens_details": {
                        "cached_tokens": int(
                            usage_metadata.get("cachedContentTokenCount") or 0
                        )
                    },
                }
                yield _openai_chunk(stream_id, model, usage=usage).encode()

    finish_reason = "tool_calls" if tool_call_index >= 0 else "stop"
    yield _openai_chunk(stream_id, model, finish_reason=finish_reason).encode()
    yield b"data: [DONE]\n\n"


def _gemini_response_to_openai(response_data: dict, model: str) -> dict:
    content_text = ""
    tool_calls: list[dict] = []
    tool_call_index = 0

    for candidate in response_data.get("candidates", []) or []:
        content = candidate.get("content") or {}
        for part in content.get("parts", []) or []:
            if not isinstance(part, dict):
                continue
            if part.get("thought"):
                continue
            if part.get("text"):
                content_text += str(part["text"])
            if "functionCall" in part:
                function_call = part["functionCall"]
                tool_calls.append(
                    {
                        "id": f"call_{uuid.uuid4().hex[:12]}",
                        "type": "function",
                        "index": tool_call_index,
                        "function": {
                            "name": str(function_call.get("name") or ""),
                            "arguments": json.dumps(
                                function_call.get("args") or {}, ensure_ascii=False
                            ),
                        },
                    }
                )
                tool_call_index += 1

    usage_metadata = response_data.get("usageMetadata") or {}
    prompt_tokens = int(usage_metadata.get("promptTokenCount") or 0)
    completion_tokens = int(usage_metadata.get("candidatesTokenCount") or 0)
    thoughts_tokens = int(usage_metadata.get("thoughtsTokenCount") or 0)
    completion_tokens += thoughts_tokens
    total_tokens = int(usage_metadata.get("totalTokenCount") or 0)
    if total_tokens <= 0:
        total_tokens = prompt_tokens + completion_tokens

    message: dict[str, Any] = {"role": "assistant", "content": content_text}
    if tool_calls:
        message["tool_calls"] = tool_calls

    return {
        "id": f"chatcmpl-{uuid.uuid4().hex[:12]}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": message,
                "finish_reason": "tool_calls" if tool_calls else "stop",
            }
        ],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
            "prompt_tokens_details": {
                "cached_tokens": int(usage_metadata.get("cachedContentTokenCount") or 0)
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

    if effort in ("Flash", "Chat") and _contains_native_web_tool(tools):
        effort = "low"

    upstream_model, resolved_effort = _resolve_gemini_target_model(
        cfg, requested_model, effort
    )
    chat_base, native_base, _ = _resolve_gemini_bases(url)

    if resolved_effort in ("Flash", "Chat"):
        chat_payload = {
            "model": upstream_model,
            "messages": payload.get("messages", []),
            "stream": stream,
        }
        for key_name in ("max_tokens", "temperature", "top_p", "tools", "tool_choice"):
            if key_name in payload:
                chat_payload[key_name] = payload[key_name]

        headers = _build_gemini_headers(key, cfg, user=user)

        session = None
        response = None
        streaming = False

        try:
            session = aiohttp.ClientSession(
                trust_env=True,
                timeout=aiohttp.ClientTimeout(total=AIOHTTP_CLIENT_TIMEOUT),
                read_bufsize=AIOHTTP_CLIENT_READ_BUFFER_SIZE,
            )
            response = await session.post(
                f"{chat_base}/chat/completions",
                json=chat_payload,
                headers=headers,
                ssl=AIOHTTP_CLIENT_SESSION_SSL,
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

    system_instruction, contents = _openai_messages_to_gemini(payload.get("messages", []))
    generation_config: dict[str, Any] = {}
    if resolved_effort in ("Flash", "Chat"):
        if upstream_model.startswith("gemini-2.5") or "2.5" in upstream_model:
            generation_config["thinkingConfig"] = {"thinkingBudget": 0}
    elif upstream_model.startswith("gemini-2.5") or "2.5" in upstream_model:
        thinking_config = {
            "thinkingBudget": THINKING_BUDGET_MAP.get(resolved_effort, -1)
        }
        generation_config["thinkingConfig"] = thinking_config
    else:
        thinking_config = {
            "includeThoughts": True,
            "thinkingLevel": THINKING_LEVEL_MAP.get(resolved_effort, resolved_effort),
        }
        generation_config["thinkingConfig"] = thinking_config

    if payload.get("max_tokens") is not None:
        generation_config["maxOutputTokens"] = payload["max_tokens"]
    if payload.get("temperature") is not None:
        generation_config["temperature"] = payload["temperature"]
    if payload.get("top_p") is not None:
        generation_config["topP"] = payload["top_p"]
    if payload.get("stop") is not None:
        generation_config["stopSequences"] = (
            payload["stop"]
            if isinstance(payload["stop"], list)
            else [str(payload["stop"])]
        )

    gemini_payload: dict[str, Any] = {
        "contents": contents,
        "generationConfig": generation_config,
    }
    if system_instruction["parts"]:
        gemini_payload["systemInstruction"] = system_instruction

    gemini_tools = _openai_tools_to_gemini(tools)
    if gemini_tools:
        gemini_payload["tools"] = gemini_tools

    cached_content = cfg.get("cached_content") or cfg.get("google_cached_content")
    if cached_content:
        gemini_payload["cachedContent"] = cached_content

    request_url = (
        f"{native_base}/models/{upstream_model}:streamGenerateContent?alt=sse"
        if stream
        else f"{native_base}/models/{upstream_model}:generateContent"
    )
    headers = _build_gemini_headers(key, cfg, user=user)

    session = None
    response = None
    streaming = False

    try:
        session = aiohttp.ClientSession(
            trust_env=True,
            timeout=aiohttp.ClientTimeout(total=AIOHTTP_CLIENT_TIMEOUT),
            read_bufsize=AIOHTTP_CLIENT_READ_BUFFER_SIZE,
        )
        response = await session.post(
            request_url,
            json=gemini_payload,
            headers=headers,
            ssl=AIOHTTP_CLIENT_SESSION_SSL,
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
                        async for chunk in _gemini_stream_to_openai(response, frontend_model):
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
        openai_response = _gemini_response_to_openai(response_data, frontend_model)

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
