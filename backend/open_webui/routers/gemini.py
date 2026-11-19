from __future__ import annotations

import codecs
import hashlib
import json
import logging
import re
import time
import uuid
from typing import Any, AsyncIterator, Optional

import aiohttp
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse

from open_webui.env import (
    AIOHTTP_CLIENT_READ_BUFFER_SIZE,
    AIOHTTP_CLIENT_SESSION_SSL,
    AIOHTTP_CLIENT_TIMEOUT,
    ENABLE_FORWARD_USER_INFO_HEADERS,
)
from open_webui.models.users import UserModel
from open_webui.utils.anthropic_replay import strip_anthropic_private_fields
from open_webui.utils.credit.usage import CreditDeduct
from open_webui.utils.new_api_billing import (
    extract_new_api_request_id,
    resolve_new_api_usage,
    settle_credit_deduct_from_new_api,
)
from open_webui.utils.headers import include_user_info_headers
from open_webui.utils.provider_models import (
    connection_model_source,
    resolve_connection_model,
)
from open_webui.utils.model_reasoning import REASONING_LEVELS, model_reasoning_efforts
from open_webui.utils.image_generation import (
    IMAGE_GENERATION_TIMEOUT_SECONDS,
    image_api_base, image_api_url, image_prompt_and_references,
    normalize_image_options, resolve_image_aspect_ratio,
)

log = logging.getLogger(__name__)

DATA_URL_RE = re.compile(r"^data:(?P<mime>[^;]+);base64,(?P<data>.+)$", re.DOTALL)

def _normalize_effort(value: Optional[str]) -> str:
    effort = str(value or "").strip().lower()
    if not effort or effort in ("off", "none", "instant", "chat", "flash"):
        return "instant"
    if effort in ("minimal", "low", "medium", "high"):
        return effort
    raise HTTPException(status_code=400, detail=f"Unsupported Gemini reasoning effort: {effort}")


def _resolve_gemini_target_model(
    api_config: Optional[dict], requested_model: str, effort: str
) -> tuple[str, str]:
    mapping = resolve_connection_model(
        "gemini", connection_model_source(api_config), requested_model
    )
    if not mapping:
        return requested_model, effort

    if mapping.get("model"):
        return str(mapping["model"]), effort

    return requested_model, effort


def _resolve_gemini_bases(url: str) -> tuple[str, str, str]:
    base = (url or "").strip().rstrip("/")
    if not base:
        return "", "", ""
    native = image_api_base(base, "v1beta")
    return image_api_base(base), native, image_api_base(base, "upload/v1beta")


def _gemini_model_name(value: Any) -> str:
    return str(value or "").strip().lower()


def _uses_thinking_level(model: Any) -> bool:
    name = _gemini_model_name(model)
    return bool(
        re.search(r"gemini-3(?:\.\d+)?-", name)
        or re.search(r"gemini-(?:[4-9]|[1-9]\d)", name)
        or re.search(r"gemma-?4", name)
    ) or name in {
        "gemini-flash-latest", "gemini-flash-lite-latest",
    }


def _is_gemini_3_7_flash(model: Any) -> bool:
    return "gemini-3.7-flash" in _gemini_model_name(model)


def _supports_minimal_thinking_level(model: Any) -> bool:
    name = _gemini_model_name(model)
    return _uses_thinking_level(model) and not re.search(r"gemini-3(?:\.\d+)?-pro", name)


def _gemini_thinking_level(model: Any, effort: str) -> Optional[str]:
    configured = model_reasoning_efforts("google", str(model))
    if configured is False:
        return None
    if isinstance(configured, dict):
        selected = next((level for level in REASONING_LEVELS if level != "off" and level in configured), None) if effort == "instant" else effort
        if selected not in configured:
            raise HTTPException(status_code=400, detail=f"Model {model} does not support reasoning effort {effort}")
        return configured[selected].upper() if configured[selected] is not None else None
    name = _gemini_model_name(model)
    selected = "minimal" if effort == "instant" else effort
    # Match pi-ai's Google model families after resolving the native model id.
    if re.search(r"gemini-3(?:\.\d+)?-pro", name):
        return "LOW" if selected in {"minimal", "low"} else "HIGH"
    if re.search(r"gemma-?4", name):
        return "MINIMAL" if selected in {"minimal", "low"} else "HIGH"
    return selected.upper()


def _gemini_thinking_config(model: str, effort: str) -> dict:
    if _uses_thinking_level(model):
        level = _gemini_thinking_level(model, effort)
        return {"thinkingLevel": level, **({"includeThoughts": True} if effort != "instant" else {})} if level else {}
    if "gemini-2.5-" not in _gemini_model_name(model):
        return {}
    if effort == "instant":
        return {"thinkingBudget": 0}
    low_budget = 512 if "flash-lite" in model else 128
    high_budget = 32768 if "2.5-pro" in model else 24576
    budget = {"minimal": low_budget, "low": 2048, "medium": 8192, "high": high_budget}[effort]
    return {"includeThoughts": True, "thinkingBudget": budget}


def _omits_sampling_params(model: Any) -> bool:
    name = _gemini_model_name(model)
    return _is_gemini_3_7_flash(model) or any(
        marker in name
        for marker in (
            "gemini-3.6",
            "gemini-3.5-flash-lite",
        )
    )


def _normalize_cached_content_name(value: Any) -> str:
    name = str(value or "").strip()
    if not name:
        return ""
    if name.startswith(("cachedContents/", "projects/")):
        return name
    return f"cachedContents/{name}"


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


def _native_web_search_enabled(metadata: Optional[dict]) -> bool:
    features = (metadata or {}).get("features") or {}
    return bool(features.get("web_search"))


def _parse_tool_arguments(arguments: Any) -> dict:
    if isinstance(arguments, dict):
        return arguments
    if isinstance(arguments, str) and arguments.strip():
        try:
            parsed = json.loads(arguments)
            return parsed if isinstance(parsed, dict) else {"value": parsed}
        except Exception:
            return {"_raw": arguments}
    return {}


def _tool_response_payload(content: Any) -> dict:
    if isinstance(content, dict):
        return {"result": content}
    if isinstance(content, list):
        return {"result": content}
    if isinstance(content, str) and content.strip():
        try:
            parsed = json.loads(content)
            return {"result": parsed}
        except Exception:
            return {"result": content}
    return {"result": ""}


def _openai_messages_to_gemini(
    messages: list[dict], model: Any = None
) -> tuple[dict, list[dict]]:
    system_instruction = {"parts": []}
    contents: list[dict] = []
    tool_call_names: dict[str, str] = {}
    needs_dummy_signature = _uses_thinking_level(model)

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

        if role in ("tool", "function"):
            tool_call_id = str(message.get("tool_call_id") or message.get("id") or "")
            name = str(
                message.get("name")
                or tool_call_names.get(tool_call_id)
                or tool_call_id
                or "tool_result"
            )
            function_response: dict[str, Any] = {
                "name": name,
                "response": _tool_response_payload(content),
            }
            if tool_call_id:
                function_response["id"] = tool_call_id
            contents.append(
                {
                    "role": "user",
                    "parts": [{"functionResponse": function_response}],
                }
            )
            continue

        gemini_role = "model" if role == "assistant" else "user"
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
                    url = (
                        image_url.get("url")
                        if isinstance(image_url, dict)
                        else str(image_url or "")
                    )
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

        if role == "assistant":
            for tool_call in message.get("tool_calls") or []:
                if not isinstance(tool_call, dict):
                    continue
                function = tool_call.get("function") or {}
                if not isinstance(function, dict):
                    continue
                name = str(function.get("name") or "")
                if not name:
                    continue
                call_id = str(tool_call.get("id") or tool_call.get("call_id") or "")
                if call_id:
                    tool_call_names[call_id] = name
                function_call: dict[str, Any] = {
                    "name": name,
                    "args": _parse_tool_arguments(function.get("arguments")),
                }
                if call_id:
                    function_call["id"] = call_id
                parts.append({"functionCall": function_call})
                if needs_dummy_signature:
                    parts.append(
                        {
                            "thought": True,
                            "thoughtSignature": "context_engineering_is_the_way_to_go",
                        }
                    )

        if parts:
            contents.append({"role": gemini_role, "parts": parts})

    return system_instruction, contents


def _openai_tools_to_gemini(tools: list[dict]) -> list[dict]:
    function_declarations: list[dict] = []
    native_tools: list[dict] = []
    for tool in tools or []:
        if not isinstance(tool, dict):
            continue
        tool_type = str(tool.get("type") or "")
        if tool_type.startswith("web_search"):
            if not any("google_search" in native_tool for native_tool in native_tools):
                native_tools.append({"google_search": {}})
            continue
        if tool_type.startswith("web_fetch"):
            if not any("url_context" in native_tool for native_tool in native_tools):
                native_tools.append({"url_context": {}})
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

    if function_declarations:
        native_tools.append({"function_declarations": function_declarations})
    return native_tools


def _append_gemini_native_tools(
    tools: list[dict], *, web_search_enabled: bool
) -> list[dict]:
    out = list(tools or [])
    if web_search_enabled:
        if not any(isinstance(tool, dict) and "google_search" in tool for tool in out):
            out.append({"google_search": {}})
        if not any(isinstance(tool, dict) and "url_context" in tool for tool in out):
            out.append({"url_context": {}})
    return out


def _apply_response_format_to_generation_config(
    generation_config: dict[str, Any], response_format: Any
) -> None:
    if not isinstance(response_format, dict):
        return

    format_type = str(response_format.get("type") or "").strip()
    text_format: dict[str, Any] = {}

    if format_type == "json_object":
        text_format["mimeType"] = "application/json"
    elif format_type == "json_schema":
        json_schema = response_format.get("json_schema")
        schema = json_schema.get("schema") if isinstance(json_schema, dict) else None
        if not isinstance(schema, dict):
            schema = response_format.get("schema")
        if not isinstance(schema, dict):
            return
        text_format["mimeType"] = "application/json"
        text_format["schema"] = schema
    else:
        return

    generation_config["responseFormat"] = {"text": text_format}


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


def _openai_error_chunk(stream_id: str, model: str, error: Any) -> str:
    if isinstance(error, dict):
        message = (
            error.get("message")
            or error.get("code")
            or error.get("status")
            or json.dumps(error, ensure_ascii=False)
        )
        error_type = error.get("status") or error.get("type") or "api_error"
    else:
        message = str(error or "Provider stream failed")
        error_type = "api_error"

    payload = {
        "id": stream_id,
        "object": "chat.completion.chunk",
        "created": int(time.time()),
        "model": model,
        "choices": [],
        "error": {"message": str(message), "type": str(error_type)},
    }
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _gemini_tool_call_id(index: int, function_call: dict) -> str:
    canonical = json.dumps(
        {
            "index": index,
            "name": str(function_call.get("name") or ""),
            "arguments": function_call.get("args") or {},
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return f"call_{hashlib.sha256(canonical).hexdigest()[:24]}"


def _gemini_finish_reason_to_openai(finish_reason: str, *, has_tool_calls: bool) -> str:
    normalized = finish_reason.strip().upper()
    if normalized == "MAX_TOKENS":
        return "length"
    if normalized in {
        "SAFETY",
        "RECITATION",
        "BLOCKLIST",
        "PROHIBITED_CONTENT",
        "SPII",
        "IMAGE_SAFETY",
    }:
        return "content_filter"
    if normalized == "STOP" and has_tool_calls:
        return "tool_calls"
    return "stop"


def _is_explicit_gemini_finish_reason(finish_reason: Optional[str]) -> bool:
    return str(finish_reason or "").strip().upper() not in {
        "",
        "UNSPECIFIED",
        "FINISH_REASON_UNSPECIFIED",
    }


async def _gemini_stream_to_openai(
    response: aiohttp.ClientResponse,
    model: str,
) -> AsyncIterator[bytes]:
    stream_id = f"chatcmpl-{uuid.uuid4().hex[:12]}"
    decoder = codecs.getincrementaldecoder("utf-8")()
    buffer = ""
    tool_call_index = -1
    image_count = 0
    upstream_finish_reason: Optional[str] = None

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

            stream_id = event.get("responseId") or stream_id
            model = event.get("modelVersion") or model
            if event.get("error"):
                yield _openai_error_chunk(stream_id, model, event.get("error")).encode()
                return

            for candidate in event.get("candidates", []) or []:
                candidate_finish_reason = candidate.get(
                    "finishReason", candidate.get("finish_reason")
                )
                if candidate_finish_reason:
                    upstream_finish_reason = str(candidate_finish_reason)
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
                    image_markdown = _gemini_image_markdown(part)
                    if image_markdown:
                        image_count += 1
                        yield _openai_chunk(stream_id, model, content=image_markdown).encode()

                    if "functionCall" in part:
                        function_call = part["functionCall"]
                        tool_call_index += 1
                        yield _openai_chunk(
                            stream_id,
                            model,
                            tool_calls=[
                                {
                                    "index": tool_call_index,
                                    "id": _gemini_tool_call_id(
                                        tool_call_index, function_call
                                    ),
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

            usage_metadata = event.get("usageMetadata")
            if isinstance(usage_metadata, dict):
                prompt_tokens = int(usage_metadata.get("promptTokenCount") or 0)
                completion_tokens = int(usage_metadata.get("candidatesTokenCount") or 0)
                thoughts_tokens = int(usage_metadata.get("thoughtsTokenCount") or 0)
                usage = {
                    "image_count": image_count,
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "prompt_tokens_details": {
                        "cached_tokens": int(
                            usage_metadata.get("cachedContentTokenCount") or 0
                        )
                    },
                    "completion_tokens_details": {
                        "reasoning_tokens": thoughts_tokens
                    },
                    "provider_usage": usage_metadata,
                }
                if "totalTokenCount" in usage_metadata:
                    usage["total_tokens"] = int(
                        usage_metadata.get("totalTokenCount") or 0
                    )
                yield _openai_chunk(stream_id, model, usage=usage).encode()

    if not _is_explicit_gemini_finish_reason(upstream_finish_reason):
        yield _openai_error_chunk(
            stream_id,
            model,
            {
                "type": "upstream_stream_incomplete",
                "message": "Gemini stream ended before an explicit finish reason",
            },
        ).encode()
        return

    finish_reason = _gemini_finish_reason_to_openai(
        upstream_finish_reason, has_tool_calls=tool_call_index >= 0
    )
    yield _openai_chunk(stream_id, model, finish_reason=finish_reason).encode()
    yield b"data: [DONE]\n\n"


def _gemini_image_markdown(part: dict) -> str:
    image = part.get("inlineData") or part.get("inline_data") or {}
    mime = image.get("mimeType") or image.get("mime_type") or ""
    if mime.startswith("image/") and image.get("data"):
        return f"\n\n![Generated Image](data:{mime};base64,{image['data']})\n\n"
    return ""


def _gemini_response_to_openai(response_data: dict, model: str) -> dict:
    if response_data.get("error"):
        return {"error": response_data["error"]}
    content_text = ""
    image_count = 0
    reasoning_text = ""
    tool_calls: list[dict] = []
    tool_call_index = 0
    finish_reason = "STOP"

    for candidate in response_data.get("candidates", []) or []:
        finish_reason = candidate.get("finishReason") or finish_reason
        content = candidate.get("content") or {}
        for part in content.get("parts", []) or []:
            if not isinstance(part, dict):
                continue
            if part.get("thought"):
                if part.get("text"):
                    reasoning_text += str(part["text"])
                continue
            if part.get("text"):
                content_text += str(part["text"])
            image_markdown = _gemini_image_markdown(part)
            content_text += image_markdown
            image_count += bool(image_markdown)
            if "functionCall" in part:
                function_call = part["functionCall"]
                tool_calls.append(
                    {
                        "id": _gemini_tool_call_id(tool_call_index, function_call),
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

    message: dict[str, Any] = {"role": "assistant", "content": content_text}
    if reasoning_text:
        message["reasoning_content"] = reasoning_text
    if tool_calls:
        message["tool_calls"] = tool_calls

    return {
        "id": response_data.get("responseId") or f"chatcmpl-{uuid.uuid4().hex[:12]}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": response_data.get("modelVersion") or model,
        "choices": [
            {
                "index": 0,
                "message": message,
                "finish_reason": _gemini_finish_reason_to_openai(
                    finish_reason, has_tool_calls=bool(tool_calls)
                ),
            }
        ],
        "usage": {
            "image_count": image_count,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "prompt_tokens_details": {
                "cached_tokens": int(usage_metadata.get("cachedContentTokenCount") or 0)
            },
            "completion_tokens_details": {"reasoning_tokens": thoughts_tokens},
            "provider_usage": usage_metadata,
            **(
                {
                    "total_tokens": int(
                        usage_metadata.get("totalTokenCount") or 0
                    )
                }
                if "totalTokenCount" in usage_metadata
                else {}
            ),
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
    metadata = payload.pop("metadata", None)

    frontend_model = model_id or payload.get("model", "")
    requested_model = payload.get("model") or frontend_model
    stream = bool(payload.get("stream", True))

    cfg = api_config or {}
    strip_anthropic_private_fields(payload.get("messages"))
    requested_effort = payload.pop("reasoning_effort", None)
    image_output = "image" in (payload.get("modalities") or [])
    effort = "instant" if image_output else _normalize_effort(requested_effort)
    tools = [] if image_output else (payload.get("tools") or [])

    upstream_model, resolved_effort = _resolve_gemini_target_model(
        cfg, requested_model, effort
    )
    generation_config: dict[str, Any] = {}
    if image_output:
        from open_webui.utils.middleware import trim_image_model_messages

        try:
            options = normalize_image_options(payload.get("image_generation"))
            prompt, references = image_prompt_and_references(
                trim_image_model_messages(payload.get("messages") or [])
            )
            ratio = resolve_image_aspect_ratio(options, references)
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        payload["messages"] = [{"role": "user", "content": [
            {"type": "text", "text": prompt},
            *[{"type": "image_url", "image_url": {"url": reference}} for reference in references],
        ]}]
        generation_config.update({
            "responseModalities": [value.upper() for value in payload["modalities"] if value in {"text", "image"}],
            "candidateCount": 1,
            "imageConfig": {"imageSize": options["resolution"], "aspectRatio": ratio},
        })
    if not image_output:
        thinking_config = _gemini_thinking_config(upstream_model, resolved_effort)
        if thinking_config:
            generation_config["thinkingConfig"] = thinking_config

    system_instruction, contents = _openai_messages_to_gemini(
        payload.get("messages", []), upstream_model
    )

    if payload.get("max_tokens") is not None:
        generation_config["maxOutputTokens"] = payload["max_tokens"]
    if not _omits_sampling_params(upstream_model):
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

    _apply_response_format_to_generation_config(
        generation_config, payload.get("response_format")
    )

    gemini_payload: dict[str, Any] = {
        "contents": contents,
        "generationConfig": generation_config,
    }
    if system_instruction["parts"]:
        gemini_payload["systemInstruction"] = system_instruction

    gemini_tools = _openai_tools_to_gemini(tools)
    gemini_tools = _append_gemini_native_tools(
        gemini_tools,
        web_search_enabled=not image_output and _native_web_search_enabled(metadata),
    )
    if gemini_tools:
        gemini_payload["tools"] = gemini_tools

    cached_content = cfg.get("cached_content") or cfg.get("google_cached_content")
    if cached_content and not image_output:
        gemini_payload["cachedContent"] = _normalize_cached_content_name(cached_content)

    request_url = image_api_url(url, f"models/{upstream_model}:generateContent", "v1beta")
    if stream:
        request_url = image_api_url(url, f"models/{upstream_model}:streamGenerateContent", "v1beta")
        request_url += "&alt=sse" if "?" in request_url else "?alt=sse"
    headers = _build_gemini_headers(key, cfg, user=user)

    session = None
    response = None
    streaming = False

    try:
        session = aiohttp.ClientSession(
            trust_env=True,
            timeout=aiohttp.ClientTimeout(
                total=IMAGE_GENERATION_TIMEOUT_SECONDS if image_output else AIOHTTP_CLIENT_TIMEOUT,
                connect=15 if image_output else None,
            ),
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
            return PlainTextResponse(
                status_code=response.status, content=str(error_body)
            )

        request.state.new_api_request_id = extract_new_api_request_id(response.headers)

        if stream and "text/event-stream" in response.headers.get("Content-Type", ""):
            streaming = True
            request_id = extract_new_api_request_id(response.headers)

            async def _stream_generator():
                try:
                    with CreditDeduct(
                        user=user,
                        model_id=frontend_model,
                        body=form_data,
                        is_stream=True,
                        idempotency_key=(
                            f"provider:{request_id}" if request_id else None
                        ),
                    ) as credit_deduct:
                        async for chunk in _gemini_stream_to_openai(
                            response, frontend_model
                        ):
                            credit_deduct.run(response=chunk)
                            yield chunk
                        await settle_credit_deduct_from_new_api(
                            credit_deduct,
                            base_url=url,
                            api_key=key,
                            headers=response.headers,
                            session=session,
                        )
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

        request_id = extract_new_api_request_id(response.headers)
        if request_id:
            enriched, _record = await resolve_new_api_usage(
                openai_response.get("usage"),
                base_url=url,
                api_key=key,
                headers=response.headers,
                request_id=request_id,
                session=session,
            )
            openai_response["usage"] = enriched

        with CreditDeduct(
            user=user,
            model_id=frontend_model,
            body=form_data,
            is_stream=False,
            idempotency_key=(f"provider:{request_id}" if request_id else None),
        ) as credit_deduct:
            credit_deduct.run(response=openai_response)
            return credit_deduct.add_usage_to_resp(openai_response)
    finally:
        if not streaming:
            if response:
                response.close()
            if session:
                await session.close()
