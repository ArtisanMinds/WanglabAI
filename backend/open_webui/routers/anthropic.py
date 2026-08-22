from __future__ import annotations

import codecs
import json
import logging
import re
import time
import uuid
from datetime import datetime
from typing import Any, AsyncIterator, Optional
from urllib.parse import urljoin, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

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
from open_webui.utils.anthropic_replay import (
    ANTHROPIC_REPLAY_FIELD,
    ANTHROPIC_STREAM_EVENT_FIELD,
    make_anthropic_replay,
    normalize_anthropic_replay,
)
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

log = logging.getLogger(__name__)

DEFAULT_ANTHROPIC_VERSION = "2023-06-01"
ALL_EFFORT_LEVELS = ["low", "medium", "high", "max"]
MANUAL_THINKING_BUDGETS = {
    "low": 1024,
    "medium": 4096,
    "high": 8192,
    "max": 16384,
}
MIN_THINKING_BUDGET = 1024
ANTHROPIC_WEB_SEARCH_TOOL_TYPE = "web_search_20260318"
ANTHROPIC_WEB_FETCH_TOOL_TYPE = "web_fetch_20260318"
DEEPSEEK_WEB_SEARCH_TOOL_TYPE = "web_search_20260209"

DATA_URL_RE = re.compile(r"^data:(?P<mime>[^;]+);base64,(?P<data>.+)$", re.DOTALL)


def _normalize_anthropic_api_base(url: str) -> str:
    base = (url or "").strip().rstrip("/")
    if not base:
        return base

    parts = urlsplit(base)
    path = parts.path.rstrip("/")
    if not path.endswith("/v1"):
        path = f"{path}/v1" if path else "/v1"

    return urlunsplit(
        (parts.scheme, parts.netloc, path, parts.query, parts.fragment)
    ).rstrip("/")


def _normalize_effort(value: Optional[str]) -> str:
    effort = str(value or "").strip().lower()
    if not effort or effort in ("none", "instant", "chat"):
        return "instant"
    if effort == "xhigh":
        return "max"
    if effort in ALL_EFFORT_LEVELS:
        return effort
    return "instant"


def _model_name(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").strip().lower()).strip("-")


def _is_claude_opus_4_8(model: Any) -> bool:
    return "claude-opus-4-8" in _model_name(model)


def _is_claude_opus_4_7(model: Any) -> bool:
    return "claude-opus-4-7" in _model_name(model)


def _is_claude_sonnet_5(model: Any) -> bool:
    return "claude-sonnet-5" in _model_name(model)


def _is_deepseek_v4(model: Any) -> bool:
    return "deepseek-v4" in _model_name(model)


def _is_claude_adaptive_model(model: Any) -> bool:
    name = _model_name(model)
    return any(
        marker in name
        for marker in (
            "claude-fable-5",
            "claude-opus-4-8",
            "claude-opus-4-7",
            "claude-opus-4-6",
            "claude-sonnet-4-6",
        )
    )


def _claude_effort_for_api(model: Any, effort: str) -> str:
    if (_is_claude_opus_4_8(model) or _is_claude_opus_4_7(model)) and effort == "max":
        return "xhigh"
    return effort


def _claude_stop_reason_to_openai(stop_reason: Any) -> str:
    return {
        "end_turn": "stop",
        "stop_sequence": "stop",
        "max_tokens": "length",
        "model_context_window_exceeded": "length",
        "tool_use": "tool_calls",
        "pause_turn": "stop",
        "refusal": "content_filter",
    }.get(str(stop_reason or ""), "stop")


def _limited_high_max_effort_for_api(effort: str) -> str:
    return "max" if effort == "max" else "high"


def _deepseek_effort_for_api(model: Any, effort: str) -> str:
    if _is_deepseek_v4(model):
        return _limited_high_max_effort_for_api(effort)
    return effort


def _is_claude_haiku_4_5(model: Any) -> bool:
    return "claude-haiku-4-5" in _model_name(model)


def _coerce_max_tokens(value: Any, default: int = 64000) -> int:
    try:
        tokens = int(value)
    except (TypeError, ValueError):
        return default
    return tokens if tokens > 0 else default


def _manual_thinking_budget(effort: str, max_tokens: int) -> tuple[int, int]:
    max_tokens = max(max_tokens, MIN_THINKING_BUDGET * 2)
    desired = MANUAL_THINKING_BUDGETS.get(effort, MANUAL_THINKING_BUDGETS["low"])
    budget = min(desired, max_tokens - MIN_THINKING_BUDGET)
    budget = max(MIN_THINKING_BUDGET, budget)
    if budget >= max_tokens:
        max_tokens = budget + 1
    return budget, max_tokens


def _provider_family(value: Optional[str]) -> str:
    text = str(value or "").strip()
    return text.split()[0].lower() if text else ""


def _resolve_anthropic_target_model(
    api_config: Optional[dict], requested_model: str, effort: str
) -> tuple[str, str, str]:
    mapping = resolve_connection_model(
        "anthropic", connection_model_source(api_config), requested_model
    )
    if not mapping:
        return requested_model, effort, _provider_family(requested_model)

    if mapping.get("model"):
        family = mapping.get("provider_family") or _provider_family(
            mapping.get("display_name")
        )
        return str(mapping["model"]), effort, str(family)

    return requested_model, effort, _provider_family(requested_model)


def _native_web_search_enabled(metadata: Optional[dict]) -> bool:
    features = (metadata or {}).get("features") or {}
    return bool(features.get("web_search"))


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
    headers: dict[str, str] = {
        "Content-Type": "application/json",
        "Accept": "application/json",
    }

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
                block = {"type": "text", "text": text}
                if part.get("cache_control") is not None:
                    block["cache_control"] = part.get("cache_control")
                blocks.append(block)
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
    pending_tool_results: list[dict] = []

    def flush_tool_results() -> None:
        nonlocal pending_tool_results
        if pending_tool_results:
            anthropic_messages.append(
                {
                    "role": "user",
                    "content": pending_tool_results,
                }
            )
            pending_tool_results = []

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
            pending_tool_results.append(
                {
                    "type": "tool_result",
                    "tool_use_id": str(tool_call_id),
                    "content": str(tool_output or ""),
                }
            )
            continue

        flush_tool_results()

        replay = (
            normalize_anthropic_replay(message.get(ANTHROPIC_REPLAY_FIELD))
            if role == "assistant"
            else None
        )
        replay_content = (
            replay.get("visible_content", content) if replay is not None else content
        )
        blocks = await _content_to_anthropic_blocks(replay_content)
        if role == "assistant":
            if replay is not None:
                blocks = [*replay["thinking_blocks"], *blocks]
            tool_calls = message.get("tool_calls") or []
            for tool_call in tool_calls:
                if not isinstance(tool_call, dict):
                    continue
                function = tool_call.get("function") or {}
                arguments = (
                    function.get("arguments", "{}")
                    if isinstance(function, dict)
                    else "{}"
                )
                try:
                    parsed_arguments = (
                        json.loads(arguments)
                        if isinstance(arguments, str)
                        else arguments
                    )
                except Exception:
                    parsed_arguments = {"_raw": str(arguments)}
                blocks.append(
                    {
                        "type": "tool_use",
                        "id": str(
                            tool_call.get("id") or f"toolu_{uuid.uuid4().hex[:24]}"
                        ),
                        "name": str(
                            function.get("name") if isinstance(function, dict) else ""
                        ),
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

    flush_tool_results()
    anthropic_messages = _repair_anthropic_tool_results(anthropic_messages)
    return system_blocks, anthropic_messages


def _apply_claude_cache_breakpoints(
    system_blocks: list[dict], messages: list[dict]
) -> None:
    if system_blocks:
        system_blocks[-1]["cache_control"] = {"type": "ephemeral"}

    user_breakpoints: list[dict] = []
    for message in messages:
        if message.get("role") != "user":
            continue
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for block in reversed(content):
            if isinstance(block, dict) and block.get("type") in {
                "text",
                "image",
                "document",
                "tool_result",
            }:
                user_breakpoints.append(block)
                break

    for block in user_breakpoints[-3:]:
        block["cache_control"] = {"type": "ephemeral"}


def _block_text(block: Any) -> str:
    if not isinstance(block, dict):
        return str(block)
    block_type = block.get("type")
    if block_type == "text":
        return str(block.get("text") or "")
    if block_type == "tool_result":
        return str(block.get("content") or "")
    return ""


def _fallback_text_from_blocks(blocks: list[dict]) -> str:
    text = "\n".join(filter(None, (_block_text(block).strip() for block in blocks)))
    return text or "Tool call did not complete."


def _strip_orphan_tool_results(blocks: list[dict]) -> list[dict]:
    tool_results = [
        block
        for block in blocks
        if isinstance(block, dict) and block.get("type") == "tool_result"
    ]
    other_blocks = [
        block
        for block in blocks
        if not (isinstance(block, dict) and block.get("type") == "tool_result")
    ]
    if not tool_results:
        return blocks
    fallback_text = _fallback_text_from_blocks(tool_results).strip()
    return [
        *other_blocks,
        *([{"type": "text", "text": fallback_text}] if fallback_text else []),
    ]


def _repair_anthropic_tool_results(messages: list[dict]) -> list[dict]:
    """Keep Anthropic tool_use/tool_result adjacency valid before dispatch.

    OpenAI chat history may contain several consecutive `tool` messages, while
    Anthropic requires all results for an assistant turn to be in the very next
    user message. It also rejects dangling tool_use blocks from interrupted
    generations, so incomplete turns are downgraded to text instead of being sent
    upstream as invalid tool calls.
    """
    repaired: list[dict] = []
    index = 0

    while index < len(messages):
        message = messages[index]
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, list):
            repaired.append(message)
            index += 1
            continue

        if message.get("role") != "assistant":
            repaired.append({**message, "content": _strip_orphan_tool_results(content)})
            index += 1
            continue

        tool_uses = [
            block
            for block in content
            if isinstance(block, dict)
            and block.get("type") == "tool_use"
            and block.get("id")
        ]
        if not tool_uses:
            repaired.append(message)
            index += 1
            continue

        next_message = messages[index + 1] if index + 1 < len(messages) else None
        next_content = (
            next_message.get("content")
            if isinstance(next_message, dict) and next_message.get("role") == "user"
            else None
        )
        tool_results = [
            block
            for block in (next_content or [])
            if isinstance(block, dict) and block.get("type") == "tool_result"
        ]
        result_ids = {str(block.get("tool_use_id") or "") for block in tool_results}
        required_ids = {str(block["id"]) for block in tool_uses}

        if required_ids and required_ids.issubset(result_ids):
            repaired.append(message)
            if isinstance(next_content, list):
                ordered_results = [
                    block
                    for block in tool_results
                    if str(block.get("tool_use_id") or "") in required_ids
                ]
                other_blocks = [
                    block
                    for block in next_content
                    if not (
                        isinstance(block, dict) and block.get("type") == "tool_result"
                    )
                ]
                extra_results = [
                    block
                    for block in tool_results
                    if str(block.get("tool_use_id") or "") not in required_ids
                ]
                extra_text = (
                    _fallback_text_from_blocks(extra_results).strip()
                    if extra_results
                    else ""
                )
                repaired.append(
                    {
                        **next_message,
                        "content": [
                            *ordered_results,
                            *other_blocks,
                            *(
                                [{"type": "text", "text": extra_text}]
                                if extra_text
                                else []
                            ),
                        ],
                    }
                )
                index += 2
                continue

        text_blocks = [
            block
            for block in content
            if block not in tool_uses
            and not (
                isinstance(block, dict)
                and block.get("type") in {"thinking", "redacted_thinking"}
            )
        ]
        if not text_blocks:
            names = ", ".join(
                str(block.get("name") or block.get("id") or "tool")
                for block in tool_uses
            )
            text_blocks = [
                {
                    "type": "text",
                    "text": f"Previous tool call did not complete: {names}.",
                }
            ]
        repaired.append({**message, "content": text_blocks})

        if isinstance(next_content, list):
            fallback_text = _fallback_text_from_blocks(next_content).strip()
            if fallback_text:
                repaired.append(
                    {
                        **next_message,
                        "content": [
                            {
                                "type": "text",
                                "text": fallback_text,
                            }
                        ],
                    }
                )
            index += 2
            continue

        index += 1

    return repaired


def _openai_tools_to_anthropic(tools: list[dict]) -> list[dict]:
    anthropic_tools: list[dict] = []
    for tool in tools or []:
        if not isinstance(tool, dict):
            continue
        tool_type = str(tool.get("type") or "")
        if tool_type.startswith("web_search") or tool_type.startswith("web_fetch"):
            anthropic_tools.append(tool)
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


def _append_anthropic_native_tools(
    tools: list[dict], *, provider_family: str, web_search_enabled: bool
) -> list[dict]:
    out: list[dict] = []
    web_search_type = (
        DEEPSEEK_WEB_SEARCH_TOOL_TYPE
        if provider_family == "deepseek"
        else ANTHROPIC_WEB_SEARCH_TOOL_TYPE
    )
    for tool in tools or []:
        if isinstance(tool, dict) and tool.get("type") == "web_search":
            out.append({**tool, "type": web_search_type, "name": "web_search"})
            continue
        if isinstance(tool, dict) and tool.get("type") == "web_fetch":
            if provider_family != "deepseek":
                out.append(
                    {
                        **tool,
                        "type": ANTHROPIC_WEB_FETCH_TOOL_TYPE,
                        "name": "web_fetch",
                    }
                )
            continue
        out.append(tool)

    if web_search_enabled:
        if not any(
            isinstance(tool, dict)
            and str(tool.get("type", "")).startswith("web_search")
            for tool in out
        ):
            out.append({"type": web_search_type, "name": "web_search"})
        if provider_family != "deepseek" and not any(
            isinstance(tool, dict) and str(tool.get("type", "")).startswith("web_fetch")
            for tool in out
        ):
            out.append({"type": ANTHROPIC_WEB_FETCH_TOOL_TYPE, "name": "web_fetch"})
    return out


def _has_deepseek_web_search_tool(tools: list[dict]) -> bool:
    return any(
        isinstance(tool, dict) and tool.get("type") == DEEPSEEK_WEB_SEARCH_TOOL_TYPE
        for tool in tools
    )


def _deepseek_time_context() -> str:
    timezone = "Asia/Shanghai"
    now = datetime.now(ZoneInfo(timezone))
    return (
        "当前日期是 "
        f"{now.strftime('%Y-%m-%d')}，当前时间是 "
        f"{now.strftime('%Y-%m-%d %H:%M:%S')} {timezone}. "
        f"Weekday: {now.strftime('%A')}. "
        "When the user says 今天 or today, use this date. "
        "Do not infer the current date from web search result snippets."
    )


def _prepend_deepseek_time_context(messages: list[dict]) -> None:
    block = {"type": "text", "text": _deepseek_time_context()}
    for message in reversed(messages):
        if message.get("role") != "user":
            continue
        message["content"] = [block, *message["content"]]
        return


def _openai_tool_choice_to_anthropic(tool_choice: Any) -> Optional[dict]:
    if tool_choice is None:
        return None
    if isinstance(tool_choice, str):
        value = tool_choice.strip().lower()
        if value == "auto":
            return {"type": "auto"}
        if value == "none":
            return {"type": "none"}
        if value in ("any", "required"):
            return {"type": "any"}
        return None
    if isinstance(tool_choice, dict) and tool_choice.get("type") == "function":
        function = tool_choice.get("function") or {}
        if isinstance(function, dict) and function.get("name"):
            return {"type": "tool", "name": str(function["name"])}
    return None


def _compatible_tool_choice_for_claude_thinking(
    tool_choice: Optional[dict], effort: str, provider_family: str
) -> Optional[dict]:
    if not tool_choice or effort == "instant" or provider_family == "deepseek":
        return tool_choice
    if tool_choice.get("type") in {"any", "tool"}:
        return {"type": "auto"}
    return tool_choice


def _search_query_from_input(input_data: Any) -> str:
    if isinstance(input_data, dict):
        for key in ("query", "queries", "url"):
            value = input_data.get(key)
            if isinstance(value, list):
                value = ", ".join(str(item) for item in value if item)
            if value:
                return str(value)
    return ""


def _web_search_results(block: dict) -> list[dict]:
    results: list[dict] = []
    content = block.get("content")
    if not isinstance(content, list):
        return results
    for item in content:
        if not isinstance(item, dict) or item.get("type") != "web_search_result":
            continue
        url = str(item.get("url") or "")
        title = str(item.get("title") or url)
        if url or title:
            results.append({"title": title, "url": url})
    return results


def _source_event_from_search_result(result: dict) -> dict:
    title = result.get("title") or result.get("url") or "Web search result"
    url = result.get("url") or ""
    return {
        "type": "source",
        "data": {
            "source": {"name": title, "url": url},
            "document": [title],
            "metadata": [{"source": url, "name": title}],
        },
    }


def _openai_chunk(
    stream_id: str,
    model: str,
    *,
    content: str = "",
    reasoning_content: str = "",
    tool_calls: Optional[list] = None,
    finish_reason: Optional[str] = None,
    usage: Optional[dict] = None,
    event: Optional[dict] = None,
    anthropic_replay: Optional[dict] = None,
    anthropic_stream_event: Optional[dict] = None,
) -> str:
    if event:
        payload = {
            "id": stream_id,
            "object": "chat.completion.chunk",
            "created": int(time.time()),
            "model": model,
            "choices": [],
            "event": event,
        }
        return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"

    delta: dict[str, Any] = {}
    if content:
        delta["content"] = content
    if reasoning_content:
        delta["reasoning_content"] = reasoning_content
    if tool_calls:
        delta["tool_calls"] = tool_calls
    if anthropic_replay:
        delta[ANTHROPIC_REPLAY_FIELD] = anthropic_replay
    if anthropic_stream_event:
        delta[ANTHROPIC_STREAM_EVENT_FIELD] = anthropic_stream_event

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
            or error.get("type")
            or json.dumps(error, ensure_ascii=False)
        )
        error_type = error.get("type") or "api_error"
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
    thinking_blocks_by_block_index: dict[int, dict[str, str]] = {}
    server_search_started = False
    server_search_completed = False

    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    cache_read_tokens = 0
    cache_write_tokens = 0
    provider_usage: dict[str, Any] = {}
    done_sent = False
    replay_sent = False

    def build_replay() -> Optional[dict]:
        return make_anthropic_replay(
            [
                thinking_blocks_by_block_index[index]
                for index in sorted(thinking_blocks_by_block_index)
            ],
            tool_call_ids=[
                tool_calls_by_block_index[index]["id"]
                for index in sorted(tool_calls_by_block_index)
            ],
        )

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

            if event_type == "error" or event.get("error"):
                if not done_sent:
                    yield _openai_error_chunk(
                        stream_id, model, event.get("error") or event
                    ).encode()
                return

            if done_sent:
                continue

            if event_type == "message_start":
                usage = event.get("message", {}).get("usage") or {}
                if isinstance(usage, dict) and usage.get("input_tokens") is not None:
                    provider_usage.update(usage)
                    prompt_tokens = int(usage.get("input_tokens") or 0)
                    cache_read_tokens = int(usage.get("cache_read_input_tokens") or 0)
                    cache_write_tokens = int(
                        usage.get("cache_creation_input_tokens") or 0
                    )
                continue

            if event_type == "content_block_start":
                block = event.get("content_block") or {}
                block_index = event.get("index")
                if isinstance(block, dict) and isinstance(block_index, int):
                    if block.get("type") == "thinking":
                        thinking_blocks_by_block_index[block_index] = {
                            "type": "thinking",
                            "thinking": str(block.get("thinking") or ""),
                            "signature": str(block.get("signature") or ""),
                        }
                        yield _openai_chunk(
                            stream_id,
                            model,
                            anthropic_stream_event={
                                "type": "content_block_start",
                                "index": block_index,
                                "content_block": {
                                    "type": "thinking",
                                    "thinking": "",
                                },
                            },
                        ).encode()
                        if block.get("thinking"):
                            yield _openai_chunk(
                                stream_id,
                                model,
                                reasoning_content=str(block["thinking"]),
                            ).encode()
                    elif block.get("type") == "redacted_thinking":
                        thinking_blocks_by_block_index[block_index] = {
                            "type": "redacted_thinking",
                            "data": str(block.get("data") or ""),
                        }
                        yield _openai_chunk(
                            stream_id,
                            model,
                            anthropic_stream_event={
                                "type": "content_block_start",
                                "index": block_index,
                                "content_block": {
                                    "type": "redacted_thinking",
                                    "data": str(block.get("data") or ""),
                                },
                            },
                        ).encode()
                if isinstance(block, dict) and block.get("type") == "server_tool_use":
                    server_search_started = True
                    query = _search_query_from_input(block.get("input"))
                    yield _openai_chunk(
                        stream_id,
                        model,
                        event={
                            "type": "status",
                            "data": {
                                "action": "web_search",
                                "description": (
                                    f"Searching: {query}"
                                    if query
                                    else "Searching the web"
                                ),
                                **({"queries": [query]} if query else {}),
                                "done": False,
                            },
                        },
                    ).encode()
                    continue
                if (
                    isinstance(block, dict)
                    and block.get("type") == "web_search_tool_result"
                ):
                    results = _web_search_results(block)
                    for result in results:
                        yield _openai_chunk(
                            stream_id,
                            model,
                            event=_source_event_from_search_result(result),
                        ).encode()
                    if server_search_started:
                        server_search_completed = True
                        yield _openai_chunk(
                            stream_id,
                            model,
                            event={
                                "type": "status",
                                "data": {
                                    "action": "web_search",
                                    "description": "Searched {{count}} sites",
                                    "urls": [
                                        item["url"]
                                        for item in results
                                        if item.get("url")
                                    ],
                                    "items": results,
                                    "done": True,
                                },
                            },
                        ).encode()
                    continue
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
                    thinking_block = (
                        thinking_blocks_by_block_index.get(block_index)
                        if isinstance(block_index, int)
                        else None
                    )
                    if thinking and thinking_block is not None:
                        thinking_block["thinking"] += str(thinking)
                    if thinking:
                        yield _openai_chunk(
                            stream_id, model, reasoning_content=thinking
                        ).encode()
                    continue

                if delta_type == "signature_delta":
                    signature = delta.get("signature") or ""
                    thinking_block = (
                        thinking_blocks_by_block_index.get(block_index)
                        if isinstance(block_index, int)
                        else None
                    )
                    if signature and thinking_block is not None:
                        thinking_block["signature"] += str(signature)
                        yield _openai_chunk(
                            stream_id,
                            model,
                            anthropic_stream_event={
                                "type": "content_block_delta",
                                "index": block_index,
                                "delta": {
                                    "type": "signature_delta",
                                    "signature": str(signature),
                                },
                            },
                        ).encode()
                    continue

                if delta_type == "redacted_thinking_delta":
                    redacted_data = delta.get("data") or ""
                    thinking_block = (
                        thinking_blocks_by_block_index.get(block_index)
                        if isinstance(block_index, int)
                        else None
                    )
                    if redacted_data and thinking_block is not None:
                        thinking_block["data"] += str(redacted_data)
                        yield _openai_chunk(
                            stream_id,
                            model,
                            anthropic_stream_event={
                                "type": "content_block_delta",
                                "index": block_index,
                                "delta": {
                                    "type": "redacted_thinking_delta",
                                    "data": str(redacted_data),
                                },
                            },
                        ).encode()
                    continue

                if delta_type == "text_delta":
                    text = delta.get("text") or ""
                    if text:
                        yield _openai_chunk(stream_id, model, content=text).encode()
                    continue

                if delta_type == "refusal_delta":
                    refusal = delta.get("refusal") or ""
                    if refusal:
                        yield _openai_chunk(stream_id, model, content=refusal).encode()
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

            if event_type == "content_block_stop":
                block_index = event.get("index")
                if (
                    isinstance(block_index, int)
                    and block_index in thinking_blocks_by_block_index
                ):
                    yield _openai_chunk(
                        stream_id,
                        model,
                        anthropic_stream_event={
                            "type": "content_block_stop",
                            "index": block_index,
                        },
                    ).encode()
                continue

            if event_type == "message_delta":
                delta = event.get("delta") or {}
                usage = event.get("usage") or {}
                if isinstance(usage, dict) and usage.get("output_tokens") is not None:
                    provider_usage.update(usage)
                    completion_tokens = int(usage.get("output_tokens") or 0)

                finish_reason = _claude_stop_reason_to_openai(delta.get("stop_reason"))

                usage_payload = None
                if prompt_tokens is not None and completion_tokens is not None:
                    if usage.get("cache_read_input_tokens") is not None:
                        cache_read_tokens = int(
                            usage.get("cache_read_input_tokens") or 0
                        )
                    if usage.get("cache_creation_input_tokens") is not None:
                        cache_write_tokens = int(
                            usage.get("cache_creation_input_tokens") or 0
                        )
                    adjusted_input = (
                        prompt_tokens + cache_read_tokens + cache_write_tokens
                    )
                    usage_payload = {
                        "prompt_tokens": adjusted_input,
                        "completion_tokens": completion_tokens,
                        "input_tokens": adjusted_input,
                        "uncached_input_tokens": prompt_tokens,
                        "output_tokens": completion_tokens,
                        "cache_read_tokens": cache_read_tokens,
                        "cache_write_tokens": cache_write_tokens,
                        "prompt_tokens_details": {
                            "cached_tokens": cache_read_tokens,
                            "cached_tokens_write": cache_write_tokens,
                        },
                        "provider_usage": dict(provider_usage),
                    }

                if delta.get("stop_reason"):
                    replay = build_replay()
                    yield _openai_chunk(
                        stream_id,
                        model,
                        finish_reason=finish_reason,
                        usage=usage_payload,
                        anthropic_replay=replay,
                    ).encode()
                    replay_sent = replay is not None
                continue

            if event_type == "message_stop":
                if server_search_started and not server_search_completed:
                    yield _openai_chunk(
                        stream_id,
                        model,
                        event={
                            "type": "status",
                            "data": {
                                "action": "web_search",
                                "description": "Searched the web",
                                "done": True,
                            },
                        },
                    ).encode()
                if not replay_sent:
                    replay = build_replay()
                    if replay is not None:
                        yield _openai_chunk(
                            stream_id,
                            model,
                            anthropic_replay=replay,
                        ).encode()
                        replay_sent = True
                if not done_sent:
                    yield b"data: [DONE]\n\n"
                    done_sent = True
                continue

    if not done_sent:
        yield _openai_error_chunk(
            stream_id,
            model,
            {
                "type": "upstream_stream_incomplete",
                "message": "Anthropic stream ended before message_stop",
            },
        ).encode()


def _anthropic_response_to_openai(response_data: dict, model: str) -> dict:
    content_text = ""
    reasoning_text = ""
    tool_calls: list[dict] = []
    thinking_blocks: list[dict] = []
    tool_call_index = 0

    for block in response_data.get("content", []) or []:
        if not isinstance(block, dict):
            continue
        block_type = block.get("type", "")
        if block_type == "text":
            content_text += str(block.get("text") or "")
            continue
        if block_type == "refusal":
            content_text += str(block.get("refusal") or "")
            continue
        if block_type == "thinking":
            reasoning_text += str(block.get("thinking") or "")
            thinking_blocks.append(
                {
                    "type": "thinking",
                    "thinking": str(block.get("thinking") or ""),
                    "signature": str(block.get("signature") or ""),
                }
            )
            continue
        if block_type == "redacted_thinking":
            thinking_blocks.append(
                {
                    "type": "redacted_thinking",
                    "data": str(block.get("data") or ""),
                }
            )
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
    replay = make_anthropic_replay(
        thinking_blocks,
        tool_call_ids=[tool_call["id"] for tool_call in tool_calls],
        visible_content=content_text,
        include_visible_content=True,
    )
    if replay:
        message[ANTHROPIC_REPLAY_FIELD] = replay

    finish_reason = _claude_stop_reason_to_openai(response_data.get("stop_reason"))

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
            "input_tokens": adjusted_input,
            "uncached_input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cache_read_tokens": cache_read,
            "cache_write_tokens": cache_write,
            "prompt_tokens_details": {
                "cached_tokens": cache_read,
                "cached_tokens_write": cache_write,
            },
            "provider_usage": dict(usage),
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
    effort = _normalize_effort(payload.pop("reasoning_effort", None))
    tools = payload.get("tools") or []

    upstream_model, resolved_effort, provider_family = _resolve_anthropic_target_model(
        cfg, requested_model, effort
    )
    api_base = _normalize_anthropic_api_base(url)

    system_blocks, anthropic_messages = await _openai_messages_to_anthropic(
        payload.get("messages", [])
    )
    web_search_enabled = _native_web_search_enabled(metadata)
    anthropic_tools = _openai_tools_to_anthropic(tools)
    anthropic_tools = _append_anthropic_native_tools(
        anthropic_tools,
        provider_family=provider_family,
        web_search_enabled=web_search_enabled,
    )
    if _has_deepseek_web_search_tool(anthropic_tools):
        _prepend_deepseek_time_context(anthropic_messages)

    anthropic_payload: dict[str, Any] = {
        "model": upstream_model,
        "messages": anthropic_messages,
        "max_tokens": _coerce_max_tokens(payload.get("max_tokens"), 64000),
        "stream": stream,
        "metadata": {"user_id": str(user.id if user else "anonymous")},
    }
    if resolved_effort == "instant":
        if provider_family == "deepseek":
            anthropic_payload["thinking"] = {"type": "disabled"}
        elif _is_claude_sonnet_5(upstream_model):
            anthropic_payload["thinking"] = {"type": "disabled"}
    else:
        if provider_family == "deepseek":
            anthropic_payload["thinking"] = {"type": "enabled"}
            anthropic_payload["output_config"] = {
                "effort": _deepseek_effort_for_api(upstream_model, resolved_effort)
            }
        elif _is_claude_sonnet_5(upstream_model):
            anthropic_payload["output_config"] = {
                "effort": _claude_effort_for_api(upstream_model, resolved_effort)
            }
        elif _is_claude_adaptive_model(upstream_model):
            anthropic_payload["thinking"] = {"type": "adaptive"}
            anthropic_payload["output_config"] = {
                "effort": _claude_effort_for_api(upstream_model, resolved_effort)
            }
        elif _is_claude_haiku_4_5(upstream_model):
            budget_tokens, max_tokens = _manual_thinking_budget(
                resolved_effort, anthropic_payload["max_tokens"]
            )
            anthropic_payload["max_tokens"] = max_tokens
            anthropic_payload["thinking"] = {
                "type": "enabled",
                "budget_tokens": budget_tokens,
                "display": "summarized",
            }
        else:
            anthropic_payload["thinking"] = {"type": "enabled"}
            anthropic_payload["output_config"] = {"effort": resolved_effort}
    if system_blocks:
        anthropic_payload["system"] = system_blocks

    if provider_family != "deepseek":
        _apply_claude_cache_breakpoints(system_blocks, anthropic_messages)

    stop = payload.get("stop")
    if isinstance(stop, list) and stop:
        anthropic_payload["stop_sequences"] = stop
    elif isinstance(stop, str) and stop.strip():
        anthropic_payload["stop_sequences"] = [stop.strip()]

    if anthropic_tools:
        anthropic_payload["tools"] = anthropic_tools
        tool_choice = _openai_tool_choice_to_anthropic(payload.get("tool_choice"))
        tool_choice = _compatible_tool_choice_for_claude_thinking(
            tool_choice, resolved_effort, provider_family
        )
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
            return PlainTextResponse(
                status_code=response.status, content=str(error_body)
            )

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
                        async for chunk in _anthropic_stream_to_openai(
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
        openai_response = _anthropic_response_to_openai(response_data, frontend_model)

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
