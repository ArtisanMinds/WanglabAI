import codecs
import json
import logging

import aiohttp

from open_webui.env import (
    AIOHTTP_CLIENT_SESSION_SSL,
    AIOHTTP_CLIENT_TIMEOUT_MODEL_LIST,
    ENABLE_FORWARD_USER_INFO_HEADERS,
)
from open_webui.models.users import UserModel
from open_webui.utils.anthropic_replay import (
    ANTHROPIC_REPLAY_FIELD,
    ANTHROPIC_STREAM_EVENT_FIELD,
    make_anthropic_replay,
    normalize_anthropic_replay,
)
from open_webui.utils.headers import include_user_info_headers

log = logging.getLogger(__name__)


def _usage_int(value) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError, OverflowError):
        return 0


def _anthropic_usage_from_openai(value) -> dict:
    usage = value if isinstance(value, dict) else {}
    prompt_details = usage.get("prompt_tokens_details")
    prompt_details = prompt_details if isinstance(prompt_details, dict) else {}
    cache_read = _usage_int(
        usage.get("cache_read_tokens") or prompt_details.get("cached_tokens")
    )
    cache_write = _usage_int(
        usage.get("cache_write_tokens")
        or prompt_details.get("cached_tokens_write")
    )
    prompt_total = _usage_int(
        usage.get("prompt_tokens") or usage.get("input_tokens")
    )
    uncached = usage.get("uncached_input_tokens")
    input_tokens = (
        _usage_int(uncached)
        if uncached is not None
        else max(0, prompt_total - cache_read - cache_write)
    )
    result = {
        "input_tokens": input_tokens,
        "output_tokens": _usage_int(
            usage.get("completion_tokens") or usage.get("output_tokens")
        ),
    }
    if cache_read:
        result["cache_read_input_tokens"] = cache_read
    if cache_write:
        result["cache_creation_input_tokens"] = cache_write
    return result


def _sse_frame_boundary(buffer: str):
    boundaries = []
    for separator in ("\r\n\r\n", "\n\n", "\r\r"):
        index = buffer.find(separator)
        if index >= 0:
            boundaries.append((index, len(separator)))
    return min(boundaries) if boundaries else None


async def _complete_sse_frames(source):
    buffer = ""
    decoder = codecs.getincrementaldecoder("utf-8")()
    iterator = source.__aiter__()
    try:
        async for chunk in iterator:
            buffer += decoder.decode(chunk) if isinstance(chunk, bytes) else str(chunk)
            while True:
                boundary = _sse_frame_boundary(buffer)
                if boundary is None:
                    break
                index, separator_length = boundary
                frame = buffer[:index]
                buffer = buffer[index + separator_length :]
                if frame.strip():
                    yield frame
        buffer += decoder.decode(b"", final=True)
        if buffer.strip():
            yield buffer
    finally:
        close = getattr(iterator, "aclose", None)
        if close is not None:
            await close()


def is_anthropic_url(url: str) -> bool:
    """Check if the URL is an Anthropic API endpoint."""
    return "api.anthropic.com" in url


async def get_anthropic_models(url: str, key: str, user: UserModel = None) -> dict:
    """
    Fetch models from Anthropic's /v1/models endpoint with pagination.
    Normalizes the response to OpenAI format.
    """
    timeout = aiohttp.ClientTimeout(total=AIOHTTP_CLIENT_TIMEOUT_MODEL_LIST)
    all_models = []
    after_id = None

    try:
        async with aiohttp.ClientSession(timeout=timeout, trust_env=True) as session:
            headers = {
                "x-api-key": key,
                "anthropic-version": "2023-06-01",
            }

            if ENABLE_FORWARD_USER_INFO_HEADERS and user:
                headers = include_user_info_headers(headers, user)

            while True:
                params = {"limit": 1000}
                if after_id:
                    params["after_id"] = after_id

                async with session.get(
                    f"{url}/models",
                    headers=headers,
                    params=params,
                    ssl=AIOHTTP_CLIENT_SESSION_SSL,
                ) as response:
                    if response.status != 200:
                        error_detail = f"HTTP Error: {response.status}"
                        try:
                            res = await response.json()
                            if "error" in res:
                                error_detail = f"External Error: {res['error']}"
                        except Exception:
                            pass
                        return {"object": "list", "data": [], "error": error_detail}

                    data = await response.json()

                    for model in data.get("data", []):
                        all_models.append(
                            {
                                "id": model.get("id"),
                                "object": "model",
                                "created": 0,
                                "owned_by": "anthropic",
                                "name": model.get("display_name", model.get("id")),
                            }
                        )

                    if not data.get("has_more", False):
                        break
                    after_id = data.get("last_id")

    except Exception as e:
        log.error(f"Anthropic connection error: {e}")
        return None

    return {"object": "list", "data": all_models}


##############################
#
# Anthropic Messages API Conversion Utilities
#
##############################


def convert_anthropic_to_openai_payload(anthropic_payload: dict) -> dict:
    """
    Convert an Anthropic Messages API request to OpenAI Chat Completions format.

    Anthropic format:
        {model, messages: [{role, content}], system, max_tokens, ...}
    OpenAI format:
        {model, messages: [{role, content}], max_tokens, ...}
    """
    openai_payload = {}

    # Model
    openai_payload["model"] = anthropic_payload.get("model", "")

    # Build messages list
    messages = []

    # System prompt (Anthropic has it as top-level, OpenAI as a system message)
    system = anthropic_payload.get("system")
    if system:
        if isinstance(system, str):
            messages.append({"role": "system", "content": system})
        elif isinstance(system, list):
            # Anthropic supports system as list of content blocks
            text_parts = []
            for block in system:
                if isinstance(block, dict) and block.get("type") == "text":
                    text_parts.append(block.get("text", ""))
                elif isinstance(block, str):
                    text_parts.append(block)
            messages.append({"role": "system", "content": "\n".join(text_parts)})

    # Convert messages
    for msg in anthropic_payload.get("messages", []):
        role = msg.get("role", "user")
        content = msg.get("content")

        if isinstance(content, str):
            messages.append({"role": role, "content": content})
        elif isinstance(content, list):
            # Convert Anthropic content blocks to OpenAI format
            openai_content = []
            tool_calls = []
            thinking_blocks = []

            for block in content:
                if not isinstance(block, dict):
                    openai_content.append({"type": "text", "text": str(block)})
                    continue
                block_type = block.get("type", "text")

                if block_type == "text":
                    openai_content.append(
                        {
                            "type": "text",
                            "text": block.get("text", ""),
                        }
                    )
                elif block_type == "image":
                    source = block.get("source", {})
                    if source.get("type") == "base64":
                        media_type = source.get("media_type", "image/png")
                        data = source.get("data", "")
                        openai_content.append(
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": f"data:{media_type};base64,{data}",
                                },
                            }
                        )
                    elif source.get("type") == "url":
                        openai_content.append(
                            {
                                "type": "image_url",
                                "image_url": {"url": source.get("url", "")},
                            }
                        )
                elif block_type == "tool_use":
                    tool_calls.append(
                        {
                            "id": block.get("id", ""),
                            "type": "function",
                            "function": {
                                "name": block.get("name", ""),
                                "arguments": (
                                    json.dumps(block.get("input", {}))
                                    if isinstance(block.get("input"), dict)
                                    else str(block.get("input", "{}"))
                                ),
                            },
                        }
                    )
                elif block_type == "thinking":
                    thinking_blocks.append(
                        {
                            "type": "thinking",
                            "thinking": str(block.get("thinking") or ""),
                            "signature": str(block.get("signature") or ""),
                        }
                    )
                elif block_type == "redacted_thinking":
                    thinking_blocks.append(
                        {
                            "type": "redacted_thinking",
                            "data": str(block.get("data") or ""),
                        }
                    )
                elif block_type == "tool_result":
                    # Tool results become separate tool messages in OpenAI format
                    tool_content = block.get("content", "")
                    if isinstance(tool_content, list):
                        tool_text_parts = []
                        for tc in tool_content:
                            if isinstance(tc, dict) and tc.get("type") == "text":
                                tool_text_parts.append(tc.get("text", ""))
                        tool_content = "\n".join(tool_text_parts)

                    # Propagate error status if present
                    if block.get("is_error"):
                        tool_content = f"Error: {tool_content}"

                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": block.get("tool_use_id", ""),
                            "content": tool_content,
                        }
                    )

            replay = make_anthropic_replay(
                thinking_blocks,
                tool_call_ids=[
                    str(tool_call.get("id") or "") for tool_call in tool_calls
                ],
                visible_content=(
                    openai_content[0]["text"]
                    if len(openai_content) == 1
                    and openai_content[0].get("type") == "text"
                    else openai_content
                ),
                include_visible_content=True,
            )

            # Build the message
            if tool_calls:
                # Assistant message with tool calls
                msg_dict = {"role": role}
                if openai_content:
                    # If there's only text, flatten it
                    if len(openai_content) == 1 and openai_content[0]["type"] == "text":
                        msg_dict["content"] = openai_content[0]["text"]
                    else:
                        msg_dict["content"] = openai_content
                else:
                    msg_dict["content"] = ""
                msg_dict["tool_calls"] = tool_calls
                if role == "assistant" and replay:
                    msg_dict[ANTHROPIC_REPLAY_FIELD] = replay
                messages.append(msg_dict)
            elif openai_content:
                # If there's only a single text block, flatten it to a string
                if len(openai_content) == 1 and openai_content[0]["type"] == "text":
                    msg_dict = {"role": role, "content": openai_content[0]["text"]}
                else:
                    msg_dict = {"role": role, "content": openai_content}
                if role == "assistant" and replay:
                    msg_dict[ANTHROPIC_REPLAY_FIELD] = replay
                messages.append(msg_dict)
            elif role == "assistant" and replay:
                messages.append(
                    {
                        "role": "assistant",
                        "content": "",
                        ANTHROPIC_REPLAY_FIELD: replay,
                    }
                )
        else:
            messages.append({"role": role, "content": str(content) if content else ""})

    openai_payload["messages"] = messages

    # max_tokens
    if "max_tokens" in anthropic_payload:
        openai_payload["max_tokens"] = anthropic_payload["max_tokens"]

    # Common parameters
    for param in ("temperature", "top_p", "stop_sequences", "stream"):
        if param in anthropic_payload:
            if param == "stop_sequences":
                openai_payload["stop"] = anthropic_payload[param]
            else:
                openai_payload[param] = anthropic_payload[param]

    # OpenAI-compatible providers put the authoritative final token counts in
    # a usage-only SSE chunk.  Anthropic's streaming adapter cannot recover
    # output usage when that chunk is omitted, so explicitly request it for
    # every streamed conversion.  This has no effect on non-streaming calls.
    if anthropic_payload.get("stream") is True:
        openai_payload["stream_options"] = {"include_usage": True}

    # Tools conversion: Anthropic → OpenAI
    if "tools" in anthropic_payload:
        openai_tools = []
        for tool in anthropic_payload["tools"]:
            openai_tools.append(
                {
                    "type": "function",
                    "function": {
                        "name": tool.get("name", ""),
                        "description": tool.get("description", ""),
                        "parameters": tool.get("input_schema", {}),
                    },
                }
            )
        openai_payload["tools"] = openai_tools

    # tool_choice
    if "tool_choice" in anthropic_payload:
        tc = anthropic_payload["tool_choice"]
        if isinstance(tc, dict):
            tc_type = tc.get("type", "auto")
            if tc_type == "auto":
                openai_payload["tool_choice"] = "auto"
            elif tc_type == "any":
                openai_payload["tool_choice"] = "required"
            elif tc_type == "tool":
                openai_payload["tool_choice"] = {
                    "type": "function",
                    "function": {"name": tc.get("name", "")},
                }

    return openai_payload


def convert_openai_to_anthropic_response(
    openai_response: dict, model: str = ""
) -> dict:
    """
    Convert a non-streaming OpenAI Chat Completions response to Anthropic Messages format.
    """
    import uuid as _uuid

    choice = {}
    if openai_response.get("choices"):
        choice = openai_response["choices"][0]

    message = choice.get("message", {})
    finish_reason = choice.get("finish_reason", "stop")

    # Map finish_reason to stop_reason
    stop_reason_map = {
        "stop": "end_turn",
        "length": "max_tokens",
        "tool_calls": "tool_use",
        "content_filter": "end_turn",
    }
    stop_reason = stop_reason_map.get(finish_reason, "end_turn")

    # Build content blocks
    content = []
    replay = normalize_anthropic_replay(message.get(ANTHROPIC_REPLAY_FIELD))
    if replay:
        content.extend(replay["thinking_blocks"])
    else:
        reasoning_content = (
            message.get("reasoning_content")
            or message.get("reasoning")
            or message.get("thinking")
        )
        if reasoning_content:
            content.append(
                {"type": "thinking", "thinking": str(reasoning_content)}
            )

    msg_content = (
        replay.get("visible_content", message.get("content"))
        if replay
        else message.get("content")
    )
    if msg_content:
        if isinstance(msg_content, list):
            for part in msg_content:
                if isinstance(part, dict) and part.get("type") == "text":
                    content.append({"type": "text", "text": part.get("text", "")})
        else:
            content.append({"type": "text", "text": str(msg_content)})

    # Tool calls → tool_use blocks
    tool_calls = message.get("tool_calls", [])
    for tc in tool_calls:
        func = tc.get("function", {})
        try:
            tool_input = json.loads(func.get("arguments", "{}"))
        except (json.JSONDecodeError, TypeError):
            tool_input = {}
        content.append(
            {
                "type": "tool_use",
                "id": tc.get("id", f"toolu_{_uuid.uuid4().hex[:24]}"),
                "name": func.get("name", ""),
                "input": tool_input,
            }
        )

    # Usage
    usage = _anthropic_usage_from_openai(openai_response.get("usage"))

    return {
        "id": openai_response.get("id", f"msg_{_uuid.uuid4().hex[:24]}"),
        "type": "message",
        "role": "assistant",
        "content": content,
        "model": model or openai_response.get("model", ""),
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": usage,
    }


async def openai_stream_to_anthropic_stream(openai_stream_generator, model: str = ""):
    """
    Convert an OpenAI SSE streaming response to Anthropic Messages SSE format.

    OpenAI sends: data: {"choices": [{"delta": {"content": "..."}}]}
    Anthropic sends: event: content_block_delta\\ndata: {"type": "content_block_delta", ...}

    Handles text content, tool calls, and mixed content with proper
    multi-block indexing as required by Anthropic's streaming protocol.
    """
    import uuid as _uuid

    msg_id = f"msg_{_uuid.uuid4().hex[:24]}"
    output_tokens = 0
    stop_reason = "end_turn"

    # Track content blocks with a running index.
    # Each text block or tool_use block gets its own index.
    current_block_index = 0
    text_block_open = False

    # Track tool call state: maps OpenAI tool_call index -> Anthropic block index
    # This allows handling multiple concurrent tool calls.
    tool_call_blocks = {}  # {openai_tc_index: anthropic_block_index}
    tool_call_started = {}  # {openai_tc_index: bool}
    provider_block_indices = {}
    provider_blocks_open = set()
    active_thinking_block = None

    # Emit message_start
    message_start = {
        "type": "message_start",
        "message": {
            "id": msg_id,
            "type": "message",
            "role": "assistant",
            "content": [],
            "model": model,
            "stop_reason": None,
            "stop_sequence": None,
            "usage": {"input_tokens": 0, "output_tokens": 0},
        },
    }
    yield f"event: message_start\ndata: {json.dumps(message_start)}\n\n".encode()

    frames = _complete_sse_frames(openai_stream_generator)
    try:
        async for chunk in frames:
            if isinstance(chunk, bytes):
                chunk = chunk.decode("utf-8", errors="ignore")

            for line in chunk.strip().split("\n"):
                line = line.strip()

                if not line or not line.startswith("data:"):
                    continue

                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    continue
                if data_str == "{}":
                    continue

                try:
                    data = json.loads(data_str)
                except (json.JSONDecodeError, TypeError):
                    continue

                stream_error = data.get("error")
                if stream_error:
                    if not isinstance(stream_error, dict):
                        stream_error = {"message": str(stream_error)}
                    error_event = {
                        "type": "error",
                        "error": {
                            "type": "api_error",
                            "message": str(
                                stream_error.get("message")
                                or stream_error.get("detail")
                                or "Wanglab Harness request failed"
                            ),
                        },
                    }
                    yield (
                        f"event: error\ndata: {json.dumps(error_event)}\n\n"
                    ).encode()
                    return

                choices = data.get("choices", [])
                if not choices:
                    # Check for usage in the final chunk
                    if data.get("usage"):
                        anthropic_usage = _anthropic_usage_from_openai(data["usage"])
                        output_tokens = anthropic_usage["output_tokens"]
                    continue

                delta = choices[0].get("delta", {})
                finish_reason = choices[0].get("finish_reason")

                # Update usage if present
                if data.get("usage"):
                    anthropic_usage = _anthropic_usage_from_openai(data["usage"])
                    output_tokens = anthropic_usage["output_tokens"]

                provider_event = delta.get(ANTHROPIC_STREAM_EVENT_FIELD)
                if isinstance(provider_event, dict):
                    provider_event_type = provider_event.get("type")
                    provider_index = provider_event.get("index")

                    if provider_event_type == "content_block_start":
                        if text_block_open:
                            block_stop = {
                                "type": "content_block_stop",
                                "index": current_block_index,
                            }
                            yield f"event: content_block_stop\ndata: {json.dumps(block_stop)}\n\n".encode()
                            text_block_open = False
                            current_block_index += 1

                        content_block = provider_event.get("content_block") or {}
                        block_type = content_block.get("type")
                        if block_type in {"thinking", "redacted_thinking"}:
                            target_index = current_block_index
                            current_block_index += 1
                            provider_block_indices[provider_index] = target_index
                            provider_blocks_open.add(provider_index)
                            if block_type == "thinking":
                                active_thinking_block = provider_index

                            block_start = {
                                "type": "content_block_start",
                                "index": target_index,
                                "content_block": (
                                    {"type": "thinking", "thinking": ""}
                                    if block_type == "thinking"
                                    else {
                                        "type": "redacted_thinking",
                                        "data": str(content_block.get("data") or ""),
                                    }
                                ),
                            }
                            yield f"event: content_block_start\ndata: {json.dumps(block_start)}\n\n".encode()

                    elif provider_event_type == "content_block_delta":
                        target_index = provider_block_indices.get(provider_index)
                        provider_delta = provider_event.get("delta") or {}
                        if target_index is not None and isinstance(
                            provider_delta, dict
                        ):
                            block_delta = {
                                "type": "content_block_delta",
                                "index": target_index,
                                "delta": provider_delta,
                            }
                            yield f"event: content_block_delta\ndata: {json.dumps(block_delta)}\n\n".encode()

                    elif provider_event_type == "content_block_stop":
                        target_index = provider_block_indices.get(provider_index)
                        if (
                            target_index is not None
                            and provider_index in provider_blocks_open
                        ):
                            block_stop = {
                                "type": "content_block_stop",
                                "index": target_index,
                            }
                            yield f"event: content_block_stop\ndata: {json.dumps(block_stop)}\n\n".encode()
                            provider_blocks_open.discard(provider_index)
                            if active_thinking_block == provider_index:
                                active_thinking_block = None

                reasoning_content = (
                    delta.get("reasoning_content")
                    or delta.get("reasoning")
                    or delta.get("thinking")
                )
                if reasoning_content:
                    if active_thinking_block is None:
                        active_thinking_block = f"fallback-{current_block_index}"
                        provider_block_indices[active_thinking_block] = (
                            current_block_index
                        )
                        provider_blocks_open.add(active_thinking_block)
                        block_start = {
                            "type": "content_block_start",
                            "index": current_block_index,
                            "content_block": {"type": "thinking", "thinking": ""},
                        }
                        current_block_index += 1
                        yield f"event: content_block_start\ndata: {json.dumps(block_start)}\n\n".encode()

                    target_index = provider_block_indices[active_thinking_block]
                    block_delta = {
                        "type": "content_block_delta",
                        "index": target_index,
                        "delta": {
                            "type": "thinking_delta",
                            "thinking": str(reasoning_content),
                        },
                    }
                    yield f"event: content_block_delta\ndata: {json.dumps(block_delta)}\n\n".encode()

                # --- Handle text content ---
                content = delta.get("content")
                if content is not None:
                    if not text_block_open:
                        # Start a new text content block
                        block_start = {
                            "type": "content_block_start",
                            "index": current_block_index,
                            "content_block": {"type": "text", "text": ""},
                        }
                        yield f"event: content_block_start\ndata: {json.dumps(block_start)}\n\n".encode()
                        text_block_open = True

                    # Send text delta
                    block_delta = {
                        "type": "content_block_delta",
                        "index": current_block_index,
                        "delta": {"type": "text_delta", "text": content},
                    }
                    yield f"event: content_block_delta\ndata: {json.dumps(block_delta)}\n\n".encode()

                # --- Handle tool calls ---
                tool_calls = delta.get("tool_calls")
                if tool_calls:
                    # Close text block if one is open (text comes before tools)
                    if text_block_open:
                        block_stop = {
                            "type": "content_block_stop",
                            "index": current_block_index,
                        }
                        yield f"event: content_block_stop\ndata: {json.dumps(block_stop)}\n\n".encode()
                        text_block_open = False
                        current_block_index += 1

                    for tc in tool_calls:
                        tc_index = tc.get("index", 0)

                        if tc_index not in tool_call_started:
                            # First time seeing this tool call — emit content_block_start
                            tool_call_blocks[tc_index] = current_block_index
                            tool_call_started[tc_index] = True

                            # Extract tool call ID and name from the first chunk
                            tc_id = tc.get("id", f"toolu_{_uuid.uuid4().hex[:24]}")
                            tc_name = tc.get("function", {}).get("name", "")

                            block_start = {
                                "type": "content_block_start",
                                "index": current_block_index,
                                "content_block": {
                                    "type": "tool_use",
                                    "id": tc_id,
                                    "name": tc_name,
                                    "input": {},
                                },
                            }
                            yield f"event: content_block_start\ndata: {json.dumps(block_start)}\n\n".encode()
                            current_block_index += 1

                        # Emit argument chunks as input_json_delta
                        args_chunk = tc.get("function", {}).get("arguments", "")
                        if args_chunk:
                            block_delta = {
                                "type": "content_block_delta",
                                "index": tool_call_blocks[tc_index],
                                "delta": {
                                    "type": "input_json_delta",
                                    "partial_json": args_chunk,
                                },
                            }
                            yield f"event: content_block_delta\ndata: {json.dumps(block_delta)}\n\n".encode()

                # --- Handle finish reason ---
                if finish_reason is not None:
                    stop_reason_map = {
                        "stop": "end_turn",
                        "length": "max_tokens",
                        "tool_calls": "tool_use",
                    }
                    stop_reason = stop_reason_map.get(finish_reason, "end_turn")

    except Exception as e:
        log.error(f"Error in Anthropic stream conversion: {e}")
        error_event = {
            "type": "error",
            "error": {"type": "api_error", "message": str(e)},
        }
        yield f"event: error\ndata: {json.dumps(error_event)}\n\n".encode()
        return
    finally:
        await frames.aclose()

    # Close any open text block
    if text_block_open:
        block_stop = {"type": "content_block_stop", "index": current_block_index}
        yield f"event: content_block_stop\ndata: {json.dumps(block_stop)}\n\n".encode()

    # Close provider-native thinking blocks if an upstream stream ended early.
    for provider_index in list(provider_blocks_open):
        block_index = provider_block_indices.get(provider_index)
        if block_index is not None:
            block_stop = {"type": "content_block_stop", "index": block_index}
            yield f"event: content_block_stop\ndata: {json.dumps(block_stop)}\n\n".encode()

    # Close any open tool call blocks
    for tc_index, block_index in tool_call_blocks.items():
        block_stop = {"type": "content_block_stop", "index": block_index}
        yield f"event: content_block_stop\ndata: {json.dumps(block_stop)}\n\n".encode()

    # Emit message_delta with stop reason
    message_delta = {
        "type": "message_delta",
        "delta": {
            "stop_reason": stop_reason,
            "stop_sequence": None,
        },
        # Anthropic's streaming schema only permits cumulative output_tokens
        # in message_delta. Input/cache usage belongs to message_start.
        "usage": {"output_tokens": output_tokens},
    }
    yield f"event: message_delta\ndata: {json.dumps(message_delta)}\n\n".encode()

    # Emit message_stop
    yield f"event: message_stop\ndata: {json.dumps({'type': 'message_stop'})}\n\n".encode()
