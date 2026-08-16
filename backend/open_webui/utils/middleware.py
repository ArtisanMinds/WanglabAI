import copy
import time
import logging
import sys
import os
import base64
import textwrap

import asyncio
from aiocache import cached
from typing import Any, Optional
import random
import json
import html
import inspect
import re
import ast

from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor


from fastapi import Request, HTTPException
from fastapi.responses import HTMLResponse
from starlette.responses import Response, StreamingResponse, JSONResponse


from open_webui.utils.misc import is_string_allowed
from open_webui.models.oauth_sessions import OAuthSessions
from open_webui.models.chats import Chats
from open_webui.models.folders import Folders
from open_webui.models.files import Files
from open_webui.models.users import Users
from open_webui.socket.main import (
    get_event_call,
    get_event_emitter,
)
from open_webui.routers.tasks import generate_title
from open_webui.utils.tools import get_builtin_tools

from open_webui.utils.webhook import post_webhook
from open_webui.utils.files import (
    convert_markdown_base64_images,
    convert_markdown_external_images_to_local,
    convert_markdown_generated_images_to_local,
    ensure_image_download_links,
    get_image_data,
    get_file_url_from_base64,
    get_image_base64_from_url,
    get_image_url_from_base64,
    upload_image,
)


from open_webui.models.users import UserModel
from open_webui.models.functions import Functions
from open_webui.models.models import Models
from open_webui.models.groups import Groups

from open_webui.utils.context_budget import truncate_sources, verify_and_trim_messages
from open_webui.utils.agent_context import (
    context_overflow_error_message,
    is_context_overflow_error,
    maybe_compact_agent_context,
)
from open_webui.utils.agent_runtime import (
    next_provider_step,
    record_assistant_completed,
    record_provider_completed,
    record_provider_failed,
    record_tool_call,
    record_tool_result,
    stable_tool_call_id,
)


from open_webui.utils.sanitize import sanitize_code
from open_webui.utils.chat import generate_chat_completion
from open_webui.utils.chat_id import is_saved_chat_id
from open_webui.utils.task import (
    get_task_model_id,
    rag_template,
    tools_function_calling_generation_template,
)
from open_webui.utils.misc import (
    get_message_list,
    add_or_update_system_message,
    add_or_update_user_message,
    get_last_user_message,
    get_last_user_message_item,
    get_last_assistant_message,
    get_system_message,
    prepend_to_first_user_message_content,
    convert_logit_bias_input_to_json,
    get_content_from_message,
    convert_output_to_messages,
)
from open_webui.utils.tools import (
    get_tools,
    get_updated_tool_function,
    get_terminal_tools,
)
from open_webui.utils.access_control import has_connection_access
from open_webui.utils.plugin import load_function_module_by_id
from open_webui.utils.filter import (
    get_sorted_filter_ids,
    process_filter_functions,
)
from open_webui.utils.code_interpreter import execute_code_jupyter
from open_webui.utils.payload import (
    apply_model_params_to_body_openai,
    apply_system_prompt_to_body,
)
from open_webui.utils.response import merge_usage, normalize_usage
from open_webui.utils.openai_responses import normalize_responses_output_for_display
from open_webui.utils.anthropic_replay import (
    ANTHROPIC_REPLAY_FIELD,
    ANTHROPIC_REPLAY_OUTPUT_TYPE,
    ANTHROPIC_STREAM_EVENT_FIELD,
    anthropic_replay_output_item,
    anthropic_replays_from_output,
    normalize_anthropic_replay,
    strip_anthropic_private_fields,
)
from open_webui.utils.mcp.client import MCPClient


from open_webui.config import (
    CACHE_DIR,
    DEFAULT_TOOLS_FUNCTION_CALLING_PROMPT_TEMPLATE,
    DEFAULT_CODE_INTERPRETER_PROMPT,
    CODE_INTERPRETER_PYODIDE_PROMPT,
    CODE_INTERPRETER_BLOCKED_MODULES,
)
from open_webui.env import (
    GLOBAL_LOG_LEVEL,
    ENABLE_CHAT_RESPONSE_EXTERNAL_IMAGE_LOCALIZATION,
    CHAT_RESPONSE_STREAM_DELTA_CHUNK_SIZE,
    CHAT_RESPONSE_MAX_TOOL_CALL_RETRIES,
    BYPASS_MODEL_ACCESS_CONTROL,
    ENABLE_REALTIME_CHAT_SAVE,
    RAG_SYSTEM_CONTEXT,
    ENABLE_FORWARD_USER_INFO_HEADERS,
    FORWARD_SESSION_INFO_HEADER_CHAT_ID,
    FORWARD_SESSION_INFO_HEADER_MESSAGE_ID,
    AGENT_AUTO_SELECT_TERMINAL,
    AGENT_AUTO_SKILLS,
    AGENT_DEFAULT_TERMINAL_ID,
)
from open_webui.utils.headers import include_user_info_headers
from open_webui.constants import TASKS

logging.basicConfig(stream=sys.stdout, level=GLOBAL_LOG_LEVEL)
log = logging.getLogger(__name__)


DEFAULT_REASONING_TAGS = [
    ("<think>", "</think>"),
    ("<thinking>", "</thinking>"),
    ("<reason>", "</reason>"),
    ("<reasoning>", "</reasoning>"),
    ("<thought>", "</thought>"),
    ("<Thought>", "</Thought>"),
    ("<|begin_of_thought|>", "<|end_of_thought|>"),
    ("◁think▷", "◁/think▷"),
]
DEFAULT_SOLUTION_TAGS = [("<|begin_of_solution|>", "<|end_of_solution|>")]
DEFAULT_CODE_INTERPRETER_TAGS = [("<code_interpreter>", "</code_interpreter>")]


def _model_meta_dict(model: Optional[dict]) -> dict:
    meta = ((model or {}).get("info") or {}).get("meta") or {}
    if hasattr(meta, "model_dump"):
        return meta.model_dump()
    return meta if isinstance(meta, dict) else {}


def output_id(prefix: str) -> str:
    """Generate OR-style ID: prefix + 24-char hex UUID."""
    return f"{prefix}_{uuid4().hex[:24]}"


def _complete_output_timing(item: dict) -> None:
    """Complete local timing fields even when the provider omitted them."""
    ended_at = item.get("ended_at")
    try:
        ended_at = float(ended_at) if ended_at is not None else time.time()
    except (TypeError, ValueError):
        ended_at = time.time()

    try:
        started_at = float(item.get("started_at"))
    except (TypeError, ValueError):
        started_at = ended_at

    item["started_at"] = started_at
    item["ended_at"] = ended_at
    item["duration"] = max(0, int(ended_at - started_at))


def _merge_output_item_timing(
    item: dict, previous_item: dict | None = None, *, complete: bool = False
) -> dict:
    item = item.copy()
    previous_item = previous_item or {}

    if item.get("type") != "reasoning":
        return item

    def numeric_values(key: str) -> list[float]:
        values = []
        for source in (previous_item, item):
            try:
                value = float(source.get(key))
            except (TypeError, ValueError):
                continue
            values.append(value)
        return values

    started_at = numeric_values("started_at")
    ended_at = numeric_values("ended_at")
    durations = numeric_values("duration")

    item["started_at"] = min(started_at) if started_at else time.time()
    if complete and not ended_at:
        ended_at.append(time.time())
    if ended_at:
        item["ended_at"] = max(ended_at)
        durations.append(max(0, item["ended_at"] - item["started_at"]))
    if durations:
        item["duration"] = max(0, int(max(durations)))

    if complete:
        if item.get("duration") is None:
            _complete_output_timing(item)
        item["status"] = "completed"

    return item


def _split_tool_calls(
    tool_calls: list[dict],
) -> list[dict]:
    """Expand tool calls whose arguments contain multiple back-to-back JSON objects.

    Some providers send multiple complete JSON argument objects
    under the same tool call index, producing concatenated invalid JSON like:
        '{"query":"A","count":5}{"query":"B","count":5}'

    Each such tool call is split into separate entries so each gets executed
    independently. Single-object arguments pass through unchanged.
    """

    def split_json_objects(raw: str) -> list[str]:
        decoder = json.JSONDecoder()
        results = []
        position = 0

        while position < len(raw):
            while position < len(raw) and raw[position].isspace():
                position += 1
            if position >= len(raw):
                break
            try:
                _, end = decoder.raw_decode(raw, position)
                results.append(raw[position:end].strip())
                position = end
            except json.JSONDecodeError:
                return [raw]

        return results or [raw]

    expanded = []
    for tool_call in tool_calls:
        arguments = tool_call.get("function", {}).get("arguments", "")
        split_arguments = split_json_objects(arguments)

        if len(split_arguments) <= 1:
            expanded.append(tool_call)
        else:
            for argument in split_arguments:
                cloned = copy.deepcopy(tool_call)
                cloned["id"] = f"call_{uuid4().hex[:24]}"
                cloned["function"]["arguments"] = argument
                expanded.append(cloned)

    return expanded


def split_content_and_whitespace(content):
    content_stripped = content.rstrip()
    original_whitespace = (
        content[len(content_stripped) :] if len(content) > len(content_stripped) else ""
    )
    return content_stripped, original_whitespace


def is_opening_code_block(content):
    backtick_segments = content.split("```")
    # Even number of segments means the last backticks are opening a new block
    return len(backtick_segments) > 1 and len(backtick_segments) % 2 == 0


def serialize_output(output: list) -> str:
    """
    Convert OR-aligned output items to HTML for display.
    For LLM consumption, use convert_output_to_messages() instead.
    """
    output = normalize_responses_output_for_display(output)
    content = ""

    # First pass: collect function_call_output items by call_id for lookup
    tool_outputs = {}
    for item in output:
        if item.get("type") == "function_call_output":
            tool_outputs[item.get("call_id")] = item

    # Second pass: render items in order
    for idx, item in enumerate(output):
        item_type = item.get("type", "")

        if item_type == "message":
            for content_part in item.get("content", []):
                if "text" in content_part:
                    text = content_part.get("text", "").strip()
                    if text:
                        content = f"{content}{text}\n"

        elif item_type == "function_call":
            # Render tool call inline with its result (if available)
            if content and not content.endswith("\n"):
                content += "\n"

            call_id = item.get("call_id", "")
            name = item.get("name", "")
            arguments = item.get("arguments", "")

            result_item = tool_outputs.get(call_id)
            if result_item:
                result_text = ""
                for result_output in result_item.get("output", []):
                    if "text" in result_output:
                        output_text = result_output.get("text", "")
                        result_text += (
                            str(output_text)
                            if not isinstance(output_text, str)
                            else output_text
                        )
                files = result_item.get("files")
                embeds = result_item.get("embeds", "")

                content += f'<details type="tool_calls" done="true" id="{call_id}" name="{name}" arguments="{html.escape(json.dumps(arguments))}" result="{html.escape(json.dumps(result_text, ensure_ascii=False))}" files="{html.escape(json.dumps(files)) if files else ""}" embeds="{html.escape(json.dumps(embeds))}">\n<summary>Tool Executed</summary>\n</details>\n'
            else:
                content += f'<details type="tool_calls" done="false" id="{call_id}" name="{name}" arguments="{html.escape(json.dumps(arguments))}">\n<summary>Executing...</summary>\n</details>\n'

        elif item_type == "function_call_output":
            # Already handled inline with function_call above
            pass

        elif item_type == "reasoning":
            reasoning_content = ""
            # Check for 'summary' (new structure) or 'content' (legacy/fallback)
            source_list = item.get("summary", []) or item.get("content", [])
            for content_part in source_list:
                if "text" in content_part:
                    reasoning_content += content_part.get("text", "")
                elif "summary" in content_part:  # Handle potential nested logic if any
                    pass

            reasoning_content = reasoning_content.strip()

            duration = item.get("duration")
            status = item.get("status", "in_progress")

            # Infer completion: if this reasoning item is NOT the last item,
            # render as done (a subsequent item means reasoning is complete)
            is_last_item = idx == len(output) - 1

            if content and not content.endswith("\n"):
                content += "\n"

            display = html.escape(
                "\n".join(
                    (f"> {line}" if not line.startswith(">") else line)
                    for line in reasoning_content.splitlines()
                )
            )

            if status == "completed" or duration is not None or not is_last_item:
                content = f'{content}<details type="reasoning" done="true" duration="{duration or 0}">\n<summary>Thought for {duration or 0} seconds</summary>\n{display}\n</details>\n'
            else:
                content = f'{content}<details type="reasoning" done="false">\n<summary>Thinking…</summary>\n{display}\n</details>\n'

        elif item_type == "open_webui:code_interpreter":
            content_stripped, original_whitespace = split_content_and_whitespace(
                content
            )
            if is_opening_code_block(content_stripped):
                content = content_stripped.rstrip("`").rstrip() + original_whitespace
            else:
                content = content_stripped + original_whitespace

            if content and not content.endswith("\n"):
                content += "\n"

            # Render the code_interpreter item as a <details> block
            # so the frontend Collapsible renders "Analyzing..."/"Analyzed".
            code = item.get("code", "").strip()
            lang = item.get("lang", "python")
            status = item.get("status", "in_progress")
            duration = item.get("duration")
            is_last_item = idx == len(output) - 1

            # Build inner content: code block
            display = ""
            if code:
                display = f"```{lang}\n{code}\n```"

            # Build output attribute as HTML-escaped JSON for CodeBlock.svelte
            ci_output = item.get("output")
            output_attr = ""
            if ci_output:
                if isinstance(ci_output, dict):
                    output_json = json.dumps(ci_output, ensure_ascii=False)
                else:
                    output_json = json.dumps(
                        {"result": str(ci_output)}, ensure_ascii=False
                    )
                output_attr = f' output="{html.escape(output_json)}"'

            if status == "completed" or duration is not None or not is_last_item:
                content += f'<details type="code_interpreter" done="true" duration="{duration or 0}"{output_attr}>\n<summary>Analyzed</summary>\n{display}\n</details>\n'
            else:
                content += f'<details type="code_interpreter" done="false"{output_attr}>\n<summary>Analyzing…</summary>\n{display}\n</details>\n'

    return content.strip()


def has_message_output_text(output: object) -> bool:
    """Return whether Responses output contains visible assistant text."""
    if not isinstance(output, list):
        return False

    for item in output:
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        for part in item.get("content", []):
            if (
                isinstance(part, dict)
                and part.get("type") in {"output_text", "text"}
                and isinstance(part.get("text"), str)
                and part["text"].strip()
            ):
                return True

    return False


def process_assistant_output_images(
    request: Request,
    output: list,
    metadata: dict,
    user: UserModel,
    *,
    localize_external: bool = False,
    add_download_links: bool = False,
) -> bool:
    """
    Normalize assistant markdown image outputs in-place.

    Returns True when any output text was changed.
    """
    changed = False
    img_metadata = {
        "chat_id": metadata.get("chat_id"),
        "message_id": metadata.get("message_id"),
    }
    image_messages = []

    for item in list(output or []):
        if not isinstance(item, dict):
            continue

        if item.get("type") != "message":
            if item.get("_generated_image_normalized"):
                continue
            markdown_parts = []
            if isinstance(item.get("images"), list):
                markdown_parts.extend(
                    filter(
                        None,
                        [
                            image_part_to_markdown(request, image, img_metadata, user)
                            for image in item["images"]
                        ],
                    )
                )
            item_markdown = image_part_to_markdown(request, item, img_metadata, user)
            if item_markdown:
                markdown_parts.append(item_markdown)
            markdown = "\n\n".join(markdown_parts).strip()
            if markdown:
                item["_generated_image_normalized"] = True
                image_messages.append(
                    {
                        "type": "message",
                        "id": output_id("msg"),
                        "status": "completed",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": markdown}],
                        "_generated_images": True,
                    }
                )
                changed = True
            continue

        new_content = []
        content_changed = False
        for part in item.get("content", []):
            if not isinstance(part, dict):
                new_content.append(part)
                continue

            if part.get("type") == "output_text" and part.get("text"):
                text = convert_markdown_base64_images(
                    request,
                    part["text"],
                    img_metadata,
                    user,
                )
                text = convert_markdown_generated_images_to_local(
                    request,
                    text,
                    img_metadata,
                    user,
                )

                if localize_external:
                    text = convert_markdown_external_images_to_local(
                        request,
                        text,
                        img_metadata,
                        user,
                    )

                if add_download_links:
                    text = ensure_image_download_links(text)

                if text != part["text"]:
                    part = {**part, "text": text}
                    changed = True
                    content_changed = True

                new_content.append(part)
                continue

            if part.get("type") in {"image", "image_url", "output_image"} or any(
                key in part for key in ("b64_json", "base64", "data")
            ):
                markdown = image_part_to_markdown(request, part, img_metadata, user)
                if markdown:
                    new_content.append({"type": "output_text", "text": markdown})
                    changed = True
                    content_changed = True
                    continue

            new_content.append(part)

        if content_changed:
            item["content"] = new_content

    if image_messages:
        output.extend(image_messages)

    return changed


def _local_image_markdown(url: str, alt_text: str = "Generated Image") -> str:
    if not url:
        return ""
    return ensure_image_download_links(f"![{alt_text}]({url})")


def localize_generated_image_url(
    request: Request,
    url: str,
    metadata: dict,
    user: UserModel,
) -> str | None:
    if not url:
        return None
    if "/api/v1/files/" in url:
        return url
    if url.startswith("data:image/"):
        return get_image_url_from_base64(request, url, metadata, user)
    if url.startswith("http://") or url.startswith("https://"):
        try:
            image_data, content_type = get_image_data(url)
            if image_data is not None and content_type:
                _, local_url = upload_image(
                    request,
                    image_data,
                    content_type,
                    {
                        "chat_id": metadata.get("chat_id"),
                        "message_id": metadata.get("message_id"),
                    },
                    user,
                )
                return local_url
        except Exception as e:
            log.warning(f"Failed to localize generated image {url[:100]}: {e}")
    return url


def image_part_to_markdown(
    request: Request,
    part: dict,
    metadata: dict,
    user: UserModel,
) -> str:
    if not isinstance(part, dict):
        return ""

    url = part.get("url") or part.get("image_url")
    if isinstance(url, dict):
        url = url.get("url")

    encoded = (
        part.get("b64_json")
        or part.get("base64")
        or part.get("data")
        or part.get("result")
    )
    if not url and isinstance(encoded, str):
        if encoded.startswith("data:image/"):
            url = encoded
        else:
            mime_type = (
                part.get("media_type")
                or part.get("mime_type")
                or part.get("content_type")
                or "image/png"
            )
            url = f"data:{mime_type};base64,{encoded}"

    if not isinstance(url, str) or not url:
        return ""

    local_url = localize_generated_image_url(request, url, metadata, user)
    return _local_image_markdown(local_url or url)


def append_image_urls_to_output(output: list, image_urls: list[str]) -> bool:
    if not image_urls:
        return False

    text = "\n\n".join(
        _local_image_markdown(url) for url in image_urls if isinstance(url, str) and url
    ).strip()
    if not text:
        return False

    output.append(
        {
            "type": "message",
            "id": output_id("msg"),
            "status": "completed",
            "role": "assistant",
            "content": [{"type": "output_text", "text": text}],
            "_generated_images": True,
        }
    )
    return True


def append_native_web_search_tool(form_data: dict) -> None:
    tools = form_data.get("tools")
    if not isinstance(tools, list):
        tools = []
    if not any(
        isinstance(tool, dict) and str(tool.get("type", "")).startswith("web_search")
        for tool in tools
    ):
        tools.append({"type": "web_search"})
    form_data["tools"] = tools


def get_model_api_type(model: dict) -> str:
    if not isinstance(model, dict):
        return ""
    return str(
        model.get("api_type")
        or (model.get("openai") or {}).get("api_type")
        or ((model.get("info") or {}).get("meta") or {}).get("api_type")
        or ""
    )


def deep_merge(target, source):
    """
    Merge source into target recursively (returning new structure).
    - Dicts: Recursive merge.
    - Strings: Concatenation.
    - Others: Overwrite.
    """
    if isinstance(target, dict) and isinstance(source, dict):
        new_target = target.copy()
        for k, v in source.items():
            if k in new_target:
                new_target[k] = deep_merge(new_target[k], v)
            else:
                new_target[k] = v
        return new_target
    elif isinstance(target, str) and isinstance(source, str):
        return target + source
    else:
        return source


def handle_responses_streaming_event(
    data: dict,
    current_output: list,
) -> tuple[list, dict | None]:
    """
    Handle Responses API streaming events in a pure functional way.

    Args:
        data: The event data
        current_output: List of output items (treated as immutable)

    Returns:
        tuple[list, dict | None]: (new_output, metadata)
        - new_output: The updated output list.
        - metadata: Metadata to emit (e.g. usage), {} if update occurred, None if skip.
    """
    # Default: no change
    # Note: treating current_output as immutable, but avoiding full deepcopy for perf.
    # We will shallow copy only if we need to modify the list structure or items.

    event_type = data.get("type", "")

    if event_type == "response.output_item.added":
        item = data.get("item", {})
        if item:
            new_output = list(current_output)
            if new_output and new_output[-1].get("type") == "reasoning":
                new_output[-1] = _merge_output_item_timing(
                    new_output[-1], complete=True
                )
            new_output.append(_merge_output_item_timing(item))
            return new_output, None
        return current_output, None

    elif event_type == "response.content_part.added":
        part = data.get("part", {})
        output_index = data.get("output_index", len(current_output) - 1)

        if current_output and 0 <= output_index < len(current_output):
            new_output = list(current_output)
            # Copy the item to mutate it
            item = new_output[output_index].copy()
            new_output[output_index] = item

            if "content" not in item:
                item["content"] = []
            else:
                # Copy content list
                item["content"] = list(item["content"])

            if item.get("type") == "reasoning":
                # Reasoning items should not have content parts
                pass
            else:
                item["content"].append(part)
            return new_output, None
        return current_output, None

    elif event_type == "response.reasoning_summary_part.added":
        part = data.get("part", {})
        output_index = data.get("output_index", len(current_output) - 1)

        if current_output and 0 <= output_index < len(current_output):
            new_output = list(current_output)
            item = new_output[output_index].copy()
            new_output[output_index] = item

            if "summary" not in item:
                item["summary"] = []
            else:
                item["summary"] = list(item["summary"])

            item["summary"].append(part)
            return new_output, None
        return current_output, None

    elif event_type.startswith("response.") and event_type.endswith(".delta"):
        # Generic Delta Handling
        parts = event_type.split(".")
        if len(parts) >= 3:
            delta_type = parts[1]
            delta = data.get("delta", "")

            output_index = data.get("output_index", len(current_output) - 1)

            if current_output and 0 <= output_index < len(current_output):
                new_output = list(current_output)
                item = new_output[output_index].copy()
                new_output[output_index] = item
                item_type = item.get("type", "")

                # Determine target field and object based on delta_type and item_type
                if delta_type == "function_call_arguments":
                    key = "arguments"
                    if item_type == "function_call":
                        # Function call args are usually strings
                        item[key] = item.get(key, "") + str(delta)
                else:
                    # Generic handling, refined by item type below
                    pass

                    if item_type == "message":
                        # Message items: "text"/"output_text" -> "text"
                        # "reasoning_text" -> Skipped (should use reasoning item)
                        if delta_type in ["text", "output_text"]:
                            key = "text"
                        elif delta_type in ["reasoning_text", "reasoning_summary_text"]:
                            # Skip reasoning updates for message items
                            return new_output, None
                        else:
                            key = delta_type

                        content_index = data.get("content_index", 0)
                        if "content" not in item:
                            item["content"] = []
                        else:
                            item["content"] = list(item["content"])
                        content_list = item["content"]

                        while len(content_list) <= content_index:
                            content_list.append({"type": "text", "text": ""})

                        # Copy the part to mutate it
                        part = content_list[content_index].copy()
                        content_list[content_index] = part

                        current_val = part.get(key)
                        if current_val is None:
                            # Initialize based on delta type
                            current_val = {} if isinstance(delta, dict) else ""

                        part[key] = deep_merge(current_val, delta)

                    elif item_type == "reasoning":
                        # Reasoning items: "reasoning_text"/"reasoning_summary_text" -> "text"
                        # "text"/"output_text" -> Skipped (should use message item)
                        if delta_type == "reasoning_summary_text":
                            # Summary updates -> item['summary']
                            key = "text"
                            summary_index = data.get("summary_index", 0)
                            if "summary" not in item:
                                item["summary"] = []
                            else:
                                item["summary"] = list(item["summary"])
                            summary_list = item["summary"]

                            while len(summary_list) <= summary_index:
                                summary_list.append(
                                    {"type": "summary_text", "text": ""}
                                )

                            part = summary_list[summary_index].copy()
                            summary_list[summary_index] = part

                            target_val = part.get(key, "")
                            part[key] = deep_merge(target_val, delta)

                        elif delta_type == "reasoning_text":
                            # Reasoning body updates -> item['content']
                            key = "text"
                            content_index = data.get("content_index", 0)
                            if "content" not in item:
                                item["content"] = []
                            else:
                                item["content"] = list(item["content"])
                            content_list = item["content"]

                            while len(content_list) <= content_index:
                                # Reasoning content parts default to text
                                content_list.append({"type": "text", "text": ""})

                            part = content_list[content_index].copy()
                            content_list[content_index] = part

                            target_val = part.get(key, "")
                            part[key] = deep_merge(target_val, delta)

                        elif delta_type in ["text", "output_text"]:
                            return new_output, None
                        else:
                            # Fallback just in case other deltas target reasoning?
                            pass

                    else:
                        # Fallback for other item types
                        if delta_type in ["text", "output_text"]:
                            key = "text"
                        else:
                            key = delta_type

                        current_val = item.get(key)
                        if current_val is None:
                            current_val = {} if isinstance(delta, dict) else ""
                        item[key] = deep_merge(current_val, delta)

            return new_output, None

    elif event_type == "response.output_item.done":
        item = data.get("item")
        output_index = data.get("output_index", len(current_output) - 1)

        new_output = list(current_output)
        previous_item = (
            current_output[output_index]
            if 0 <= output_index < len(current_output)
            else None
        )
        if item and 0 <= output_index < len(current_output):
            new_output[output_index] = _merge_output_item_timing(
                item, previous_item, complete=True
            )
        elif item:
            new_output.append(_merge_output_item_timing(item, complete=True))
        return new_output, {}

    elif event_type.startswith("response.") and event_type.endswith(".done"):
        # Delta Events: response.content_part.done, response.text.done, etc.
        parts = event_type.split(".")
        if len(parts) >= 3:
            type_name = parts[1]

            # 1. Handle specific Delta "done" signals
            if type_name == "content_part":
                # "Signaling that no further changes will occur to a content part"
                # If payloads contains the full part, we could update it.
                # Usually purely signaling in standard implementation, but we check payload.
                part = data.get("part")
                output_index = data.get("output_index", len(current_output) - 1)

                if part and current_output and 0 <= output_index < len(current_output):
                    new_output = list(current_output)
                    item = new_output[output_index].copy()
                    new_output[output_index] = item

                    if "content" in item:
                        item["content"] = list(item["content"])
                        content_index = data.get(
                            "content_index", len(item["content"]) - 1
                        )
                        if 0 <= content_index < len(item["content"]):
                            item["content"][content_index] = part
                            return new_output, {}
                return current_output, None

            elif type_name == "reasoning_summary_part":
                part = data.get("part")
                output_index = data.get("output_index", len(current_output) - 1)

                if part and current_output and 0 <= output_index < len(current_output):
                    new_output = list(current_output)
                    item = new_output[output_index].copy()
                    new_output[output_index] = item

                    if "summary" in item:
                        item["summary"] = list(item["summary"])
                        summary_index = data.get(
                            "summary_index", len(item["summary"]) - 1
                        )
                        if 0 <= summary_index < len(item["summary"]):
                            item["summary"][summary_index] = part
                            return new_output, {}
                return current_output, None

            # 2. Generic Field Done (text.done, audio.done)
            if type_name not in ["completed", "failed"]:
                output_index = data.get("output_index", len(current_output) - 1)
                if current_output and 0 <= output_index < len(current_output):

                    key = (
                        "text"
                        if type_name
                        in [
                            "text",
                            "output_text",
                            "reasoning_text",
                            "reasoning_summary_text",
                        ]
                        else type_name
                    )
                    if type_name == "function_call_arguments":
                        key = "arguments"

                    if key in data:
                        final_value = data[key]
                        new_output = list(current_output)
                        item = new_output[output_index].copy()
                        new_output[output_index] = item
                        item_type = item.get("type", "")

                        if type_name == "function_call_arguments":
                            if item_type == "function_call":
                                item["arguments"] = final_value
                        elif item_type == "message":
                            content_index = data.get("content_index", 0)
                            if "content" in item:
                                item["content"] = list(item["content"])
                                if len(item["content"]) > content_index:
                                    part = item["content"][content_index].copy()
                                    item["content"][content_index] = part
                                    part[key] = final_value
                        elif item_type == "reasoning":
                            item["status"] = "completed"
                        else:
                            item[key] = final_value

                        return new_output, {}

        return current_output, None

    elif event_type == "response.completed":
        # State Machine Event: Completed
        response_data = data.get("response", {})
        final_output = response_data.get("output")

        new_output = final_output if final_output else current_output

        previous_items_by_id = {
            item.get("id"): item
            for item in current_output
            if isinstance(item, dict) and item.get("id")
        }
        new_output = [
            _merge_output_item_timing(
                item,
                previous_items_by_id.get(item.get("id"))
                or (
                    current_output[index]
                    if index < len(current_output)
                    and current_output[index].get("type") == item.get("type")
                    else None
                ),
                complete=item.get("type") == "reasoning",
            )
            for index, item in enumerate(new_output)
        ]

        # Ensure reasoning items are marked as completed in the final output
        if new_output:
            for item in new_output:
                if (
                    item.get("type") == "reasoning"
                    and item.get("status") != "completed"
                ):
                    item["status"] = "completed"

        return new_output, {
            "usage": response_data.get("usage"),
            "done": True,
            **(
                {"provider_response_id": response_data.get("id")}
                if response_data.get("id")
                else {}
            ),
        }

    elif event_type == "response.in_progress":
        # State Machine Event: In Progress
        # We could extract metadata if needed, but for now just acknowledge iteration
        return current_output, None

    elif event_type == "response.failed":
        # State Machine Event: Failed
        error = data.get("response", {}).get("error", {})
        return current_output, {"error": error}

    else:
        return current_output, None


def get_source_context(
    sources: list, source_ids: dict = None, include_content: bool = True
) -> str:
    """
    Build <source> tag context string from citation sources.
    """
    context_string = ""
    if source_ids is None:
        source_ids = {}
    for source in sources:
        for doc, meta in zip(source.get("document", []), source.get("metadata", [])):
            source_id = (
                meta.get("source") or source.get("source", {}).get("id") or "N/A"
            )
            if source_id not in source_ids:
                source_ids[source_id] = len(source_ids) + 1
            src_name = source.get("source", {}).get("name")
            body = doc if include_content else ""
            context_string += (
                f'<source id="{source_ids[source_id]}"'
                + (f' name="{src_name}"' if src_name else "")
                + f">{body}</source>\n"
            )
    return context_string


def apply_source_context_to_messages(
    request: Request,
    messages: list,
    sources: list,
    user_message: str,
    include_content: bool = True,
    force_system_context: bool = False,
) -> list:
    """
    Build source context from citation sources and apply to messages.
    Uses RAG template to format context for model consumption.

    When include_content is False, emit <source> tags with id/name but no
    document body — useful when the content is already present elsewhere
    (e.g. in a tool result message) and only citation markers are needed.
    """
    if not sources or not user_message:
        return messages

    context = get_source_context(sources, include_content=include_content)

    context = context.strip()
    if not context:
        return messages

    context_query = "" if force_system_context else user_message
    use_system_context = force_system_context or RAG_SYSTEM_CONTEXT
    if use_system_context:
        return add_or_update_system_message(
            rag_template(request.app.state.config.RAG_TEMPLATE, context, context_query),
            messages,
            append=True,
        )
    else:
        return add_or_update_user_message(
            rag_template(request.app.state.config.RAG_TEMPLATE, context, context_query),
            messages,
            append=False,
        )


def process_tool_result(
    request,
    tool_function_name,
    tool_result,
    tool_type,
    direct_tool=False,
    metadata=None,
    user=None,
):
    tool_result_embeds = []
    EXTERNAL_TOOL_TYPES = ("external", "action", "terminal")

    if isinstance(tool_result, HTMLResponse):
        content_disposition = tool_result.headers.get("Content-Disposition", "")
        if "inline" in content_disposition:
            content = tool_result.body.decode("utf-8", "replace")
            tool_result_embeds.append(content)

            if 200 <= tool_result.status_code < 300:
                tool_result = {
                    "status": "success",
                    "code": "ui_component",
                    "message": f"{tool_function_name}: Embedded UI result is active and visible to the user.",
                }
            elif 400 <= tool_result.status_code < 500:
                tool_result = {
                    "status": "error",
                    "code": "ui_component",
                    "message": f"{tool_function_name}: Client error {tool_result.status_code} from embedded UI result.",
                }
            elif 500 <= tool_result.status_code < 600:
                tool_result = {
                    "status": "error",
                    "code": "ui_component",
                    "message": f"{tool_function_name}: Server error {tool_result.status_code} from embedded UI result.",
                }
            else:
                tool_result = {
                    "status": "error",
                    "code": "ui_component",
                    "message": f"{tool_function_name}: Unexpected status code {tool_result.status_code} from embedded UI result.",
                }
        else:
            tool_result = tool_result.body.decode("utf-8", "replace")

    elif (tool_type in EXTERNAL_TOOL_TYPES and isinstance(tool_result, tuple)) or (
        direct_tool and isinstance(tool_result, list) and len(tool_result) == 2
    ):
        tool_result, tool_response_headers = tool_result

        try:
            if not isinstance(tool_response_headers, dict):
                tool_response_headers = dict(tool_response_headers)
        except Exception as e:
            tool_response_headers = {}
            log.debug(e)

        if tool_response_headers and isinstance(tool_response_headers, dict):
            content_disposition = tool_response_headers.get(
                "Content-Disposition",
                tool_response_headers.get("content-disposition", ""),
            )

            if "inline" in content_disposition:
                content_type = tool_response_headers.get(
                    "Content-Type",
                    tool_response_headers.get("content-type", ""),
                )
                location = tool_response_headers.get(
                    "Location",
                    tool_response_headers.get("location", ""),
                )

                if "text/html" in content_type:
                    # Display as iframe embed
                    tool_result_embeds.append(tool_result)
                    tool_result = {
                        "status": "success",
                        "code": "ui_component",
                        "message": f"{tool_function_name}: Embedded UI result is active and visible to the user.",
                    }
                elif location:
                    tool_result_embeds.append(location)
                    tool_result = {
                        "status": "success",
                        "code": "ui_component",
                        "message": f"{tool_function_name}: Embedded UI result is active and visible to the user.",
                    }

    tool_result_files = []

    if isinstance(tool_result, list):
        if tool_type == "mcp":  # MCP
            tool_response = []
            for item in tool_result:
                if isinstance(item, dict):
                    if item.get("type") == "text":
                        text = item.get("text", "")
                        if isinstance(text, str):
                            try:
                                text = json.loads(text)
                            except json.JSONDecodeError:
                                pass
                        tool_response.append(text)
                    elif item.get("type") in ["image", "audio"]:
                        file_url = get_file_url_from_base64(
                            request,
                            f"data:{item.get('mimeType')};base64,{item.get('data', item.get('blob', ''))}",
                            {
                                "chat_id": metadata.get("chat_id", None),
                                "message_id": metadata.get("message_id", None),
                                "session_id": metadata.get("session_id", None),
                                "result": item,
                            },
                            user,
                        )

                        tool_result_files.append(
                            {
                                "type": item.get("type", "data"),
                                "url": file_url,
                            }
                        )
            tool_result = tool_response[0] if len(tool_response) == 1 else tool_response
        else:  # OpenAPI
            for item in tool_result:
                if isinstance(item, str) and item.startswith("data:"):
                    tool_result_files.append(
                        {
                            "type": "data",
                            "content": item,
                        }
                    )
                    tool_result.remove(item)

    if isinstance(tool_result, list):
        tool_result = {"results": tool_result}

    if isinstance(tool_result, dict) or isinstance(tool_result, list):
        tool_result = json.dumps(tool_result, indent=2, ensure_ascii=False)

    # Safety: ensure tool_result is always a string (or None) to prevent
    # downstream TypeError when concatenating (e.g. if an upstream callable
    # returned a tuple that was not unpacked by the branches above).
    if tool_result is not None and not isinstance(tool_result, str):
        if isinstance(tool_result, tuple):
            # execute_tool_server returns (data, headers); unpack the data part
            tool_result = (
                json.dumps(tool_result[0], indent=2, ensure_ascii=False)
                if len(tool_result) > 0
                else ""
            )
        else:
            tool_result = str(tool_result)

    return tool_result, tool_result_files, tool_result_embeds


async def terminal_event_handler(
    tool_function_name: str,
    tool_function_params: dict,
    tool_result,
    event_emitter,
):
    """Emit terminal:* events for Open Terminal tools.

    - display_file  → emits 'terminal:display_file' to open the file preview.
    - write_file / replace_file_content → emits 'terminal:write_file' to refresh.
    - run_command → emits 'terminal:run_command' with cwd to refresh if relevant.
    """
    if not event_emitter:
        return

    if tool_function_name == "display_file":
        path = tool_function_params.get("path", "")
        if not path:
            return
        # Only emit if the file actually exists
        parsed = tool_result
        if isinstance(parsed, str):
            try:
                parsed = json.loads(parsed)
            except (json.JSONDecodeError, TypeError):
                pass
        if isinstance(parsed, dict) and parsed.get("exists") is False:
            return

        await event_emitter(
            {
                "type": f"terminal:{tool_function_name}",
                "data": {"path": path},
            }
        )
    elif tool_function_name in ("write_file", "replace_file_content"):
        path = tool_function_params.get("path", "")
        if not path:
            return
        await event_emitter(
            {
                "type": f"terminal:{tool_function_name}",
                "data": {"path": path},
            }
        )
    elif tool_function_name == "run_command":
        await event_emitter(
            {
                "type": "terminal:run_command",
                "data": {},
            }
        )


async def chat_completion_tools_handler(
    request: Request, body: dict, extra_params: dict, user: UserModel, models, tools
) -> tuple[dict, dict]:
    async def get_content_from_response(response) -> Optional[str]:
        content = None
        if hasattr(response, "body_iterator"):
            async for chunk in response.body_iterator:
                data = json.loads(chunk.decode("utf-8", "replace"))
                content = data["choices"][0]["message"]["content"]

            # Cleanup any remaining background tasks if necessary
            if response.background is not None:
                await response.background()
        else:
            content = response["choices"][0]["message"]["content"]
        return content

    def get_tools_function_calling_payload(messages, task_model_id, content):
        user_message = get_last_user_message(messages)

        if user_message and messages and messages[-1]["role"] == "user":
            # Remove the last user message to avoid duplication
            messages = messages[:-1]

        recent_messages = messages[-4:] if len(messages) > 4 else messages
        chat_history = "\n".join(
            f"{message['role'].upper()}: \"\"\"{get_content_from_message(message)}\"\"\""
            for message in recent_messages
        )

        prompt = (
            f"History:\n{chat_history}\nQuery: {user_message}"
            if chat_history
            else f"Query: {user_message}"
        )

        return {
            "model": task_model_id,
            "messages": [
                {"role": "system", "content": content},
                {"role": "user", "content": prompt},
            ],
            "stream": False,
            "metadata": {"task": str(TASKS.FUNCTION_CALLING)},
        }

    event_caller = extra_params["__event_call__"]
    event_emitter = extra_params["__event_emitter__"]
    metadata = extra_params["__metadata__"]

    task_model_id = get_task_model_id(
        body["model"],
        request.app.state.config.TASK_MODEL,
        request.app.state.config.TASK_MODEL_EXTERNAL,
        models,
    )

    skip_files = False
    sources = []

    specs = [tool["spec"] for tool in tools.values()]
    tools_specs = json.dumps(specs, ensure_ascii=False)

    if request.app.state.config.TOOLS_FUNCTION_CALLING_PROMPT_TEMPLATE != "":
        template = request.app.state.config.TOOLS_FUNCTION_CALLING_PROMPT_TEMPLATE
    else:
        template = DEFAULT_TOOLS_FUNCTION_CALLING_PROMPT_TEMPLATE

    tools_function_calling_prompt = tools_function_calling_generation_template(
        template, tools_specs
    )
    payload = get_tools_function_calling_payload(
        body["messages"], task_model_id, tools_function_calling_prompt
    )

    try:
        response = await generate_chat_completion(request, form_data=payload, user=user)
        log.debug(f"{response=}")
        content = await get_content_from_response(response)
        log.debug(f"{content=}")

        if not content:
            return body, {}

        try:
            content = content[content.find("{") : content.rfind("}") + 1]
            if not content:
                raise Exception("No JSON object found in the response")

            result = json.loads(content)

            async def tool_call_handler(tool_call):
                nonlocal skip_files

                log.debug(f"{tool_call=}")

                tool_function_name = tool_call.get("name", None)
                if tool_function_name not in tools:
                    return body, {}

                tool_function_params = tool_call.get("parameters", {})

                tool = None
                tool_type = ""
                direct_tool = False

                try:
                    tool = tools[tool_function_name]
                    tool_type = tool.get("type", "")
                    direct_tool = tool.get("direct", False)

                    spec = tool.get("spec", {})
                    allowed_params = (
                        spec.get("parameters", {}).get("properties", {}).keys()
                    )
                    tool_function_params = {
                        k: v
                        for k, v in tool_function_params.items()
                        if k in allowed_params
                    }

                    if tool.get("direct", False):
                        tool_result = await event_caller(
                            {
                                "type": "execute:tool",
                                "data": {
                                    "id": str(uuid4()),
                                    "name": tool_function_name,
                                    "params": tool_function_params,
                                    "server": tool.get("server", {}),
                                    "session_id": metadata.get("session_id", None),
                                },
                            }
                        )
                    else:
                        tool_function = tool["callable"]
                        tool_result = await tool_function(**tool_function_params)

                except Exception as e:
                    tool_result = str(e)

                tool_result, tool_result_files, tool_result_embeds = (
                    process_tool_result(
                        request,
                        tool_function_name,
                        tool_result,
                        tool_type,
                        direct_tool,
                        metadata,
                        user,
                    )
                )

                if event_emitter:
                    await terminal_event_handler(
                        tool_function_name,
                        tool_function_params,
                        tool_result,
                        event_emitter,
                    )

                    if tool_result_files:
                        await event_emitter(
                            {
                                "type": "files",
                                "data": {
                                    "files": tool_result_files,
                                },
                            }
                        )

                    if tool_result_embeds:
                        await event_emitter(
                            {
                                "type": "embeds",
                                "data": {
                                    "embeds": tool_result_embeds,
                                },
                            }
                        )

                if tool_result:
                    tool = tools[tool_function_name]
                    tool_id = tool.get("tool_id", "")

                    tool_name = (
                        f"{tool_id}/{tool_function_name}"
                        if tool_id
                        else f"{tool_function_name}"
                    )

                    # Citation is enabled for this tool
                    sources.append(
                        {
                            "source": {
                                "name": (f"{tool_name}"),
                            },
                            "document": [str(tool_result)],
                            "metadata": [
                                {
                                    "source": (f"{tool_name}"),
                                    "parameters": tool_function_params,
                                }
                            ],
                            "tool_result": True,
                        }
                    )

                    if (
                        tools[tool_function_name]
                        .get("metadata", {})
                        .get("file_handler", False)
                    ):
                        skip_files = True

            # check if "tool_calls" in result
            if result.get("tool_calls"):
                for tool_call in result.get("tool_calls"):
                    await tool_call_handler(tool_call)
            else:
                await tool_call_handler(result)

        except Exception as e:
            log.debug(f"Error: {e}")
            content = None
    except Exception as e:
        log.debug(f"Error: {e}")
        content = None

    log.debug(f"tool_contexts: {len(sources)} sources")

    if skip_files and "files" in body.get("metadata", {}):
        del body["metadata"]["files"]

    return body, {"sources": sources}


def get_image_urls(delta_images, request, metadata, user) -> list[str]:
    if not isinstance(delta_images, list):
        return []

    image_urls = []
    for img in delta_images:
        if not isinstance(img, dict) or img.get("type") != "image_url":
            continue

        url = img.get("image_url", {}).get("url")
        if not url:
            continue

        local_url = None

        if url.startswith("data:image/"):
            local_url = get_image_url_from_base64(request, url, metadata, user)
        elif url.startswith("http://") or url.startswith("https://"):
            try:
                image_data, content_type = get_image_data(url)
                if image_data is not None and content_type:
                    _, local_url = upload_image(
                        request,
                        image_data,
                        content_type,
                        {
                            "chat_id": metadata.get("chat_id"),
                            "message_id": metadata.get("message_id"),
                        },
                        user,
                    )
            except Exception as e:
                log.warning(f"Failed to localize structured image {url[:100]}: {e}")

        image_urls.append(local_url or url)

    return image_urls


def add_file_context(messages: list, chat_id: str, user) -> list:
    """
    Add file URLs to messages for native function calling.
    """
    if not is_saved_chat_id(chat_id):
        return messages

    chat = Chats.get_chat_by_id_and_user_id(chat_id, user.id)
    if not chat:
        return messages

    history = chat.chat.get("history", {})
    stored_messages = get_message_list(
        history.get("messages", {}), history.get("currentId")
    )

    def format_file_tag(file):
        attrs = f'type="{file.get("type", "file")}" url="{file["url"]}"'
        if file.get("content_type"):
            attrs += f' content_type="{file["content_type"]}"'
        if file.get("name"):
            attrs += f' name="{file["name"]}"'
        return f"<file {attrs}/>"

    for message, stored_message in zip(messages, stored_messages):
        files_with_urls = [
            file
            for file in stored_message.get("files", [])
            if file.get("url") and not file.get("url").startswith("data:")
        ]
        if not files_with_urls:
            continue

        file_tags = [format_file_tag(file) for file in files_with_urls]
        file_context = (
            "<attached_files>\n" + "\n".join(file_tags) + "\n</attached_files>\n\n"
        )

        content = message.get("content", "")
        if isinstance(content, list):
            message["content"] = [{"type": "text", "text": file_context}] + content
        else:
            message["content"] = file_context + content

    return messages


def _full_context_source_from_item(item: dict, user: UserModel) -> Optional[dict]:
    item_type = item.get("type", "file")
    item_id = item.get("id")
    name = item.get("name") or item_id or item_type
    content = None
    metadata = {}

    if item_type == "chat" and item_id:
        chat = Chats.get_chat_by_id(item_id)
        if chat and (user.role == "admin" or chat.user_id == user.id):
            messages = get_message_list(
                chat.chat.get("history", {}).get("messages", {}),
                chat.chat.get("history", {}).get("currentId"),
            )
            content = "\n".join(
                f"#### {message.get('role', 'user').capitalize()}\n"
                f"{get_content_from_message(message)}"
                for message in messages
            )
            name = chat.title
            metadata = {"file_id": chat.id, "name": chat.title}
    else:
        embedded_file = item.get("file") if isinstance(item.get("file"), dict) else {}
        embedded_data = (
            embedded_file.get("data")
            if isinstance(embedded_file.get("data"), dict)
            else {}
        )
        content = embedded_data.get("content") or item.get("content")
        metadata = {
            **(
                embedded_file.get("meta")
                if isinstance(embedded_file.get("meta"), dict)
                else {}
            ),
            **(
                embedded_data.get("metadata")
                if isinstance(embedded_data.get("metadata"), dict)
                else {}
            ),
        }

        if not content and item_id:
            file = (
                Files.get_file_by_id(item_id)
                if user.role == "admin"
                else Files.get_file_by_id_and_user_id(item_id, user.id)
            )
            if file:
                content = (file.data or {}).get("content", "")
                name = file.filename
                metadata = {
                    **(file.meta or {}),
                    "file_id": file.id,
                    "name": file.filename,
                }

    if not content:
        return None

    source_id = metadata.get("source") or item_id or name
    return {
        "source": {"id": source_id, "name": name},
        "document": [str(content)],
        "metadata": [
            {
                **metadata,
                "source": source_id,
                "name": name,
            }
        ],
    }


async def chat_completion_files_handler(
    request: Request, body: dict, extra_params: dict, user: UserModel
) -> tuple[dict, dict[str, list]]:
    files = body.get("metadata", {}).get("files") or []
    body["metadata"]["files"] = files

    sources = [
        source
        for item in files
        if isinstance(item, dict)
        and (source := _full_context_source_from_item(item, user)) is not None
    ]

    event_emitter = extra_params["__event_emitter__"]
    if files:
        await event_emitter(
            {
                "type": "status",
                "data": {
                    "action": "sources_retrieved",
                    "count": len(sources),
                    "done": True,
                },
            }
        )

    return body, {"sources": sources}


def apply_params_to_form_data(form_data, model):
    params = form_data.pop("params", {})
    form_data = apply_model_params_to_body_openai(params, form_data)

    if "logit_bias" in form_data and form_data["logit_bias"] is not None:
        try:
            logit_bias = convert_logit_bias_input_to_json(form_data["logit_bias"])

            if logit_bias:
                form_data["logit_bias"] = json.loads(logit_bias)
        except Exception as e:
            log.exception(f"Error parsing logit_bias: {e}")

    return form_data


async def convert_url_images_to_base64(form_data):
    messages = form_data.get("messages", [])

    for message in messages:
        content = message.get("content")
        if not isinstance(content, list):
            continue

        new_content = []

        for item in content:
            if not isinstance(item, dict) or item.get("type") != "image_url":
                new_content.append(item)
                continue

            image_url = item.get("image_url", {}).get("url", "")
            if image_url.startswith("data:image/"):
                new_content.append(item)
                continue

            try:
                base64_data = await asyncio.to_thread(
                    get_image_base64_from_url, image_url
                )
                if base64_data:
                    new_content.append(
                        {
                            "type": "image_url",
                            "image_url": {"url": base64_data},
                        }
                    )
                else:
                    new_content.append(item)
            except Exception as e:
                log.debug(f"Error converting image URL to base64: {e}")
                new_content.append(item)

        message["content"] = new_content

    return form_data


def load_messages_from_db(chat_id: str, message_id: str) -> Optional[list[dict]]:
    """
    Load the message chain from DB up to message_id,
    keeping only LLM-relevant fields (role, content, output).
    """
    messages_map = Chats.get_messages_map_by_chat_id(chat_id)
    if not messages_map:
        return None

    db_messages = get_message_list(messages_map, message_id)
    if not db_messages:
        return None

    return [
        {
            k: v
            for k, v in msg.items()
            if k
            in (
                "id",
                "role",
                "content",
                "output",
                "files",
                "provider_response_id",
                "usage",
            )
        }
        for msg in db_messages
    ]


def process_messages_with_output(messages: list[dict]) -> list[dict]:
    """
    Process messages with OR-aligned output items for LLM consumption.

    For assistant messages with 'output' field, produces properly formatted
    OpenAI-style messages (tool_calls + tool results). Strips 'output' before LLM.
    """
    processed = []

    for message in messages:
        if message.get("role") == "assistant" and message.get("output"):
            # Use output items for clean OpenAI-format messages
            output_messages = convert_output_to_messages(message["output"], raw=True)
            if output_messages:
                provider_response_id = message.get("provider_response_id")
                if provider_response_id:
                    for output_message in output_messages:
                        if output_message.get("role") == "assistant":
                            output_message["provider_response_id"] = (
                                provider_response_id
                            )
                processed.extend(output_messages)
                continue

        # Strip 'output' field before adding (LLM shouldn't see it)
        clean_message = {k: v for k, v in message.items() if k != "output"}
        processed.append(clean_message)

    return processed


async def process_chat_payload(request, form_data, user, metadata, model):
    # Filter Inlet -> Chat Web Search -> Chat Image Generation -> Chat Code Interpreter
    # (Form Data Update) -> (Default) Chat Tools Function Calling -> Chat Files

    form_data = apply_params_to_form_data(form_data, model)
    if metadata.get("agent_run_id"):
        metadata.setdefault("params", {})["function_calling"] = "native"
    log.debug(f"form_data: {form_data}")

    # Load messages from DB when available — DB preserves structured 'output' items
    # which the frontend strips, causing tool calls to be merged into content.
    chat_id = metadata.get("chat_id")
    parent_message_id = metadata.get("parent_message_id")

    model_supports_vision = (
        model.get("info", {}).get("meta", {}).get("capabilities") or {}
    ).get("vision", True)

    if is_saved_chat_id(chat_id) and parent_message_id:
        db_messages = load_messages_from_db(chat_id, parent_message_id)
        if db_messages:
            system_message = get_system_message(form_data.get("messages", []))
            form_data["messages"] = (
                [system_message, *db_messages] if system_message else db_messages
            )

            # Inject image files into content as image_url parts (mirrors frontend logic)
            for message in form_data["messages"]:
                image_files = [
                    f
                    for f in message.get("files", [])
                    if f.get("type") == "image"
                    or (f.get("content_type") or "").startswith("image/")
                ]
                if (
                    model_supports_vision
                    and message.get("role") == "user"
                    and image_files
                ):
                    text_content = message.get("content", "")
                    if isinstance(text_content, str):
                        message["content"] = [
                            {"type": "text", "text": text_content},
                            *[
                                {
                                    "type": "image_url",
                                    "image_url": {"url": f["url"]},
                                }
                                for f in image_files
                                if f.get("url")
                            ],
                        ]
                # Strip files field — it's been incorporated into content
                message.pop("files", None)

    if metadata.get("agent_run_id"):
        form_data, _ = await maybe_compact_agent_context(
            request,
            form_data,
            user,
            metadata,
            model,
        )

    # Process messages with OR-aligned output items for clean LLM messages
    form_data["messages"] = process_messages_with_output(form_data.get("messages", []))

    system_message = get_system_message(form_data.get("messages", []))
    if system_message:  # Chat Controls/User Settings
        try:
            form_data = apply_system_prompt_to_body(
                system_message.get("content"), form_data, metadata, user, replace=True
            )  # Required to handle system prompt variables
        except Exception:
            pass

    form_data = await convert_url_images_to_base64(form_data)

    event_emitter = get_event_emitter(metadata)
    event_caller = get_event_call(metadata)

    extra_params = {
        "__event_emitter__": event_emitter,
        "__event_call__": event_caller,
        "__user__": user.model_dump() if isinstance(user, UserModel) else {},
        "__metadata__": metadata,
        "__oauth_token__": await get_system_oauth_token(request, user),
        "__request__": request,
        "__model__": model,
        "__chat_id__": metadata.get("chat_id"),
        "__message_id__": metadata.get("message_id"),
    }
    # Initialize events to store additional event to be sent to the client
    # Initialize contexts and citation
    if getattr(request.state, "direct", False) and hasattr(request.state, "model"):
        models = {
            request.state.model["id"]: request.state.model,
        }
    else:
        models = request.app.state.MODELS

    task_model_id = get_task_model_id(
        form_data["model"],
        request.app.state.config.TASK_MODEL,
        request.app.state.config.TASK_MODEL_EXTERNAL,
        models,
    )

    events = []
    sources = []

    # Folder "Project" handling
    # Check if the request has chat_id and is inside of a folder
    # Uses lightweight column query — only fetches folder_id, not the full chat JSON blob
    chat_id = metadata.get("chat_id", None)
    if is_saved_chat_id(chat_id) and user:
        folder_id = Chats.get_chat_folder_id(chat_id, user.id)
        if folder_id:
            folder = Folders.get_folder_by_id_and_user_id(folder_id, user.id)

            if folder and folder.data:
                if "system_prompt" in folder.data:
                    form_data = apply_system_prompt_to_body(
                        folder.data["system_prompt"], form_data, metadata, user
                    )
                if "files" in folder.data:
                    if metadata.get("params", {}).get("function_calling") != "native":
                        form_data["files"] = [
                            *folder.data["files"],
                            *form_data.get("files", []),
                        ]
                    else:
                        # Native FC: skip RAG injection, builtin tools
                        # will read folder knowledge from metadata.
                        metadata["folder_knowledge"] = folder.data["files"]

    variables = form_data.pop("variables", None)

    try:
        filter_ids = get_sorted_filter_ids(
            request, model, metadata.get("filter_ids", [])
        )
        filter_functions = Functions.get_functions_by_ids(filter_ids)

        form_data, flags = await process_filter_functions(
            request=request,
            filter_functions=filter_functions,
            filter_type="inlet",
            form_data=form_data,
            extra_params=extra_params,
        )
    except Exception as e:
        raise Exception(f"{e}")

    features = form_data.pop("features", None) or {}
    extra_params["__features__"] = features
    model_api_type = get_model_api_type(model)
    native_provider_tools = model_api_type in {"responses", "anthropic", "gemini"}
    payload_tools = form_data.get("tools", None)
    if features:
        if "web_search" in features and features["web_search"]:
            if native_provider_tools:
                append_native_web_search_tool(form_data)

        if "code_interpreter" in features and features["code_interpreter"]:
            engine = getattr(
                request.app.state.config, "CODE_INTERPRETER_ENGINE", "pyodide"
            )

            # Skip XML-tag prompt injection when native FC is enabled —
            # execute_code will be injected as a builtin tool instead
            if metadata.get("params", {}).get("function_calling") != "native":
                prompt = (
                    request.app.state.config.CODE_INTERPRETER_PROMPT_TEMPLATE
                    if request.app.state.config.CODE_INTERPRETER_PROMPT_TEMPLATE != ""
                    else DEFAULT_CODE_INTERPRETER_PROMPT
                )

                # Append filesystem awareness only for pyodide engine
                if engine != "jupyter":
                    prompt += CODE_INTERPRETER_PYODIDE_PROMPT

                form_data["messages"] = add_or_update_user_message(
                    prompt,
                    form_data["messages"],
                )
            else:
                # Native FC: tool docstring can't be dynamic, so inject
                # filesystem context into messages for pyodide engine
                if engine != "jupyter":
                    form_data["messages"] = add_or_update_user_message(
                        CODE_INTERPRETER_PYODIDE_PROMPT,
                        form_data["messages"],
                    )

    tool_ids = form_data.pop("tool_ids", None)
    terminal_id = form_data.pop("terminal_id", None)
    files = form_data.pop("files", None)

    # Skills
    user_skill_ids = set(form_data.pop("skill_ids", None) or [])
    model_skill_ids = set(model.get("info", {}).get("meta", {}).get("skillIds", []))

    auto_skills = bool(metadata.get("agent_run_id") and AGENT_AUTO_SKILLS)
    all_skill_ids = user_skill_ids | model_skill_ids
    available_skills = []
    if all_skill_ids or auto_skills:
        from open_webui.models.skills import Skills as SkillsModel

        accessible_skills = [
            skill
            for skill in SkillsModel.get_skills_by_user_id(user.id, "read")
            if skill.is_active
        ]
        accessible_skill_ids = {skill.id for skill in accessible_skills}
        if auto_skills:
            all_skill_ids |= accessible_skill_ids
        available_skills = [
            skill for skill in accessible_skills if skill.id in all_skill_ids
        ]

        skill_descriptions = ""
        for skill in available_skills:
            if skill.id in user_skill_ids:
                # User-selected: inject full content
                form_data["messages"] = add_or_update_system_message(
                    f'<skill name="{skill.name}">\n{skill.content}\n</skill>',
                    form_data["messages"],
                    append=True,
                )
            else:
                # Model-attached: name+description only
                skill_descriptions += f"<skill>\n<name>{skill.name}</name>\n<description>{skill.description or ''}</description>\n</skill>\n"

        if skill_descriptions:
            form_data["messages"] = add_or_update_system_message(
                f"<available_skills>\n{skill_descriptions}</available_skills>",
                form_data["messages"],
                append=True,
            )
        metadata["agent_skill_ids"] = [skill.id for skill in available_skills]

    if metadata.get("agent_run_id") and AGENT_AUTO_SELECT_TERMINAL and not terminal_id:
        connections = request.app.state.config.TERMINAL_SERVER_CONNECTIONS or []
        user_group_ids = {group.id for group in Groups.get_groups_by_member_id(user.id)}
        preferred = AGENT_DEFAULT_TERMINAL_ID or None
        accessible_terminals = [
            connection
            for connection in connections
            if connection.get("enabled", True)
            and (connection.get("config") or {}).get("agent_policy_enabled")
            and has_connection_access(user, connection, user_group_ids)
        ]
        terminal = (
            next(
                (
                    connection
                    for connection in accessible_terminals
                    if connection.get("id") == preferred
                ),
                None,
            )
            if preferred
            else None
        )
        if terminal is None:
            terminal = next(iter(accessible_terminals), None)
        if terminal:
            terminal_id = terminal.get("id")

    prompt = get_last_user_message(form_data["messages"])
    # TODO: re-enable URL extraction from prompt
    # urls = []
    # if prompt and len(prompt or "") < 500 and (not files or len(files) == 0):
    #     urls = extract_urls(prompt)

    if files:
        if not files:
            files = []

        for file_item in files:
            if file_item.get("type", "file") == "folder":
                # Get folder files
                folder_id = file_item.get("id", None)
                if folder_id:
                    folder = Folders.get_folder_by_id_and_user_id(folder_id, user.id)
                    if folder and folder.data and "files" in folder.data:
                        files = [f for f in files if f.get("id", None) != folder_id]
                        files = [*files, *folder.data["files"]]

        # files = [*files, *[{"type": "url", "url": url, "name": url} for url in urls]]
        # Remove duplicate files based on their content
        files = list({json.dumps(f, sort_keys=True): f for f in files}.values())

    metadata = {
        **metadata,
        "tool_ids": tool_ids,
        "terminal_id": terminal_id,
        "files": files,
        "features": features,
    }
    form_data["metadata"] = metadata

    is_image_model = (
        model.get("info", {}).get("meta", {}).get("capabilities") or {}
    ).get("is_image_model", False)

    # Server side tools
    tool_ids = metadata.get("tool_ids", None)
    # Client side tools
    direct_tool_servers = metadata.get("tool_servers", None)

    log.debug(f"{tool_ids=}")
    log.debug(f"{direct_tool_servers=}")

    tools_dict = {}

    mcp_clients = {}
    mcp_tools_dict = {}

    if not payload_tools or native_provider_tools:

        if tool_ids:
            for tool_id in tool_ids:
                if tool_id.startswith("server:mcp:"):
                    retry_provider_call = None
                    try:
                        server_id = tool_id[len("server:mcp:") :]

                        mcp_server_connection = None
                        for (
                            server_connection
                        ) in request.app.state.config.TOOL_SERVER_CONNECTIONS:
                            if (
                                server_connection.get("type", "") == "mcp"
                                and server_connection.get("info", {}).get("id")
                                == server_id
                            ):
                                mcp_server_connection = server_connection
                                break

                        if not mcp_server_connection:
                            log.error(f"MCP server with id {server_id} not found")
                            continue

                        # Check access control for MCP server
                        if not has_connection_access(user, mcp_server_connection):
                            log.warning(
                                f"Access denied to MCP server {server_id} for user {user.id}"
                            )
                            continue

                        auth_type = mcp_server_connection.get("auth_type", "")
                        headers = {}
                        if auth_type == "bearer":
                            headers["Authorization"] = (
                                f"Bearer {mcp_server_connection.get('key', '')}"
                            )
                        elif auth_type == "none":
                            # No authentication
                            pass
                        elif auth_type == "session":
                            headers["Authorization"] = (
                                f"Bearer {request.state.token.credentials}"
                            )
                        elif auth_type == "system_oauth":
                            oauth_token = extra_params.get("__oauth_token__", None)
                            if oauth_token:
                                headers["Authorization"] = (
                                    f"Bearer {oauth_token.get('access_token', '')}"
                                )
                        elif auth_type == "oauth_2.1":
                            try:
                                splits = server_id.split(":")
                                server_id = splits[-1] if len(splits) > 1 else server_id

                                oauth_token = await request.app.state.oauth_client_manager.get_oauth_token(
                                    user.id, f"mcp:{server_id}"
                                )

                                if oauth_token:
                                    headers["Authorization"] = (
                                        f"Bearer {oauth_token.get('access_token', '')}"
                                    )
                            except Exception as e:
                                log.error(f"Error getting OAuth token: {e}")
                                oauth_token = None

                        connection_headers = mcp_server_connection.get("headers", None)
                        if connection_headers and isinstance(connection_headers, dict):
                            for key, value in connection_headers.items():
                                headers[key] = value

                        # Add user info headers if enabled
                        if ENABLE_FORWARD_USER_INFO_HEADERS and user:
                            headers = include_user_info_headers(headers, user)
                            if metadata and metadata.get("chat_id"):
                                headers[FORWARD_SESSION_INFO_HEADER_CHAT_ID] = (
                                    metadata.get("chat_id")
                                )
                            if metadata and metadata.get("message_id"):
                                headers[FORWARD_SESSION_INFO_HEADER_MESSAGE_ID] = (
                                    metadata.get("message_id")
                                )

                        mcp_clients[server_id] = MCPClient()
                        await mcp_clients[server_id].connect(
                            url=mcp_server_connection.get("url", ""),
                            headers=headers if headers else None,
                        )

                        function_name_filter_list = mcp_server_connection.get(
                            "config", {}
                        ).get("function_name_filter_list", "")

                        if isinstance(function_name_filter_list, str):
                            function_name_filter_list = function_name_filter_list.split(
                                ","
                            )

                        tool_specs = await mcp_clients[server_id].list_tool_specs()
                        for tool_spec in tool_specs:

                            def make_tool_function(client, function_name):
                                async def tool_function(**kwargs):
                                    return await client.call_tool(
                                        function_name,
                                        function_args=kwargs,
                                    )

                                return tool_function

                            if function_name_filter_list:
                                if not is_string_allowed(
                                    tool_spec["name"], function_name_filter_list
                                ):
                                    # Skip this function
                                    continue

                            tool_function = make_tool_function(
                                mcp_clients[server_id], tool_spec["name"]
                            )

                            mcp_tools_dict[f"{server_id}_{tool_spec['name']}"] = {
                                "spec": {
                                    **tool_spec,
                                    "name": f"{server_id}_{tool_spec['name']}",
                                },
                                "callable": tool_function,
                                "type": "mcp",
                                "client": mcp_clients[server_id],
                                "direct": False,
                            }
                    except Exception as e:
                        log.debug(e)
                        if event_emitter:
                            await event_emitter(
                                {
                                    "type": "chat:message:error",
                                    "data": {
                                        "error": {
                                            "content": f"Failed to connect to MCP server '{server_id}'"
                                        }
                                    },
                                }
                            )
                        continue

            tools_dict = await get_tools(
                request,
                tool_ids,
                user,
                {
                    **extra_params,
                    "__model__": models[task_model_id],
                    "__messages__": form_data["messages"],
                    "__files__": metadata.get("files", []),
                },
            )

            if mcp_tools_dict:
                tools_dict = {**tools_dict, **mcp_tools_dict}

        # Resolve terminal tools if terminal_id is set (outside tool_ids check
        # so system terminals work even when no other tools are selected)
        if terminal_id:
            try:
                terminal_tools = await get_terminal_tools(
                    request,
                    terminal_id,
                    user,
                    extra_params,
                )
                if terminal_tools:
                    tools_dict = {**tools_dict, **terminal_tools}
            except Exception as e:
                log.exception(e)

        if direct_tool_servers:
            for tool_server in direct_tool_servers:
                tool_specs = tool_server.pop("specs", [])

                for tool in tool_specs:
                    tools_dict[tool["name"]] = {
                        "spec": tool,
                        "direct": True,
                        "server": tool_server,
                    }

        if mcp_clients:
            metadata["mcp_clients"] = mcp_clients

        # Inject builtin tools for native function calling based on enabled features and model capability
        # Check if builtin_tools capability is enabled for this model (defaults to True if not specified)
        builtin_tools_enabled = (
            model.get("info", {}).get("meta", {}).get("capabilities") or {}
        ).get("builtin_tools", True)
        if (
            metadata.get("params", {}).get("function_calling") == "native"
            and builtin_tools_enabled
            and not is_image_model
        ):
            chat_id = metadata.get("chat_id")
            form_data["messages"] = add_file_context(
                form_data.get("messages", []), chat_id, user
            )
            builtin_tools = get_builtin_tools(
                request,
                {
                    **extra_params,
                    "__event_emitter__": event_emitter,
                    "__skill_ids__": [
                        s.id for s in available_skills if s.id not in user_skill_ids
                    ],
                },
                (
                    {**features, "web_search": False}
                    if native_provider_tools
                    else features
                ),
                model,
            )
            for name, tool_dict in builtin_tools.items():
                if name not in tools_dict:
                    tools_dict[name] = tool_dict

        if tools_dict:
            if metadata.get("params", {}).get("function_calling") == "native":
                metadata["tools"] = tools_dict
                existing_tools = (
                    form_data["tools"]
                    if isinstance(form_data.get("tools"), list)
                    else []
                )
                form_data["tools"] = existing_tools + [
                    {"type": "function", "function": tool.get("spec", {})}
                    for tool in tools_dict.values()
                ]
            else:
                try:
                    form_data, flags = await chat_completion_tools_handler(
                        request, form_data, extra_params, user, models, tools_dict
                    )
                    sources.extend(flags.get("sources", []))
                except Exception as e:
                    log.exception(e)

    file_context_enabled = (
        model.get("info", {}).get("meta", {}).get("capabilities") or {}
    ).get("file_context", True) and not is_image_model

    if file_context_enabled:
        try:
            form_data, flags = await chat_completion_files_handler(
                request, form_data, extra_params, user
            )
            sources.extend(flags.get("sources", []))
        except Exception as e:
            log.exception(e)

    # Save the pre-RAG message state so the native tool call loop can
    # restore to the true original (before file-source injection) rather
    # than a snapshot that already has the RAG template baked in.
    system_message = get_system_message(form_data["messages"])
    metadata["system_prompt"] = (
        get_content_from_message(system_message) if system_message else None
    )
    metadata["user_prompt"] = get_last_user_message(form_data["messages"])
    # If context is not empty, insert it into the messages
    # Stage 1: Truncate sources to fit context budget before injection
    source_breakdown = None
    if sources and prompt:
        model_id_for_budget = form_data.get("model", "")
        sources, source_breakdown = truncate_sources(
            model_id_for_budget,
            form_data["messages"],
            sources,
            files=(form_data.get("metadata") or {}).get("files"),
            model_meta=_model_meta_dict(model),
        )

    # Save the (already truncated) sources so the native tool call retry
    # loop reuses the budget-safe version, not the original full content.
    metadata["sources"] = sources[:] if sources else []

    if sources and prompt:
        form_data["messages"] = apply_source_context_to_messages(
            request,
            form_data["messages"],
            sources,
            prompt,
            force_system_context=model_api_type in {"responses", "anthropic", "gemini"},
        )

    # Notify user if Stage 1 truncated or dropped any sources
    # (independent of Stage 2 — even if messages fit, files may have been silently cut)
    source_truncated_srcs = []
    if source_breakdown and source_breakdown.get("sources"):
        source_truncated_srcs = [
            s
            for s in source_breakdown["sources"]
            if s["status"] in ("truncated", "dropped")
        ]
    if source_truncated_srcs and event_emitter:
        await event_emitter(
            {
                "type": "status",
                "data": {
                    "action": "source_truncated",
                    "sources": [
                        {
                            "name": s.get("name", "unknown"),
                            "status": s["status"],
                            "kept_tokens": s.get("kept_tokens", 0),
                            "original_tokens": s.get("original_tokens", 0),
                        }
                        for s in source_truncated_srcs
                    ],
                    "done": True,
                },
            }
        )

    # Image model: system + user(prev images + text + user images)
    if is_image_model and form_data.get("messages"):
        messages = form_data["messages"]
        new_messages = []

        for msg in messages:
            if msg.get("role") == "system":
                new_messages.append(msg)
                break

        assistant_images = []
        for msg in reversed(messages):
            if msg.get("role") == "assistant":
                assistant_content = msg.get("content", "")
                if isinstance(assistant_content, str):
                    for img_match in re.finditer(
                        r"!\[.*?\]\(/api/v1/files/([^/]+)/content\)", assistant_content
                    ):
                        base64_data = get_image_base64_from_url(img_match.group(1))
                        if base64_data:
                            assistant_images.append(
                                {"type": "image_url", "image_url": {"url": base64_data}}
                            )
                break

        user_text = ""
        user_images = []
        for msg in reversed(messages):
            if msg.get("role") == "user":
                content = msg.get("content", "")
                if isinstance(content, str):
                    user_text = content
                elif isinstance(content, list):
                    for part in content:
                        if part.get("type") == "text":
                            user_text = part.get("text", "")
                        elif part.get("type") == "image_url":
                            user_images.append(part)
                break

        user_content = [
            *assistant_images,
            {"type": "text", "text": user_text},
            *user_images,
        ]
        new_messages.append({"role": "user", "content": user_content})

        original_count = len(messages)
        form_data["messages"] = new_messages
        log.info(
            "Image model: trimmed %d -> %d messages, %d prev images, %d user images",
            original_count,
            len(new_messages),
            len(assistant_images),
            len(user_images),
        )

    # Stage 2: Verify final messages fit within model context window
    model_id_for_budget = form_data.get("model", "")
    budget_result = verify_and_trim_messages(
        model_id_for_budget,
        form_data["messages"],
        files=(form_data.get("metadata") or {}).get("files"),
        model_meta=_model_meta_dict(model),
    )
    if budget_result["truncated"]:
        form_data["messages"] = budget_result["messages"]
        if event_emitter:
            await event_emitter(
                {
                    "type": "status",
                    "data": {
                        "action": "context_truncated",
                        "max_context": budget_result["max_context"],
                        "estimated_tokens": budget_result["estimated_tokens"],
                        "done": True,
                    },
                }
            )
    metadata["context_budget"] = {
        "max_context": budget_result["max_context"],
        "recommended_context": budget_result["recommended_context"],
        "estimated_tokens": budget_result["estimated_tokens"],
        "source_breakdown": source_breakdown,
    }

    # If there are citations, add them to the data_items
    sources = [
        source
        for source in sources
        if source.get("source", {}).get("name", "")
        or source.get("source", {}).get("id", "")
    ]

    if len(sources) > 0:
        events.append({"sources": sources})

    return form_data, metadata, events


def get_event_emitter_and_caller(metadata):
    event_emitter = None
    event_caller = None
    if (
        "session_id" in metadata
        and metadata["session_id"]
        and "chat_id" in metadata
        and metadata["chat_id"]
        and "message_id" in metadata
        and metadata["message_id"]
    ):
        event_emitter = get_event_emitter(metadata)
        event_caller = get_event_call(metadata)
    return event_emitter, event_caller


def build_chat_response_context(
    request, form_data, user, model, metadata, tasks, events
):
    event_emitter, event_caller = get_event_emitter_and_caller(metadata)
    return {
        "request": request,
        "form_data": form_data,
        "user": user,
        "model": model,
        "metadata": metadata,
        "tasks": tasks,
        "events": events,
        "event_emitter": event_emitter,
        "event_caller": event_caller,
        "is_image_model": (
            model.get("info", {}).get("meta", {}).get("capabilities") or {}
        ).get("is_image_model", False),
    }


def get_response_data(response):
    if isinstance(response, list) and len(response) == 1:
        # If the response is a single-item list, unwrap it #17213
        response = response[0]

    if isinstance(response, JSONResponse):
        if isinstance(response.body, bytes):
            try:
                response_data = json.loads(response.body.decode("utf-8", "replace"))
            except json.JSONDecodeError:
                response_data = {"error": {"detail": "Invalid JSON response"}}
        else:
            response_data = response
    elif isinstance(response, dict):
        response_data = response
    else:
        response_data = None

    return response, response_data


async def maybe_retry_agent_context_overflow(
    request,
    failure,
    form_data: dict,
    user,
    metadata: dict,
    model: dict,
    provider_call,
    *,
    purpose: str = "chat",
):
    """Compact and retry one provider call after an explicit context rejection."""
    provider_call_id = (
        str(provider_call[0]) if provider_call and provider_call[0] is not None else ""
    )
    retried_calls = metadata.get("_agent_context_overflow_retry_calls")
    if not isinstance(retried_calls, list):
        retried_calls = []
        metadata["_agent_context_overflow_retry_calls"] = retried_calls
    if (
        not metadata.get("agent_run_id")
        or not provider_call_id
        or provider_call_id in retried_calls
        or not is_context_overflow_error(failure)
    ):
        return None

    retry_form_data = {
        **form_data,
        "messages": copy.deepcopy(form_data.get("messages") or []),
    }
    try:
        retry_form_data, compaction = await maybe_compact_agent_context(
            request,
            retry_form_data,
            user,
            metadata,
            model,
            force=True,
        )
    except Exception as error:
        log.warning("Forced agent context compaction failed: %s", error)
        return None
    if not compaction or compaction.get("status") != "completed":
        return None

    retried_calls.append(provider_call_id)
    if len(retried_calls) > 128:
        del retried_calls[:-128]

    if provider_call:
        record_provider_failed(
            metadata,
            provider_call_id=provider_call[0],
            turn=provider_call[1],
            step=provider_call[2],
            error=context_overflow_error_message(failure),
            retryable=True,
        )

    retry_provider_call = next_provider_step(
        metadata,
        purpose=f"{purpose}-context-retry",
        request_payload=retry_form_data,
    )
    metadata["_agent_pending_provider_call"] = retry_provider_call
    try:
        response = await generate_chat_completion(
            request,
            retry_form_data,
            user,
            bypass_system_prompt=True,
        )
    except Exception as error:
        metadata.pop("_agent_pending_provider_call", None)
        record_provider_failed(
            metadata,
            provider_call_id=retry_provider_call[0],
            turn=retry_provider_call[1],
            step=retry_provider_call[2],
            error=str(error),
        )
        raise

    return response, retry_form_data, retry_provider_call


def merge_events_into_response(response_data, events):
    if events and isinstance(events, list):
        extra_response = {}
        for event in events:
            if isinstance(event, dict):
                extra_response.update(event)
            else:
                extra_response[event] = True

        return {
            **extra_response,
            **response_data,
        }
    return response_data


def build_response_object(response, response_data):
    if isinstance(response, dict):
        return response_data
    if isinstance(response, JSONResponse):
        return JSONResponse(
            content=response_data,
            headers=response.headers,
            status_code=response.status_code,
        )
    return response


async def get_system_oauth_token(request, user):
    oauth_token = None
    try:
        oauth_session_id = getattr(
            request.state, "oauth_session_id", None
        ) or request.cookies.get("oauth_session_id", None)
        if oauth_session_id:
            oauth_token = await request.app.state.oauth_manager.get_oauth_token(
                user.id,
                oauth_session_id,
            )
    except Exception as e:
        log.error(f"Error getting OAuth token: {e}")
    return oauth_token


async def background_tasks_handler(ctx):
    request = ctx["request"]
    form_data = ctx["form_data"]
    user = ctx["user"]
    metadata = ctx["metadata"]
    tasks = ctx["tasks"]
    event_emitter = ctx["event_emitter"]

    message = None
    messages = []

    if is_saved_chat_id(metadata.get("chat_id")):
        messages_map = Chats.get_messages_map_by_chat_id(metadata["chat_id"])
        message = messages_map.get(metadata["message_id"]) if messages_map else None

        message_list = get_message_list(messages_map, metadata["message_id"])

        # Remove details tags and files from the messages.
        # as get_message_list creates a new list, it does not affect
        # the original messages outside of this handler

        messages = []
        for message in message_list:
            content = message.get("content", "")
            if isinstance(content, list):
                for item in content:
                    if item.get("type") == "text":
                        content = item["text"]
                        break

            if isinstance(content, str):
                content = re.sub(
                    r"<details\b[^>]*>.*?<\/details>|!\[.*?\]\(.*?\)",
                    "",
                    content,
                    flags=re.S | re.I,
                ).strip()

            messages.append(
                {
                    **message,
                    "role": message.get(
                        "role", "assistant"
                    ),  # Safe fallback for missing role
                    "content": content,
                }
            )
    else:
        # Local temp chat, get the model and message from the form_data
        message = get_last_user_message_item(form_data.get("messages", []))
        messages = form_data.get("messages", [])
        if message:
            message["model"] = form_data.get("model")

    if message and "model" in message:
        if tasks and messages:
            if is_saved_chat_id(
                metadata.get("chat_id")
            ):  # Only update titles for saved chats
                if TASKS.TITLE_GENERATION in tasks:
                    user_message = get_last_user_message(messages)
                    if user_message and len(user_message) > 100:
                        user_message = user_message[:100] + "..."

                    title = None
                    if tasks[TASKS.TITLE_GENERATION]:
                        res = await generate_title(
                            request,
                            {
                                "model": message["model"],
                                "messages": messages,
                                "chat_id": metadata["chat_id"],
                            },
                            user,
                        )

                        if res and isinstance(res, dict):
                            if len(res.get("choices", [])) == 1:
                                response_message = res.get("choices", [])[0].get(
                                    "message", {}
                                )

                                title_string = (
                                    response_message.get("content")
                                    or response_message.get(
                                        "reasoning_content",
                                    )
                                    or message.get("content", user_message)
                                )
                            else:
                                title_string = ""

                            title_string = title_string[
                                title_string.find("{") : title_string.rfind("}") + 1
                            ]

                            try:
                                title = json.loads(title_string).get(
                                    "title", user_message
                                )
                            except Exception as e:
                                title = ""

                            if not title:
                                title = messages[0].get("content", user_message)

                            Chats.update_chat_title_by_id(metadata["chat_id"], title)

                            await event_emitter(
                                {
                                    "type": "chat:title",
                                    "data": title,
                                }
                            )

                    if title == None and len(messages) == 2:
                        title = messages[0].get("content", user_message)

                        Chats.update_chat_title_by_id(metadata["chat_id"], title)

                        await event_emitter(
                            {
                                "type": "chat:title",
                                "data": message.get("content", user_message),
                            }
                        )


def _stored_agent_job_result(job) -> Optional[tuple[Any, list, list, Optional[str]]]:
    if job is None or job.finished_at is None:
        return None
    stored = job.result if isinstance(job.result, dict) else {"output": job.result}
    output = stored.get("output")
    files = stored.get("files") if isinstance(stored.get("files"), list) else []
    embeds = stored.get("embeds") if isinstance(stored.get("embeds"), list) else []
    error = None
    if job.status != "completed":
        if isinstance(job.error, dict):
            error = str(job.error.get("message") or job.error.get("code") or job.error)
        elif job.error:
            error = str(job.error)
        else:
            error = f"Tool job ended with status {job.status}"
        if output is None:
            output = error
    return output, files, embeds, error


class ProviderStreamError(RuntimeError):
    def __init__(self, failure: Any, *, retry_safe: bool = False):
        self.failure = failure
        self.retry_safe = retry_safe
        super().__init__(context_overflow_error_message(failure))


def _inspect_provider_stream_event(
    data: dict, *, has_provider_output: bool
) -> tuple[bool, bool]:
    choices = data.get("choices") or []
    event_has_output = bool(choices or data.get("output"))
    failure = data.get("error")
    if failure or data.get("type") in {
        "error",
        "response.failed",
        "response.incomplete",
    }:
        failure = failure or data
        raise ProviderStreamError(
            failure,
            retry_safe=(
                not has_provider_output
                and not event_has_output
                and is_context_overflow_error({"error": failure})
            ),
        )

    completed = bool(
        data.get("done") is True
        or data.get("type") in {"response.completed", "message_stop"}
        or any(
            isinstance(choice, dict) and choice.get("finish_reason") is not None
            for choice in choices
        )
    )
    return completed, has_provider_output or event_has_output


def _require_agent_stream_completion(metadata: dict, saw_completion: bool) -> None:
    if metadata.get("agent_run_id") and not saw_completion:
        raise ProviderStreamError("Provider stream ended before a completion marker")


async def execute_native_tool_calls(
    request,
    form_data: dict,
    user,
    metadata: dict,
    event_emitter,
    event_caller,
    response_tool_calls: list[dict],
) -> list[dict]:
    tools = metadata.get("tools", {})
    results = []

    for call_index, tool_call in enumerate(response_tool_calls):
        tool_call_id = str(tool_call.get("id") or "")
        tool_function_name = str((tool_call.get("function") or {}).get("name") or "")
        tool_args = (tool_call.get("function") or {}).get("arguments", "{}")
        if not isinstance(tool_args, str):
            tool_args = json.dumps(tool_args, ensure_ascii=False)
        agent_call_id = stable_tool_call_id(
            metadata,
            name=tool_function_name,
            call_id=tool_call_id,
            arguments=tool_args,
            call_index=call_index,
        )
        if not tool_call_id:
            tool_call["id"] = agent_call_id
            tool_call_id = agent_call_id
        candidate_tool = tools.get(tool_function_name) or {}
        agent_job = record_tool_call(
            metadata,
            name=tool_function_name,
            call_id=agent_call_id,
            arguments=tool_args,
            tool_type=candidate_tool.get("type"),
            call_index=call_index,
        )

        stored_result = _stored_agent_job_result(agent_job)
        if stored_result is not None:
            tool_result, tool_result_files, tool_result_embeds, _ = stored_result
            results.append(
                {
                    "tool_call_id": tool_call_id,
                    "content": "" if tool_result is None else str(tool_result),
                    **({"files": tool_result_files} if tool_result_files else {}),
                    **({"embeds": tool_result_embeds} if tool_result_embeds else {}),
                }
            )
            continue

        tool_function_params = {}
        if tool_args.strip():
            try:
                tool_function_params = ast.literal_eval(tool_args)
            except Exception:
                try:
                    tool_function_params = json.loads(tool_args)
                except Exception:
                    parse_error = (
                        "Error: Tool call arguments could not be parsed. The model "
                        f"generated malformed or incomplete JSON for `{tool_function_name}`. "
                        "Please try again."
                    )
                    results.append(
                        {"tool_call_id": tool_call_id, "content": parse_error}
                    )
                    record_tool_result(
                        metadata,
                        name=tool_function_name,
                        call_id=agent_call_id,
                        result=parse_error,
                        job=agent_job,
                        error=parse_error,
                        call_index=call_index,
                    )
                    continue
        if not isinstance(tool_function_params, dict):
            tool_function_params = {}

        tool_call.setdefault("function", {})["arguments"] = json.dumps(
            tool_function_params, ensure_ascii=False
        )
        tool_result = None
        tool_type = None
        direct_tool = False
        tool_error = None

        if tool_function_name in tools:
            tool = tools[tool_function_name]
            spec = tool.get("spec", {})
            tool_type = tool.get("type", "")
            direct_tool = tool.get("direct", False)
            try:
                allowed_params = (
                    (spec.get("parameters") or {}).get("properties") or {}
                ).keys()
                tool_function_params = {
                    key: value
                    for key, value in tool_function_params.items()
                    if key in allowed_params
                }
                if direct_tool:
                    tool_result = await event_caller(
                        {
                            "type": "execute:tool",
                            "data": {
                                "id": str(uuid4()),
                                "name": tool_function_name,
                                "params": tool_function_params,
                                "server": tool.get("server", {}),
                                "session_id": metadata.get("session_id"),
                            },
                        }
                    )
                else:
                    tool_function = get_updated_tool_function(
                        function=tool["callable"],
                        extra_params={
                            "__messages__": form_data.get("messages", []),
                            "__files__": metadata.get("files", []),
                        },
                    )
                    tool_result = await tool_function(**tool_function_params)
            except Exception as error:
                tool_result = str(error)
                tool_error = str(error)
        else:
            tool_error = f"Tool `{tool_function_name}` is unavailable"
            tool_result = tool_error

        tool_result, tool_result_files, tool_result_embeds = process_tool_result(
            request,
            tool_function_name,
            tool_result,
            tool_type,
            direct_tool,
            metadata,
            user,
        )
        await terminal_event_handler(
            tool_function_name,
            tool_function_params,
            tool_result,
            event_emitter,
        )
        record_tool_result(
            metadata,
            name=tool_function_name,
            call_id=agent_call_id,
            result=tool_result,
            job=agent_job,
            error=tool_error,
            files=tool_result_files,
            embeds=tool_result_embeds,
            call_index=call_index,
        )
        results.append(
            {
                "tool_call_id": tool_call_id,
                "content": "" if tool_result is None else str(tool_result),
                **({"files": tool_result_files} if tool_result_files else {}),
                **({"embeds": tool_result_embeds} if tool_result_embeds else {}),
            }
        )

    return results


def response_output_items(
    response_data: dict, metadata: Optional[dict] = None
) -> tuple[list[dict], str, list[dict]]:
    choices = response_data.get("choices") or []
    message = choices[0].get("message", {}) if choices else {}
    content = message.get("content") or ""
    tool_calls = message.get("tool_calls") or []
    if metadata and metadata.get("agent_run_id"):
        for call_index, tool_call in enumerate(tool_calls):
            if not isinstance(tool_call, dict):
                continue
            function = tool_call.get("function") or {}
            call_id = stable_tool_call_id(
                metadata,
                name=str(function.get("name") or ""),
                call_id=str(tool_call.get("id") or ""),
                arguments=function.get("arguments", "{}"),
                call_index=call_index,
            )
            tool_call["id"] = call_id
    replay = normalize_anthropic_replay(message.get(ANTHROPIC_REPLAY_FIELD))
    output = copy.deepcopy(response_data.get("output") or [])

    if not output:
        reasoning_content = message.get("reasoning_content")
        if reasoning_content:
            output.append(
                {
                    "type": "reasoning",
                    "id": output_id("r"),
                    "status": "completed",
                    "start_tag": "<think>",
                    "end_tag": "</think>",
                    "attributes": {"type": "reasoning_content"},
                    "content": [
                        {"type": "output_text", "text": str(reasoning_content)}
                    ],
                    "summary": None,
                }
            )
        replay_item = anthropic_replay_output_item(replay)
        if replay_item is not None:
            output.append(replay_item)
        if content:
            output.append(
                {
                    "type": "message",
                    "id": output_id("msg"),
                    "status": "completed",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": content}],
                }
            )
        for tool_call in tool_calls:
            if not isinstance(tool_call, dict):
                continue
            function = tool_call.get("function") or {}
            arguments = function.get("arguments", "{}")
            if not isinstance(arguments, str):
                arguments = json.dumps(arguments, ensure_ascii=False)
            call_id = str(tool_call.get("id") or "")
            output.append(
                {
                    "type": "function_call",
                    "id": call_id or output_id("fc"),
                    "call_id": call_id,
                    "name": str(function.get("name") or ""),
                    "arguments": arguments,
                    "status": "completed",
                }
            )
    elif replay and not anthropic_replays_from_output(output):
        replay_item = anthropic_replay_output_item(replay)
        if replay_item is not None:
            output.append(replay_item)

    provider_response_id = response_data.get(
        "provider_response_id"
    ) or response_data.get("id")
    if provider_response_id:
        for item in reversed(output):
            if item.get("type") in {"message", "function_call"}:
                item["provider_response_id"] = str(provider_response_id)
                break
    strip_anthropic_private_fields([message])
    return output, str(content), [call for call in tool_calls if isinstance(call, dict)]


def append_tool_results(
    output: list[dict], response_tool_calls: list[dict], results: list[dict]
) -> None:
    for tool_call in response_tool_calls:
        call_id = str(tool_call.get("id") or "")
        for item in output:
            if item.get("type") == "function_call" and item.get("call_id") == call_id:
                item["status"] = "completed"
                item["arguments"] = (tool_call.get("function") or {}).get(
                    "arguments", "{}"
                )
                break
    for result in results:
        output.append(
            {
                "type": "function_call_output",
                "id": output_id("fco"),
                "call_id": result.get("tool_call_id", ""),
                "output": [{"type": "input_text", "text": result.get("content", "")}],
                "status": "completed",
                **({"files": result.get("files")} if result.get("files") else {}),
                **({"embeds": result.get("embeds")} if result.get("embeds") else {}),
            }
        )


async def complete_non_streaming_tool_calls(
    response,
    response_data: dict,
    ctx: dict,
) -> tuple[Any, dict]:
    request = ctx["request"]
    form_data = ctx["form_data"]
    user = ctx["user"]
    model = ctx["model"]
    metadata = ctx["metadata"]
    event_emitter = ctx["event_emitter"]
    event_caller = ctx["event_caller"]
    model_id = form_data.get("model")

    output, _, response_tool_calls = response_output_items(response_data, metadata)
    usage = normalize_usage(response_data.get("usage") or {})
    retries = 0
    while response_tool_calls and retries < CHAT_RESPONSE_MAX_TOOL_CALL_RETRIES:
        retries += 1
        results = await execute_native_tool_calls(
            request,
            form_data,
            user,
            metadata,
            event_emitter,
            event_caller,
            response_tool_calls,
        )
        append_tool_results(output, response_tool_calls, results)
        if event_emitter:
            await event_emitter(
                {
                    "type": "chat:completion",
                    "data": {
                        "content": serialize_output(output),
                        "output": output,
                    },
                }
            )

        new_form_data = {
            **form_data,
            "model": model_id,
            "stream": False,
            "messages": [
                *form_data.get("messages", []),
                *convert_output_to_messages(output, raw=True),
            ],
        }
        retry_budget = verify_and_trim_messages(
            model_id,
            new_form_data["messages"],
            files=(new_form_data.get("metadata") or {}).get("files"),
            model_meta=_model_meta_dict(model),
        )
        if retry_budget["truncated"]:
            new_form_data["messages"] = retry_budget["messages"]

        provider_call = (
            next_provider_step(
                metadata,
                purpose="tool-followup",
                request_payload=new_form_data,
                resume_state={"output": copy.deepcopy(output)},
            )
            if metadata.get("agent_run_id")
            else None
        )
        try:
            next_response = await generate_chat_completion(
                request,
                new_form_data,
                user,
                bypass_system_prompt=True,
            )
        except Exception as provider_error:
            retried = await maybe_retry_agent_context_overflow(
                request,
                provider_error,
                new_form_data,
                user,
                metadata,
                model,
                provider_call,
                purpose="tool-followup",
            )
            if retried is None:
                if provider_call:
                    record_provider_failed(
                        metadata,
                        provider_call_id=provider_call[0],
                        turn=provider_call[1],
                        step=provider_call[2],
                        error=str(provider_error),
                    )
                raise
            next_response, new_form_data, provider_call = retried

        if isinstance(next_response, StreamingResponse):
            error = RuntimeError("Non-streaming tool follow-up returned a stream")
            if provider_call:
                record_provider_failed(
                    metadata,
                    provider_call_id=provider_call[0],
                    turn=provider_call[1],
                    step=provider_call[2],
                    error=str(error),
                )
            raise error

        next_response, next_data = get_response_data(next_response)
        if next_data is None or next_data.get("error"):
            error = (
                next_data.get("error")
                if next_data
                else "Provider returned an unsupported response"
            )
            retried = await maybe_retry_agent_context_overflow(
                request,
                next_response if next_data is None else next_data,
                new_form_data,
                user,
                metadata,
                model,
                provider_call,
                purpose="tool-followup",
            )
            if retried is not None:
                next_response, new_form_data, provider_call = retried
                next_response, next_data = get_response_data(next_response)
            if next_data is None or next_data.get("error"):
                if provider_call:
                    record_provider_failed(
                        metadata,
                        provider_call_id=provider_call[0],
                        turn=provider_call[1],
                        step=provider_call[2],
                        error=error,
                    )
                raise RuntimeError(str(error))

        metadata.pop("_agent_pending_provider_call", None)
        next_usage = normalize_usage(next_data.get("usage") or {})
        usage = merge_usage(usage, next_usage)
        next_provider_response_id = next_data.get(
            "provider_response_id"
        ) or next_data.get("id")
        next_output, _, response_tool_calls = response_output_items(next_data, metadata)
        output.extend(next_output)
        if provider_call:
            record_provider_completed(
                metadata,
                provider_call_id=provider_call[0],
                turn=provider_call[1],
                step=provider_call[2],
                usage=next_usage,
                replay_state={
                    "form_data": new_form_data,
                    "output": copy.deepcopy(output),
                    "tool_calls": copy.deepcopy(response_tool_calls),
                },
                provider_response_id=(
                    str(next_provider_response_id)
                    if next_provider_response_id is not None
                    else None
                ),
            )
        response = next_response
        response_data = next_data

    if response_tool_calls:
        raise RuntimeError("Agent tool-call retry limit was reached")

    response_data["output"] = output
    response_data["usage"] = usage
    return response, response_data


async def non_streaming_chat_response_handler(response, ctx):
    request = ctx["request"]

    user = ctx["user"]
    metadata = ctx["metadata"]
    events = ctx["events"]

    event_emitter = ctx["event_emitter"]

    provider_call = metadata.pop("_agent_pending_provider_call", None)
    replaying_provider = bool(metadata.pop("_agent_replaying_provider", False))
    if metadata.get("agent_run_id") and not provider_call and not replaying_provider:
        provider_call = next_provider_step(
            metadata, purpose="chat", request_payload=ctx["form_data"]
        )

    response, response_data = get_response_data(response)
    if response_data is None:
        if provider_call:
            record_provider_failed(
                metadata,
                provider_call_id=provider_call[0],
                turn=provider_call[1],
                step=provider_call[2],
                error="Provider returned an unsupported response",
            )
        if metadata.get("agent_run_id"):
            raise RuntimeError("Provider returned an unsupported response")
        return response

    resume_prior_output = metadata.pop("_agent_resume_prior_output", None)
    if isinstance(resume_prior_output, list) and not response_data.get("error"):
        current_output, _, _ = response_output_items(response_data, metadata)
        response_data["output"] = [
            *copy.deepcopy(resume_prior_output),
            *current_output,
        ]

    response_error = response_data.get("error")
    call_provider_usage = normalize_usage(response_data.get("usage", {}) or {})
    provider_usage = call_provider_usage
    provider_response_id = response_data.get(
        "provider_response_id"
    ) or response_data.get("id")
    if provider_call:
        if response_error:
            record_provider_failed(
                metadata,
                provider_call_id=provider_call[0],
                turn=provider_call[1],
                step=provider_call[2],
                error=response_error,
            )
        else:
            cumulative_usage = record_provider_completed(
                metadata,
                provider_call_id=provider_call[0],
                turn=provider_call[1],
                step=provider_call[2],
                usage=call_provider_usage,
                replay_state=response_data,
                provider_response_id=(
                    str(provider_response_id)
                    if provider_response_id is not None
                    else None
                ),
            )
            if cumulative_usage is not None:
                provider_usage = cumulative_usage
                response_data["usage"] = cumulative_usage
    elif metadata.get("agent_run_id") and replaying_provider:
        provider_usage = normalize_usage(
            metadata.get("_agent_cumulative_usage") or call_provider_usage
        )
        response_data["usage"] = provider_usage

    initial_choices = response_data.get("choices") or []
    initial_message = initial_choices[0].get("message", {}) if initial_choices else {}
    if not response_error and initial_message.get("tool_calls"):
        response, response_data = await complete_non_streaming_tool_calls(
            response, response_data, ctx
        )
        response_error = response_data.get("error")
        provider_usage = normalize_usage(response_data.get("usage", {}) or {})
        provider_response_id = response_data.get(
            "provider_response_id"
        ) or response_data.get("id")

    chat_id = metadata.get("chat_id") or ""
    save_to_chat = is_saved_chat_id(chat_id)

    if response_error and metadata.get("agent_run_id") and not event_emitter:
        raise RuntimeError(str(response_error))

    if event_emitter:
        try:
            if "error" in response_data:
                error = response_data.get("error")

                if isinstance(error, dict):
                    error = error.get("detail", error)
                else:
                    error = str(error)

                if save_to_chat:
                    Chats.upsert_message_to_chat_by_id_and_message_id(
                        metadata["chat_id"],
                        metadata["message_id"],
                        {
                            "error": {"content": error},
                        },
                    )
                if isinstance(error, str) or isinstance(error, dict):
                    await event_emitter(
                        {
                            "type": "chat:message:error",
                            "data": {"error": {"content": error}},
                        }
                    )

            if "selected_model_id" in response_data and save_to_chat:
                Chats.upsert_message_to_chat_by_id_and_message_id(
                    metadata["chat_id"],
                    metadata["message_id"],
                    {
                        "selectedModelId": response_data["selected_model_id"],
                    },
                )

            choices = response_data.get("choices", [])
            response_output = response_data.get("output")
            response_message = choices[0].get("message", {}) if choices else {}
            content = response_message.get("content", "")
            anthropic_replay = normalize_anthropic_replay(
                response_message.get(ANTHROPIC_REPLAY_FIELD)
            )
            response_tool_calls = response_message.get("tool_calls") or []
            strip_anthropic_private_fields([response_message])

            if choices or response_output:
                if (
                    content
                    or response_output
                    or response_tool_calls
                    or anthropic_replay
                ):
                    await event_emitter(
                        {
                            "type": "chat:completion",
                            "data": response_data,
                        }
                    )

                    title = (
                        Chats.get_chat_title_by_id(metadata["chat_id"])
                        if save_to_chat
                        else ""
                    )

                    # Use output from backend if provided (OR-compliant backends),
                    # otherwise generate from response content
                    if not response_output:
                        response_output = []
                        reasoning_content = response_message.get("reasoning_content")
                        if reasoning_content:
                            response_output.append(
                                {
                                    "type": "reasoning",
                                    "id": output_id("r"),
                                    "status": "completed",
                                    "start_tag": "<think>",
                                    "end_tag": "</think>",
                                    "attributes": {"type": "reasoning_content"},
                                    "content": [
                                        {
                                            "type": "output_text",
                                            "text": str(reasoning_content),
                                        }
                                    ],
                                    "summary": None,
                                }
                            )
                        replay_item = anthropic_replay_output_item(anthropic_replay)
                        if replay_item is not None:
                            response_output.append(replay_item)
                        if content:
                            response_output.append(
                                {
                                    "type": "message",
                                    "id": output_id("msg"),
                                    "status": "completed",
                                    "role": "assistant",
                                    "content": [
                                        {"type": "output_text", "text": content}
                                    ],
                                }
                            )
                        for tool_call in response_tool_calls:
                            if not isinstance(tool_call, dict):
                                continue
                            function = tool_call.get("function") or {}
                            arguments = function.get("arguments", "{}")
                            if not isinstance(arguments, str):
                                arguments = json.dumps(arguments, ensure_ascii=False)
                            call_id = str(tool_call.get("id") or "")
                            response_output.append(
                                {
                                    "type": "function_call",
                                    "id": call_id or output_id("fc"),
                                    "call_id": call_id,
                                    "name": str(function.get("name") or ""),
                                    "arguments": arguments,
                                    "status": "completed",
                                }
                            )
                    elif anthropic_replay and not anthropic_replays_from_output(
                        response_output
                    ):
                        replay_item = anthropic_replay_output_item(anthropic_replay)
                        if replay_item is not None:
                            response_output.append(replay_item)

                    response_output_changed = process_assistant_output_images(
                        request,
                        response_output,
                        metadata,
                        user,
                        localize_external=(
                            ctx["is_image_model"]
                            or ENABLE_CHAT_RESPONSE_EXTERNAL_IMAGE_LOCALIZATION
                        ),
                        add_download_links=True,
                    )
                    if response_output_changed or not content:
                        content = serialize_output(response_output)

                    await event_emitter(
                        {
                            "type": "chat:completion",
                            "data": {
                                "done": True,
                                "content": content,
                                "output": response_output,
                                "title": title,
                            },
                        }
                    )

                    # Save message in the database
                    usage = provider_usage

                    record_assistant_completed(
                        metadata,
                        output=response_output,
                        content=content,
                        usage=usage,
                        replay_state={
                            "response": response_data,
                            "anthropic_replays": anthropic_replays_from_output(
                                response_output
                            ),
                        },
                        provider_response_id=(
                            str(provider_response_id)
                            if provider_response_id is not None
                            else None
                        ),
                    )

                    if save_to_chat:
                        Chats.upsert_message_to_chat_by_id_and_message_id(
                            metadata["chat_id"],
                            metadata["message_id"],
                            {
                                "done": True,
                                "role": "assistant",
                                "content": content,
                                "output": response_output,
                                **(
                                    {"provider_response_id": provider_response_id}
                                    if provider_response_id
                                    else {}
                                ),
                                **({"usage": usage} if usage else {}),
                            },
                        )

                    # Send a webhook notification if the user is not active
                    if save_to_chat and not Users.is_user_active(user.id):
                        webhook_url = Users.get_user_webhook_url_by_id(user.id)
                        if webhook_url:
                            await post_webhook(
                                request.app.state.WEBUI_NAME,
                                webhook_url,
                                f"{title} - {request.app.state.config.WEBUI_URL}/c/{metadata['chat_id']}\n\n{content}",
                                {
                                    "action": "chat",
                                    "message": content,
                                    "title": title,
                                    "url": f"{request.app.state.config.WEBUI_URL}/c/{metadata['chat_id']}",
                                },
                            )

                    await background_tasks_handler(ctx)

            response = build_response_object(
                response, merge_events_into_response(response_data, events)
            )
        except Exception as e:
            log.debug(f"Error occurred while processing request: {e}")
            if metadata.get("agent_run_id"):
                raise

        if response_error and metadata.get("agent_run_id"):
            raise RuntimeError(str(response_error))

        return response

    if isinstance(response, dict):
        response = merge_events_into_response(response_data, events)

    return response


async def streaming_chat_response_handler(response, ctx):
    request = ctx["request"]

    form_data = ctx["form_data"]

    user = ctx["user"]
    model = ctx["model"]

    metadata = ctx["metadata"]
    resume_prior_output = metadata.pop("_agent_resume_prior_output", None)
    events = ctx["events"]

    event_emitter = ctx["event_emitter"]
    event_caller = ctx["event_caller"]
    chat_id = metadata.get("chat_id") or ""
    save_to_chat = is_saved_chat_id(chat_id)

    extra_params = {
        "__event_emitter__": event_emitter,
        "__event_call__": event_caller,
        "__user__": user.model_dump() if isinstance(user, UserModel) else {},
        "__metadata__": metadata,
        "__oauth_token__": await get_system_oauth_token(request, user),
        "__request__": request,
        "__model__": model,
    }

    filter_functions = [
        Functions.get_function_by_id(filter_id)
        for filter_id in get_sorted_filter_ids(
            request, model, metadata.get("filter_ids", [])
        )
    ]

    # Standard streaming response handler
    if event_emitter and event_caller:
        task_id = str(uuid4())  # Create a unique task ID.
        model_id = form_data.get("model", "")

        # Handle as a background task
        async def response_handler(response, events):
            def tag_output_handler(content_type, tags, output):
                """
                Detect special tags (reasoning, solution, code_interpreter) in streaming
                content and create corresponding OR-aligned output items directly.
                Operates on output items instead of content_blocks.

                Uses the text from the output items themselves for tag detection,
                eliminating state divergence between accumulated content and items.
                """
                end_flag = False

                def extract_attributes(tag_content):
                    """Extract attributes from a tag if they exist."""
                    attributes = {}
                    if not tag_content:
                        return attributes
                    matches = re.findall(r'(\w+)\s*=\s*"([^"]+)"', tag_content)
                    for key, value in matches:
                        attributes[key] = value
                    return attributes

                def get_last_text(out):
                    """Get text from last message item, or empty string."""
                    if out and out[-1].get("type") == "message":
                        parts = out[-1].get("content", [])
                        if parts and parts[-1].get("type") == "output_text":
                            return parts[-1].get("text", "")
                    return ""

                def set_last_text(out, text):
                    """Set text on last message item's output_text."""
                    if out and out[-1].get("type") == "message":
                        parts = out[-1].get("content", [])
                        if parts and parts[-1].get("type") == "output_text":
                            parts[-1]["text"] = text

                # Map content_type to output item type
                output_type_map = {
                    "reasoning": "reasoning",
                    "solution": "message",  # solution tags just produce text
                    "code_interpreter": "open_webui:code_interpreter",
                }
                output_item_type = output_type_map.get(content_type, content_type)

                last_type = output[-1].get("type", "") if output else ""

                if last_type == "message":
                    # Use the output item's own text for tag detection
                    item_text = get_last_text(output)
                    for start_tag, end_tag in tags:

                        start_tag_pattern = rf"{re.escape(start_tag)}"
                        if start_tag.startswith("<") and start_tag.endswith(">"):
                            start_tag_pattern = (
                                rf"<{re.escape(start_tag[1:-1])}(\s.*?)?>"
                            )

                        match = re.search(start_tag_pattern, item_text)
                        if match:
                            try:
                                attr_content = match.group(1) if match.group(1) else ""
                            except Exception:
                                attr_content = ""

                            attributes = extract_attributes(attr_content)

                            before_tag = item_text[: match.start()]
                            after_tag = item_text[match.end() :]

                            # Keep only text before the tag in the message
                            set_last_text(output, before_tag)

                            if not before_tag.strip():
                                # Remove empty message item
                                if output and output[-1].get("type") == "message":
                                    output.pop()

                            # Append the new output item
                            if output_item_type == "reasoning":
                                output.append(
                                    {
                                        "type": "reasoning",
                                        "id": output_id("r"),
                                        "status": "in_progress",
                                        "start_tag": start_tag,
                                        "end_tag": end_tag,
                                        "attributes": attributes,
                                        "content": [],
                                        "summary": None,
                                        "started_at": time.time(),
                                    }
                                )
                            elif output_item_type == "open_webui:code_interpreter":
                                output.append(
                                    {
                                        "type": "open_webui:code_interpreter",
                                        "id": output_id("ci"),
                                        "status": "in_progress",
                                        "start_tag": start_tag,
                                        "end_tag": end_tag,
                                        "attributes": attributes,
                                        "lang": attributes.get("lang", "python"),
                                        "code": "",
                                        "output": None,
                                        "started_at": time.time(),
                                    }
                                )
                            else:
                                # solution or other text-producing tag
                                output.append(
                                    {
                                        "type": "message",
                                        "id": output_id("msg"),
                                        "status": "in_progress",
                                        "role": "assistant",
                                        "content": [
                                            {"type": "output_text", "text": ""}
                                        ],
                                        "_tag_type": content_type,
                                        "start_tag": start_tag,
                                        "end_tag": end_tag,
                                        "attributes": attributes,
                                        "started_at": time.time(),
                                    }
                                )

                            if after_tag:
                                # Set the after_tag content on the new item
                                if output_item_type == "reasoning":
                                    output[-1]["content"] = [
                                        {"type": "output_text", "text": after_tag}
                                    ]
                                elif output_item_type == "open_webui:code_interpreter":
                                    output[-1]["code"] = after_tag
                                else:
                                    set_last_text(output, after_tag)

                                _, recursive_end = tag_output_handler(
                                    content_type, tags, output
                                )
                                if recursive_end:
                                    end_flag = True

                            break

                elif (
                    (last_type == "reasoning" and content_type == "reasoning")
                    or (
                        last_type == "open_webui:code_interpreter"
                        and content_type == "code_interpreter"
                    )
                    or (
                        last_type == "message"
                        and output[-1].get("_tag_type") == content_type
                    )
                ):
                    item = output[-1]
                    start_tag = item.get("start_tag", "")
                    end_tag = item.get("end_tag", "")

                    end_tag_pattern = rf"{re.escape(end_tag)}"

                    # Get the block content from the item itself
                    if last_type == "reasoning":
                        parts = item.get("content", [])
                        block_content = ""
                        if parts and parts[-1].get("type") == "output_text":
                            block_content = parts[-1].get("text", "")
                    elif last_type == "open_webui:code_interpreter":
                        block_content = item.get("code", "")
                    else:
                        block_content = get_last_text(output)

                    if re.search(end_tag_pattern, block_content):
                        end_flag = True

                        # Strip start and end tags from content
                        start_tag_pattern = rf"{re.escape(start_tag)}"
                        if start_tag.startswith("<") and start_tag.endswith(">"):
                            start_tag_pattern = (
                                rf"<{re.escape(start_tag[1:-1])}(\s.*?)?>"
                            )
                        block_content = re.sub(
                            start_tag_pattern, "", block_content
                        ).strip()

                        end_tag_regex = re.compile(end_tag_pattern, re.DOTALL)
                        split_content = end_tag_regex.split(block_content, maxsplit=1)

                        block_content = (
                            split_content[0].strip() if split_content else ""
                        )
                        leftover_content = (
                            split_content[1].strip() if len(split_content) > 1 else ""
                        )

                        if block_content:
                            # Update the item with final content
                            if last_type == "reasoning":
                                item["content"] = [
                                    {"type": "output_text", "text": block_content}
                                ]
                                _complete_output_timing(item)
                                item["status"] = "completed"
                            elif last_type == "open_webui:code_interpreter":
                                item["code"] = block_content
                                _complete_output_timing(item)
                            else:
                                set_last_text(output, block_content)
                                item["ended_at"] = time.time()

                            # Reset by appending a new message item for leftover
                            output.append(
                                {
                                    "type": "message",
                                    "id": output_id("msg"),
                                    "status": "in_progress",
                                    "role": "assistant",
                                    "content": [
                                        {
                                            "type": "output_text",
                                            "text": leftover_content,
                                        }
                                    ],
                                }
                            )
                        else:
                            # Remove the block if content is empty
                            output.pop()
                            output.append(
                                {
                                    "type": "message",
                                    "id": output_id("msg"),
                                    "status": "in_progress",
                                    "role": "assistant",
                                    "content": [
                                        {
                                            "type": "output_text",
                                            "text": leftover_content,
                                        }
                                    ],
                                }
                            )

                return output, end_flag

            message = (
                Chats.get_message_by_id_and_message_id(
                    metadata["chat_id"], metadata["message_id"]
                )
                if save_to_chat
                else None
            )

            tool_calls = []

            last_assistant_message = None
            try:
                if form_data["messages"][-1]["role"] == "assistant":
                    last_assistant_message = get_last_assistant_message(
                        form_data["messages"]
                    )
            except Exception as e:
                pass

            initial_content = (
                message.get("content", "")
                if message
                else last_assistant_message if last_assistant_message else ""
            )
            content_parts = [initial_content] if initial_content else []

            # Initialize output: use existing from message if continuing, else create new
            existing_output = message.get("output") if message else None
            if not existing_output and isinstance(resume_prior_output, list):
                existing_output = copy.deepcopy(resume_prior_output)
            if existing_output:
                output = existing_output
            else:
                # Only create an initial message item if there is content to initialize with
                if initial_content:
                    output = [
                        {
                            "type": "message",
                            "id": output_id("msg"),
                            "status": "in_progress",
                            "role": "assistant",
                            "content": [
                                {"type": "output_text", "text": initial_content}
                            ],
                        }
                    ]
                else:
                    output = []

            usage = (
                normalize_usage(metadata.get("_agent_cumulative_usage") or {})
                if metadata.get("agent_run_id")
                else None
            )
            provider_response_id = None
            response_started_at = time.perf_counter()
            response_first_token_at = None

            def mark_response_first_token():
                nonlocal response_first_token_at
                if response_first_token_at is None:
                    response_first_token_at = time.perf_counter()

            reasoning_tags_param = metadata.get("params", {}).get("reasoning_tags")
            DETECT_REASONING_TAGS = reasoning_tags_param is not False
            DETECT_CODE_INTERPRETER = metadata.get("features", {}).get(
                "code_interpreter", False
            )

            reasoning_tags = []
            if DETECT_REASONING_TAGS:
                if (
                    isinstance(reasoning_tags_param, list)
                    and len(reasoning_tags_param) == 2
                ):
                    reasoning_tags = [
                        (reasoning_tags_param[0], reasoning_tags_param[1])
                    ]
                else:
                    reasoning_tags = DEFAULT_REASONING_TAGS

            try:
                for event in events:
                    await event_emitter(
                        {
                            "type": "chat:completion",
                            "data": event,
                        }
                    )

                    # Save message in the database
                    if save_to_chat:
                        Chats.upsert_message_to_chat_by_id_and_message_id(
                            metadata["chat_id"],
                            metadata["message_id"],
                            {
                                **event,
                            },
                        )

                async def stream_body_handler(response, form_data, provider_call=None):
                    nonlocal content_parts
                    nonlocal usage
                    nonlocal output
                    nonlocal provider_response_id

                    response_tool_calls = []
                    call_usage = None
                    call_provider_response_id = None
                    call_anthropic_replay = None
                    call_replay_output_index = None
                    saw_stream_completion = False
                    call_has_provider_output = False

                    delta_count = 0
                    delta_chunk_size = max(
                        CHAT_RESPONSE_STREAM_DELTA_CHUNK_SIZE,
                        int(
                            metadata.get("params", {}).get("stream_delta_chunk_size")
                            or 1
                        ),
                    )
                    last_delta_data = None

                    async def flush_pending_delta_data(threshold: int = 0):
                        nonlocal delta_count
                        nonlocal last_delta_data

                        if delta_count >= threshold and last_delta_data:
                            await event_emitter(
                                {
                                    "type": "chat:completion",
                                    "data": last_delta_data,
                                }
                            )
                            delta_count = 0
                            last_delta_data = None

                    async for line in response.body_iterator:
                        line = (
                            line.decode("utf-8", "replace")
                            if isinstance(line, bytes)
                            else line
                        )
                        data = line

                        # Skip empty lines
                        if not data.strip():
                            continue

                        # "data:" is the prefix for each event
                        if not data.startswith("data:"):
                            continue

                        # Remove the prefix
                        data = data[len("data:") :].strip()
                        if data == "[DONE]":
                            saw_stream_completion = True
                            continue

                        try:
                            data = json.loads(data)

                            event_completed, call_has_provider_output = (
                                _inspect_provider_stream_event(
                                    data,
                                    has_provider_output=call_has_provider_output,
                                )
                            )
                            saw_stream_completion = (
                                saw_stream_completion or event_completed
                            )

                            if data.get("provider_response_id") is not None:
                                call_provider_response_id = str(
                                    data["provider_response_id"]
                                )
                            elif data.get("id") is not None:
                                call_provider_response_id = str(data["id"])

                            data, _ = await process_filter_functions(
                                request=request,
                                filter_functions=filter_functions,
                                filter_type="stream",
                                form_data=data,
                                extra_params={"__body__": form_data, **extra_params},
                            )

                            if data:
                                if data.get("provider_response_id"):
                                    provider_response_id = str(
                                        data["provider_response_id"]
                                    )
                                if isinstance(data.get("output"), list):
                                    output = data["output"]
                                    if has_message_output_text(output):
                                        mark_response_first_token()

                                if "event" in data and not getattr(
                                    request.state, "direct", False
                                ):
                                    await event_emitter(data.get("event", {}))

                                if "selected_model_id" in data:
                                    model_id = data["selected_model_id"]
                                    if save_to_chat:
                                        Chats.upsert_message_to_chat_by_id_and_message_id(
                                            metadata["chat_id"],
                                            metadata["message_id"],
                                            {
                                                "selectedModelId": model_id,
                                            },
                                        )
                                    await event_emitter(
                                        {
                                            "type": "chat:completion",
                                            "data": data,
                                        }
                                    )
                                # Check for Responses API events (type field starts with "response.")
                                elif data.get("type", "").startswith("response."):
                                    output, response_metadata = (
                                        handle_responses_streaming_event(data, output)
                                    )

                                    processed_data = {
                                        "output": output,
                                        "content": serialize_output(output),
                                    }

                                    # print(data)
                                    # print(processed_data)

                                    # Merge any metadata (usage, done, etc.)
                                    if response_metadata:
                                        processed_data.update(response_metadata)
                                        if isinstance(
                                            response_metadata.get("usage"), dict
                                        ):
                                            call_usage = normalize_usage(
                                                response_metadata["usage"]
                                            )
                                            response_metadata["usage"] = merge_usage(
                                                usage, call_usage
                                            )
                                        if response_metadata.get(
                                            "provider_response_id"
                                        ):
                                            provider_response_id = (
                                                response_metadata.get(
                                                    "provider_response_id"
                                                )
                                            )
                                            call_provider_response_id = str(
                                                provider_response_id
                                            )

                                    if has_message_output_text(output):
                                        mark_response_first_token()

                                    await event_emitter(
                                        {
                                            "type": "chat:completion",
                                            "data": processed_data,
                                        }
                                    )
                                    continue
                                else:
                                    choices = data.get("choices", [])

                                    # Normalize usage data to standard format
                                    raw_usage = data.get("usage", {}) or {}
                                    raw_usage.update(
                                        data.get("timings", {})
                                    )  # llama.cpp
                                    if raw_usage:
                                        call_usage = normalize_usage(raw_usage)
                                        await event_emitter(
                                            {
                                                "type": "chat:completion",
                                                "data": {
                                                    "usage": merge_usage(
                                                        usage, call_usage
                                                    ),
                                                },
                                            }
                                        )

                                    if not choices:
                                        error = data.get("error", {})
                                        if error:
                                            await event_emitter(
                                                {
                                                    "type": "chat:completion",
                                                    "data": {
                                                        "error": error,
                                                    },
                                                }
                                            )
                                        continue

                                    delta = choices[0].get("delta", {})

                                    # Provider-native thinking metadata is not display
                                    # content. Persist the final replay snapshot as a
                                    # hidden output item and discard lifecycle markers.
                                    delta.pop(ANTHROPIC_STREAM_EVENT_FIELD, None)
                                    replay = normalize_anthropic_replay(
                                        delta.pop(ANTHROPIC_REPLAY_FIELD, None)
                                    )
                                    if replay is not None:
                                        call_anthropic_replay = replay
                                        replay_item = anthropic_replay_output_item(
                                            replay
                                        )
                                        if replay_item is not None:
                                            if call_replay_output_index is None:
                                                insert_at = len(output)
                                                if output and output[-1].get(
                                                    "type"
                                                ) in {
                                                    "message",
                                                    "reasoning",
                                                }:
                                                    insert_at -= 1
                                                output.insert(insert_at, replay_item)
                                                call_replay_output_index = insert_at
                                            else:
                                                output[call_replay_output_index] = (
                                                    replay_item
                                                )

                                    # Handle delta annotations
                                    annotations = delta.get("annotations")
                                    if annotations:
                                        for annotation in annotations:
                                            if (
                                                annotation.get("type") == "url_citation"
                                                and "url_citation" in annotation
                                            ):
                                                url_citation = annotation[
                                                    "url_citation"
                                                ]

                                                url = url_citation.get("url", "")
                                                title = url_citation.get("title", url)

                                                await event_emitter(
                                                    {
                                                        "type": "source",
                                                        "data": {
                                                            "source": {
                                                                "name": title,
                                                                "url": url,
                                                            },
                                                            "document": [title],
                                                            "metadata": [
                                                                {
                                                                    "source": url,
                                                                    "name": title,
                                                                }
                                                            ],
                                                        },
                                                    }
                                                )

                                    delta_tool_calls = delta.get("tool_calls", None)
                                    if delta_tool_calls:
                                        for delta_tool_call in delta_tool_calls:
                                            tool_call_index = delta_tool_call.get(
                                                "index"
                                            )

                                            if tool_call_index is not None:
                                                # Check if the tool call already exists
                                                current_response_tool_call = None
                                                for (
                                                    response_tool_call
                                                ) in response_tool_calls:
                                                    if (
                                                        response_tool_call.get("index")
                                                        == tool_call_index
                                                    ):
                                                        current_response_tool_call = (
                                                            response_tool_call
                                                        )
                                                        break

                                                if current_response_tool_call is None:
                                                    # Add the new tool call
                                                    delta_tool_call.setdefault(
                                                        "function", {}
                                                    )
                                                    delta_tool_call[
                                                        "function"
                                                    ].setdefault("name", "")
                                                    delta_tool_call[
                                                        "function"
                                                    ].setdefault("arguments", "")
                                                    response_tool_calls.append(
                                                        delta_tool_call
                                                    )
                                                else:
                                                    # Update the existing tool call
                                                    delta_name = delta_tool_call.get(
                                                        "function", {}
                                                    ).get("name")
                                                    delta_arguments = (
                                                        delta_tool_call.get(
                                                            "function", {}
                                                        ).get("arguments")
                                                    )

                                                    if delta_name:
                                                        current_response_tool_call[
                                                            "function"
                                                        ]["name"] = delta_name

                                                    if delta_arguments:
                                                        current_response_tool_call[
                                                            "function"
                                                        ][
                                                            "arguments"
                                                        ] += delta_arguments

                                        # Emit pending tool calls in real-time
                                        if response_tool_calls:
                                            # Flush any pending text first
                                            await flush_pending_delta_data()

                                            # Build pending function_call output items for display
                                            pending_fc_items = []
                                            for tc in response_tool_calls:
                                                call_id = tc.get("id", "")
                                                func = tc.get("function", {})
                                                pending_fc_items.append(
                                                    {
                                                        "type": "function_call",
                                                        "id": call_id
                                                        or output_id("fc"),
                                                        "call_id": call_id,
                                                        "name": func.get("name", ""),
                                                        "arguments": func.get(
                                                            "arguments", "{}"
                                                        ),
                                                        "status": "in_progress",
                                                    }
                                                )
                                            pending_output = output + pending_fc_items
                                            await event_emitter(
                                                {
                                                    "type": "chat:completion",
                                                    "data": {
                                                        "content": serialize_output(
                                                            pending_output
                                                        ),
                                                    },
                                                }
                                            )

                                    image_urls = get_image_urls(
                                        delta.get("images", []), request, metadata, user
                                    )
                                    if image_urls:
                                        image_file_list = [
                                            {"type": "image", "url": url}
                                            for url in image_urls
                                        ]
                                        message_files = image_file_list
                                        if save_to_chat:
                                            message_files = Chats.add_message_files_by_id_and_message_id(
                                                metadata["chat_id"],
                                                metadata["message_id"],
                                                image_file_list,
                                            )
                                            if message_files is None:
                                                message_files = image_file_list

                                        await event_emitter(
                                            {
                                                "type": "files",
                                                "data": {"files": message_files},
                                            },
                                            persist=False,
                                        )
                                        if append_image_urls_to_output(
                                            output, image_urls
                                        ):
                                            await event_emitter(
                                                {
                                                    "type": "chat:completion",
                                                    "data": {
                                                        "content": serialize_output(
                                                            output
                                                        ),
                                                        "output": output,
                                                    },
                                                }
                                            )

                                    value = delta.get("content")

                                    if isinstance(value, str) and value.strip():
                                        mark_response_first_token()

                                    reasoning_content = (
                                        delta.get("reasoning_content")
                                        or delta.get("reasoning")
                                        or delta.get("thinking")
                                    )
                                    if reasoning_content:
                                        if (
                                            not output
                                            or output[-1].get("type") != "reasoning"
                                        ):
                                            reasoning_item = {
                                                "type": "reasoning",
                                                "id": output_id("r"),
                                                "status": "in_progress",
                                                "start_tag": "<think>",
                                                "end_tag": "</think>",
                                                "attributes": {
                                                    "type": "reasoning_content"
                                                },
                                                "content": [],
                                                "summary": None,
                                                "started_at": time.time(),
                                            }
                                            output.append(reasoning_item)
                                        else:
                                            reasoning_item = output[-1]

                                        # Append to reasoning content
                                        parts = reasoning_item.get("content", [])
                                        if (
                                            parts
                                            and parts[-1].get("type") == "output_text"
                                        ):
                                            parts[-1]["text"] += reasoning_content
                                        else:
                                            reasoning_item["content"] = [
                                                {
                                                    "type": "output_text",
                                                    "text": reasoning_content,
                                                }
                                            ]

                                        data = {"content": serialize_output(output)}

                                    if value:
                                        if (
                                            output
                                            and output[-1].get("type") == "reasoning"
                                            and output[-1]
                                            .get("attributes", {})
                                            .get("type")
                                            == "reasoning_content"
                                        ):
                                            reasoning_item = output[-1]
                                            _complete_output_timing(reasoning_item)
                                            reasoning_item["status"] = "completed"

                                            output.append(
                                                {
                                                    "type": "message",
                                                    "id": output_id("msg"),
                                                    "status": "in_progress",
                                                    "role": "assistant",
                                                    "content": [
                                                        {
                                                            "type": "output_text",
                                                            "text": "",
                                                        }
                                                    ],
                                                }
                                            )

                                        value = convert_markdown_base64_images(
                                            request,
                                            value,
                                            {
                                                "chat_id": metadata.get(
                                                    "chat_id", None
                                                ),
                                                "message_id": metadata.get(
                                                    "message_id", None
                                                ),
                                            },
                                            user,
                                        )

                                        content_parts.append(
                                            value
                                            if isinstance(value, str)
                                            else f"{value}"
                                        )

                                        # Check if we're inside a tag-based block
                                        # (reasoning, code_interpreter, or solution).
                                        # If so, append to the existing in-progress
                                        # item instead of creating a new message —
                                        # otherwise tag_output_handler re-detects the
                                        # start tag on every chunk and fragments the
                                        # output.
                                        last_item = output[-1] if output else None
                                        last_item_type = (
                                            last_item.get("type", "")
                                            if last_item
                                            else ""
                                        )
                                        inside_tag_block = (
                                            last_item is not None
                                            and last_item.get("status") == "in_progress"
                                            and last_item.get("attributes", {}).get(
                                                "type"
                                            )
                                            != "reasoning_content"
                                            and (
                                                last_item_type == "reasoning"
                                                or last_item_type
                                                == "open_webui:code_interpreter"
                                                or (
                                                    last_item_type == "message"
                                                    and last_item.get("_tag_type")
                                                    is not None
                                                )
                                            )
                                        )

                                        if inside_tag_block:
                                            # Append to the existing tag-based item
                                            if (
                                                last_item_type
                                                == "open_webui:code_interpreter"
                                            ):
                                                last_item["code"] = (
                                                    last_item.get("code", "") + value
                                                )
                                            elif last_item_type == "reasoning":
                                                parts = last_item.get("content", [])
                                                if (
                                                    parts
                                                    and parts[-1].get("type")
                                                    == "output_text"
                                                ):
                                                    parts[-1]["text"] += value
                                                else:
                                                    last_item["content"] = [
                                                        {
                                                            "type": "output_text",
                                                            "text": value,
                                                        }
                                                    ]
                                            else:
                                                # solution or other _tag_type message
                                                msg_parts = last_item.get("content", [])
                                                if (
                                                    msg_parts
                                                    and msg_parts[-1].get("type")
                                                    == "output_text"
                                                ):
                                                    msg_parts[-1]["text"] += value
                                                else:
                                                    last_item["content"] = [
                                                        {
                                                            "type": "output_text",
                                                            "text": value,
                                                        }
                                                    ]
                                        else:
                                            if (
                                                not output
                                                or output[-1].get("type") != "message"
                                            ):
                                                output.append(
                                                    {
                                                        "type": "message",
                                                        "id": output_id("msg"),
                                                        "status": "in_progress",
                                                        "role": "assistant",
                                                        "content": [
                                                            {
                                                                "type": "output_text",
                                                                "text": "",
                                                            }
                                                        ],
                                                    }
                                                )

                                            # Append value to last message item's text
                                            msg_parts = output[-1].get("content", [])
                                            if (
                                                msg_parts
                                                and msg_parts[-1].get("type")
                                                == "output_text"
                                            ):
                                                msg_parts[-1]["text"] += value
                                            else:
                                                output[-1]["content"] = [
                                                    {
                                                        "type": "output_text",
                                                        "text": value,
                                                    }
                                                ]

                                        if DETECT_REASONING_TAGS:
                                            output, _ = tag_output_handler(
                                                "reasoning",
                                                reasoning_tags,
                                                output,
                                            )

                                            output, _ = tag_output_handler(
                                                "solution",
                                                DEFAULT_SOLUTION_TAGS,
                                                output,
                                            )

                                        if DETECT_CODE_INTERPRETER:
                                            output, end = tag_output_handler(
                                                "code_interpreter",
                                                DEFAULT_CODE_INTERPRETER_TAGS,
                                                output,
                                            )

                                            if end:
                                                break

                                        if ENABLE_REALTIME_CHAT_SAVE and save_to_chat:
                                            # Save message in the database
                                            Chats.upsert_message_to_chat_by_id_and_message_id(
                                                metadata["chat_id"],
                                                metadata["message_id"],
                                                {
                                                    "content": serialize_output(output),
                                                    "output": output,
                                                },
                                            )
                                        else:
                                            data = {
                                                "content": serialize_output(output),
                                            }

                                if delta:
                                    delta_count += 1
                                    last_delta_data = data
                                    if delta_count >= delta_chunk_size:
                                        await flush_pending_delta_data(delta_chunk_size)
                                else:
                                    await event_emitter(
                                        {
                                            "type": "chat:completion",
                                            "data": data,
                                        }
                                    )
                        except ProviderStreamError:
                            raise
                        except Exception as e:
                            done = "data: [DONE]" in line
                            if done:
                                pass
                            else:
                                log.debug(f"Error: {e}")
                                continue
                    await flush_pending_delta_data()

                    _require_agent_stream_completion(metadata, saw_stream_completion)

                    if output:
                        # Clean up the last message item
                        if output[-1].get("type") == "message":
                            parts = output[-1].get("content", [])
                            if parts and parts[-1].get("type") == "output_text":
                                parts[-1]["text"] = parts[-1]["text"].strip()

                                if not parts[-1]["text"]:
                                    output.pop()

                                    if not output:
                                        output.append(
                                            {
                                                "type": "message",
                                                "id": output_id("msg"),
                                                "status": "in_progress",
                                                "role": "assistant",
                                                "content": [
                                                    {"type": "output_text", "text": ""}
                                                ],
                                            }
                                        )

                        if output[-1].get("type") == "reasoning":
                            reasoning_item = output[-1]
                            if reasoning_item.get("ended_at") is None:
                                _complete_output_timing(reasoning_item)
                                reasoning_item["status"] = "completed"

                    # A provider usage event and WanglabAI's cost-enriched
                    # usage event can both describe this same request. Keep
                    # the latest within one request, then add it once to the
                    # totals accumulated across native tool-call retries.
                    if call_usage:
                        usage = merge_usage(usage, call_usage)

                    if response_tool_calls:
                        if call_provider_response_id:
                            for tool_call in response_tool_calls:
                                tool_call["_provider_response_id"] = (
                                    call_provider_response_id
                                )
                        tool_calls.append(_split_tool_calls(response_tool_calls))

                    if response.background:
                        await response.background()

                    if provider_call:
                        record_provider_completed(
                            metadata,
                            provider_call_id=provider_call[0],
                            turn=provider_call[1],
                            step=provider_call[2],
                            usage=call_usage,
                            replay_state={
                                "form_data": form_data,
                                "output": copy.deepcopy(output),
                                "tool_calls": copy.deepcopy(response_tool_calls),
                                **(
                                    {"anthropic_replay": call_anthropic_replay}
                                    if call_anthropic_replay
                                    else {}
                                ),
                            },
                            provider_response_id=call_provider_response_id,
                        )

                async def consume_provider_stream(
                    provider_response,
                    request_form_data: dict,
                    provider_call,
                    *,
                    purpose: str,
                ):
                    try:
                        await stream_body_handler(
                            provider_response, request_form_data, provider_call
                        )
                        return request_form_data, provider_call
                    except ProviderStreamError as error:
                        retried = None
                        if error.retry_safe:
                            retried = await maybe_retry_agent_context_overflow(
                                request,
                                {"error": error.failure},
                                request_form_data,
                                user,
                                metadata,
                                model,
                                provider_call,
                                purpose=purpose,
                            )
                        if retried is None:
                            if provider_call:
                                record_provider_failed(
                                    metadata,
                                    provider_call_id=provider_call[0],
                                    turn=provider_call[1],
                                    step=provider_call[2],
                                    error=str(error),
                                )
                            raise

                        retry_response, retry_form_data, retry_provider_call = retried
                        metadata.pop("_agent_pending_provider_call", None)
                        if not isinstance(retry_response, StreamingResponse):
                            _, retry_data = get_response_data(retry_response)
                            retry_error = ProviderStreamError(
                                (
                                    retry_data.get("error")
                                    if retry_data and retry_data.get("error")
                                    else "Context retry returned a non-streaming response"
                                )
                            )
                            record_provider_failed(
                                metadata,
                                provider_call_id=retry_provider_call[0],
                                turn=retry_provider_call[1],
                                step=retry_provider_call[2],
                                error=str(retry_error),
                            )
                            raise retry_error

                        try:
                            await stream_body_handler(
                                retry_response,
                                retry_form_data,
                                retry_provider_call,
                            )
                        except BaseException as retry_error:
                            record_provider_failed(
                                metadata,
                                provider_call_id=retry_provider_call[0],
                                turn=retry_provider_call[1],
                                step=retry_provider_call[2],
                                error=str(retry_error),
                            )
                            raise
                        return retry_form_data, retry_provider_call
                    except BaseException as error:
                        if provider_call:
                            record_provider_failed(
                                metadata,
                                provider_call_id=provider_call[0],
                                turn=provider_call[1],
                                step=provider_call[2],
                                error=str(error),
                            )
                        raise

                initial_provider_call = metadata.pop(
                    "_agent_pending_provider_call", None
                )
                if metadata.get("agent_run_id") and not initial_provider_call:
                    initial_provider_call = next_provider_step(
                        metadata, purpose="chat", request_payload=form_data
                    )
                form_data, initial_provider_call = await consume_provider_stream(
                    response,
                    form_data,
                    initial_provider_call,
                    purpose="chat",
                )

                tool_call_retries = 0
                while (
                    len(tool_calls) > 0
                    and tool_call_retries < CHAT_RESPONSE_MAX_TOOL_CALL_RETRIES
                ):

                    tool_call_retries += 1

                    response_tool_calls = tool_calls.pop(0)

                    # Append function_call items for each tool call
                    for call_index, tc in enumerate(response_tool_calls):
                        func = tc.get("function", {})
                        call_id = stable_tool_call_id(
                            metadata,
                            name=str(func.get("name") or ""),
                            call_id=str(tc.get("id") or ""),
                            arguments=func.get("arguments", "{}"),
                            call_index=call_index,
                        )
                        tc["id"] = call_id
                        output.append(
                            {
                                "type": "function_call",
                                "id": call_id or output_id("fc"),
                                "call_id": call_id,
                                "name": func.get("name", ""),
                                "arguments": func.get("arguments", "{}"),
                                "status": "in_progress",
                                **(
                                    {
                                        "provider_response_id": tc.get(
                                            "_provider_response_id"
                                        )
                                    }
                                    if tc.get("_provider_response_id")
                                    else {}
                                ),
                            }
                        )

                    await event_emitter(
                        {
                            "type": "chat:completion",
                            "data": {
                                "content": serialize_output(output),
                                "output": output,
                            },
                        }
                    )

                    tools = metadata.get("tools", {})

                    results = []

                    for call_index, tool_call in enumerate(response_tool_calls):
                        tool_call_id = tool_call.get("id", "")
                        tool_function_name = tool_call.get("function", {}).get(
                            "name", ""
                        )
                        tool_args = tool_call.get("function", {}).get("arguments", "{}")
                        agent_call_id = stable_tool_call_id(
                            metadata,
                            name=tool_function_name,
                            call_id=tool_call_id,
                            arguments=tool_args,
                            call_index=call_index,
                        )
                        if not tool_call_id:
                            tool_call["id"] = agent_call_id
                            tool_call_id = agent_call_id
                        candidate_tool = tools.get(tool_function_name) or {}
                        agent_job = record_tool_call(
                            metadata,
                            name=tool_function_name,
                            call_id=agent_call_id,
                            arguments=tool_args,
                            tool_type=candidate_tool.get("type"),
                            call_index=call_index,
                        )

                        stored_result = _stored_agent_job_result(agent_job)
                        if stored_result is not None:
                            (
                                tool_result,
                                tool_result_files,
                                tool_result_embeds,
                                _,
                            ) = stored_result
                            results.append(
                                {
                                    "tool_call_id": tool_call_id,
                                    "content": (
                                        "" if tool_result is None else str(tool_result)
                                    ),
                                    **(
                                        {"files": tool_result_files}
                                        if tool_result_files
                                        else {}
                                    ),
                                    **(
                                        {"embeds": tool_result_embeds}
                                        if tool_result_embeds
                                        else {}
                                    ),
                                }
                            )
                            continue

                        tool_function_params = {}
                        if tool_args and tool_args.strip():
                            try:
                                # json.loads cannot be used because some models do not produce valid JSON
                                tool_function_params = ast.literal_eval(tool_args)
                            except Exception as e:
                                log.debug(e)
                                # Fallback to JSON parsing
                                try:
                                    tool_function_params = json.loads(tool_args)
                                except Exception as e:
                                    log.error(
                                        f"Error parsing tool call arguments: {tool_args}"
                                    )
                                    parse_error = f"Error: Tool call arguments could not be parsed. The model generated malformed or incomplete JSON for `{tool_function_name}`. Please try again."
                                    results.append(
                                        {
                                            "tool_call_id": tool_call_id,
                                            "content": parse_error,
                                        }
                                    )
                                    record_tool_result(
                                        metadata,
                                        name=tool_function_name,
                                        call_id=agent_call_id,
                                        result=parse_error,
                                        job=agent_job,
                                        error=parse_error,
                                        call_index=call_index,
                                    )
                                    continue

                        # Ensure arguments are valid JSON for downstream LLM integrations
                        log.debug(
                            f"Parsed args from {tool_args} to {tool_function_params}"
                        )
                        tool_call.setdefault("function", {})["arguments"] = json.dumps(
                            tool_function_params
                        )

                        tool_result = None
                        tool = None
                        tool_type = None
                        direct_tool = False
                        tool_error = None

                        if tool_function_name in tools:
                            tool = tools[tool_function_name]
                            spec = tool.get("spec", {})

                            tool_type = tool.get("type", "")
                            direct_tool = tool.get("direct", False)

                            try:
                                allowed_params = (
                                    spec.get("parameters", {})
                                    .get("properties", {})
                                    .keys()
                                )

                                tool_function_params = {
                                    k: v
                                    for k, v in tool_function_params.items()
                                    if k in allowed_params
                                }

                                if direct_tool:
                                    tool_result = await event_caller(
                                        {
                                            "type": "execute:tool",
                                            "data": {
                                                "id": str(uuid4()),
                                                "name": tool_function_name,
                                                "params": tool_function_params,
                                                "server": tool.get("server", {}),
                                                "session_id": metadata.get(
                                                    "session_id", None
                                                ),
                                            },
                                        }
                                    )

                                else:
                                    tool_function = get_updated_tool_function(
                                        function=tool["callable"],
                                        extra_params={
                                            "__messages__": form_data.get(
                                                "messages", []
                                            ),
                                            "__files__": metadata.get("files", []),
                                        },
                                    )

                                    tool_result = await tool_function(
                                        **tool_function_params
                                    )

                            except Exception as e:
                                tool_result = str(e)
                                tool_error = str(e)
                        else:
                            tool_error = f"Tool `{tool_function_name}` is unavailable"

                        tool_result, tool_result_files, tool_result_embeds = (
                            process_tool_result(
                                request,
                                tool_function_name,
                                tool_result,
                                tool_type,
                                direct_tool,
                                metadata,
                                user,
                            )
                        )

                        await terminal_event_handler(
                            tool_function_name,
                            tool_function_params,
                            tool_result,
                            event_emitter,
                        )

                        record_tool_result(
                            metadata,
                            name=tool_function_name,
                            call_id=agent_call_id,
                            result=tool_result,
                            job=agent_job,
                            error=tool_error,
                            files=tool_result_files,
                            embeds=tool_result_embeds,
                            call_index=call_index,
                        )

                        results.append(
                            {
                                "tool_call_id": tool_call_id,
                                "content": str(tool_result) if tool_result else "",
                                **(
                                    {"files": tool_result_files}
                                    if tool_result_files
                                    else {}
                                ),
                                **(
                                    {"embeds": tool_result_embeds}
                                    if tool_result_embeds
                                    else {}
                                ),
                            }
                        )

                    # Update function_call statuses and append function_call_output items
                    for tc in response_tool_calls:
                        call_id = tc.get("id", "")
                        # Mark function_call as completed
                        for item in output:
                            if (
                                item.get("type") == "function_call"
                                and item.get("call_id") == call_id
                            ):
                                item["status"] = "completed"
                                # Update arguments with parsed/sanitized version
                                item["arguments"] = tc.get("function", {}).get(
                                    "arguments", "{}"
                                )
                                break

                    for result in results:
                        output.append(
                            {
                                "type": "function_call_output",
                                "id": output_id("fco"),
                                "call_id": result.get("tool_call_id", ""),
                                "output": [
                                    {
                                        "type": "input_text",
                                        "text": result.get("content", ""),
                                    }
                                ],
                                "status": "completed",
                                **(
                                    {"files": result.get("files")}
                                    if result.get("files")
                                    else {}
                                ),
                                **(
                                    {"embeds": result.get("embeds")}
                                    if result.get("embeds")
                                    else {}
                                ),
                            }
                        )

                    # Append a new empty message item for the next response
                    output.append(
                        {
                            "type": "message",
                            "id": output_id("msg"),
                            "status": "in_progress",
                            "role": "assistant",
                            "content": [{"type": "output_text", "text": ""}],
                        }
                    )

                    await event_emitter(
                        {
                            "type": "chat:completion",
                            "data": {
                                "content": serialize_output(output),
                                "output": output,
                            },
                        }
                    )

                    retry_provider_call = None
                    try:
                        new_form_data = {
                            **form_data,
                            "model": model_id,
                            "stream": True,
                            "messages": [
                                *form_data["messages"],
                                *convert_output_to_messages(output, raw=True),
                            ],
                        }

                        # Re-run Stage 2 budget check: tool output may have
                        # added significant tokens since the initial request.
                        retry_budget = verify_and_trim_messages(
                            model_id,
                            new_form_data["messages"],
                            files=(new_form_data.get("metadata") or {}).get("files"),
                            model_meta=_model_meta_dict(model),
                        )
                        if retry_budget["truncated"]:
                            new_form_data["messages"] = retry_budget["messages"]

                        if metadata.get("agent_run_id"):
                            retry_provider_call = next_provider_step(
                                metadata,
                                purpose="tool-followup",
                                request_payload=new_form_data,
                                resume_state={"output": copy.deepcopy(output)},
                            )
                        try:
                            res = await generate_chat_completion(
                                request,
                                new_form_data,
                                user,
                                bypass_system_prompt=True,
                            )
                        except Exception as provider_error:
                            retried = await maybe_retry_agent_context_overflow(
                                request,
                                provider_error,
                                new_form_data,
                                user,
                                metadata,
                                model,
                                retry_provider_call,
                                purpose="tool-followup",
                            )
                            if retried is None:
                                raise
                        else:
                            retried = await maybe_retry_agent_context_overflow(
                                request,
                                res,
                                new_form_data,
                                user,
                                metadata,
                                model,
                                retry_provider_call,
                                purpose="tool-followup",
                            )
                        if retried is not None:
                            res, new_form_data, retry_provider_call = retried
                            metadata.pop("_agent_pending_provider_call", None)

                        if isinstance(res, StreamingResponse):
                            new_form_data, retry_provider_call = (
                                await consume_provider_stream(
                                    res,
                                    new_form_data,
                                    retry_provider_call,
                                    purpose="tool-followup",
                                )
                            )
                        else:
                            _, retry_data = get_response_data(res)
                            if retry_provider_call:
                                if retry_data and not retry_data.get("error"):
                                    retry_response_id = retry_data.get(
                                        "provider_response_id"
                                    ) or retry_data.get("id")
                                    record_provider_completed(
                                        metadata,
                                        provider_call_id=retry_provider_call[0],
                                        turn=retry_provider_call[1],
                                        step=retry_provider_call[2],
                                        usage=(retry_data.get("usage") or {}),
                                        replay_state=retry_data,
                                        provider_response_id=(
                                            str(retry_response_id)
                                            if retry_response_id is not None
                                            else None
                                        ),
                                    )
                                else:
                                    record_provider_failed(
                                        metadata,
                                        provider_call_id=retry_provider_call[0],
                                        turn=retry_provider_call[1],
                                        step=retry_provider_call[2],
                                        error=(
                                            retry_data.get("error")
                                            if retry_data
                                            else "Provider returned an unsupported response"
                                        ),
                                    )
                            break
                    except Exception as e:
                        log.debug(e)
                        if retry_provider_call:
                            record_provider_failed(
                                metadata,
                                provider_call_id=retry_provider_call[0],
                                turn=retry_provider_call[1],
                                step=retry_provider_call[2],
                                error=str(e),
                            )
                        if metadata.get("agent_run_id"):
                            raise
                        break

                if DETECT_CODE_INTERPRETER:
                    MAX_RETRIES = 5
                    retries = 0

                    while (
                        output
                        and output[-1].get("type") == "open_webui:code_interpreter"
                        and retries < MAX_RETRIES
                    ):

                        await event_emitter(
                            {
                                "type": "chat:completion",
                                "data": {
                                    "content": serialize_output(output),
                                    "output": output,
                                },
                            }
                        )

                        retries += 1
                        log.debug(f"Attempt count: {retries}")

                        ci_item = output[-1]
                        ci_output = ""
                        retry_provider_call = None
                        try:
                            if ci_item.get("attributes", {}).get("type") == "code":
                                code = ci_item.get("code", "")
                                # Sanitize code (strips ANSI codes and markdown fences)
                                code = sanitize_code(code)

                                if CODE_INTERPRETER_BLOCKED_MODULES:
                                    blocking_code = textwrap.dedent(f"""
                                        import builtins
    
                                        BLOCKED_MODULES = {CODE_INTERPRETER_BLOCKED_MODULES}
    
                                        _real_import = builtins.__import__
                                        def restricted_import(name, globals=None, locals=None, fromlist=(), level=0):
                                            if name.split('.')[0] in BLOCKED_MODULES:
                                                importer_name = globals.get('__name__') if globals else None
                                                if importer_name == '__main__':
                                                    raise ImportError(
                                                        f"Direct import of module {{name}} is restricted."
                                                    )
                                            return _real_import(name, globals, locals, fromlist, level)
    
                                        builtins.__import__ = restricted_import
                                    """)
                                    code = blocking_code + "\n" + code

                                if (
                                    request.app.state.config.CODE_INTERPRETER_ENGINE
                                    == "pyodide"
                                ):
                                    ci_output = await event_caller(
                                        {
                                            "type": "execute:python",
                                            "data": {
                                                "id": str(uuid4()),
                                                "code": code,
                                                "session_id": metadata.get(
                                                    "session_id", None
                                                ),
                                                "files": metadata.get("files", []),
                                            },
                                        }
                                    )
                                elif (
                                    request.app.state.config.CODE_INTERPRETER_ENGINE
                                    == "jupyter"
                                ):
                                    ci_output = await execute_code_jupyter(
                                        request.app.state.config.CODE_INTERPRETER_JUPYTER_URL,
                                        code,
                                        (
                                            request.app.state.config.CODE_INTERPRETER_JUPYTER_AUTH_TOKEN
                                            if request.app.state.config.CODE_INTERPRETER_JUPYTER_AUTH
                                            == "token"
                                            else None
                                        ),
                                        (
                                            request.app.state.config.CODE_INTERPRETER_JUPYTER_AUTH_PASSWORD
                                            if request.app.state.config.CODE_INTERPRETER_JUPYTER_AUTH
                                            == "password"
                                            else None
                                        ),
                                        request.app.state.config.CODE_INTERPRETER_JUPYTER_TIMEOUT,
                                    )
                                else:
                                    ci_output = {
                                        "stdout": "Code interpreter engine not configured."
                                    }

                                log.debug(f"Code interpreter output: {ci_output}")

                                if isinstance(ci_output, dict):
                                    stdout = ci_output.get("stdout", "")

                                    if isinstance(stdout, str):
                                        stdoutLines = stdout.split("\n")
                                        for idx, line in enumerate(stdoutLines):

                                            if "data:image/png;base64" in line:
                                                image_url = get_image_url_from_base64(
                                                    request,
                                                    line,
                                                    metadata,
                                                    user,
                                                )
                                                if image_url:
                                                    stdoutLines[idx] = (
                                                        f"![Output Image]({image_url})"
                                                    )

                                        ci_output["stdout"] = "\n".join(stdoutLines)

                                    result = ci_output.get("result", "")

                                    if isinstance(result, str):
                                        resultLines = result.split("\n")
                                        for idx, line in enumerate(resultLines):
                                            if "data:image/png;base64" in line:
                                                image_url = get_image_url_from_base64(
                                                    request,
                                                    line,
                                                    metadata,
                                                    user,
                                                )
                                                resultLines[idx] = (
                                                    f"![Output Image]({image_url})"
                                                )
                                        ci_output["result"] = "\n".join(resultLines)
                        except Exception as e:
                            ci_output = str(e)

                        ci_item["output"] = ci_output
                        ci_item["status"] = "completed"

                        output.append(
                            {
                                "type": "message",
                                "id": output_id("msg"),
                                "status": "in_progress",
                                "role": "assistant",
                                "content": [{"type": "output_text", "text": ""}],
                            }
                        )

                        await event_emitter(
                            {
                                "type": "chat:completion",
                                "data": {
                                    "content": serialize_output(output),
                                    "output": output,
                                },
                            }
                        )

                        try:
                            new_form_data = {
                                **form_data,
                                "model": model_id,
                                "stream": True,
                                "messages": [
                                    *form_data["messages"],
                                    *convert_output_to_messages(output, raw=True),
                                ],
                            }

                            retry_budget = verify_and_trim_messages(
                                model_id,
                                new_form_data["messages"],
                                files=(new_form_data.get("metadata") or {}).get(
                                    "files"
                                ),
                                model_meta=_model_meta_dict(model),
                            )
                            if retry_budget["truncated"]:
                                new_form_data["messages"] = retry_budget["messages"]

                            if metadata.get("agent_run_id"):
                                retry_provider_call = next_provider_step(
                                    metadata,
                                    purpose="code-followup",
                                    request_payload=new_form_data,
                                    resume_state={"output": copy.deepcopy(output)},
                                )
                            try:
                                res = await generate_chat_completion(
                                    request,
                                    new_form_data,
                                    user,
                                    bypass_system_prompt=True,
                                )
                            except Exception as provider_error:
                                retried = await maybe_retry_agent_context_overflow(
                                    request,
                                    provider_error,
                                    new_form_data,
                                    user,
                                    metadata,
                                    model,
                                    retry_provider_call,
                                    purpose="code-followup",
                                )
                                if retried is None:
                                    raise
                            else:
                                retried = await maybe_retry_agent_context_overflow(
                                    request,
                                    res,
                                    new_form_data,
                                    user,
                                    metadata,
                                    model,
                                    retry_provider_call,
                                    purpose="code-followup",
                                )
                            if retried is not None:
                                res, new_form_data, retry_provider_call = retried
                                metadata.pop("_agent_pending_provider_call", None)

                            if isinstance(res, StreamingResponse):
                                new_form_data, retry_provider_call = (
                                    await consume_provider_stream(
                                        res,
                                        new_form_data,
                                        retry_provider_call,
                                        purpose="code-followup",
                                    )
                                )
                            else:
                                _, retry_data = get_response_data(res)
                                if retry_provider_call:
                                    if retry_data and not retry_data.get("error"):
                                        retry_response_id = retry_data.get(
                                            "provider_response_id"
                                        ) or retry_data.get("id")
                                        record_provider_completed(
                                            metadata,
                                            provider_call_id=retry_provider_call[0],
                                            turn=retry_provider_call[1],
                                            step=retry_provider_call[2],
                                            usage=(retry_data.get("usage") or {}),
                                            replay_state=retry_data,
                                            provider_response_id=(
                                                str(retry_response_id)
                                                if retry_response_id is not None
                                                else None
                                            ),
                                        )
                                    else:
                                        record_provider_failed(
                                            metadata,
                                            provider_call_id=retry_provider_call[0],
                                            turn=retry_provider_call[1],
                                            step=retry_provider_call[2],
                                            error=(
                                                retry_data.get("error")
                                                if retry_data
                                                else "Provider returned an unsupported response"
                                            ),
                                        )
                                break
                        except Exception as e:
                            log.debug(e)
                            if retry_provider_call:
                                record_provider_failed(
                                    metadata,
                                    provider_call_id=retry_provider_call[0],
                                    turn=retry_provider_call[1],
                                    step=retry_provider_call[2],
                                    error=str(e),
                                )
                            if metadata.get("agent_run_id"):
                                raise
                            break

                # Mark all in-progress items as completed
                for item in output:
                    if item.get("status") == "in_progress":
                        item["status"] = "completed"

                output_changed = process_assistant_output_images(
                    request,
                    output,
                    metadata,
                    user,
                    localize_external=(
                        ctx["is_image_model"]
                        or ENABLE_CHAT_RESPONSE_EXTERNAL_IMAGE_LOCALIZATION
                    ),
                    add_download_links=True,
                )

                # When realtime save is on, DB may already contain raw/base64 URLs
                # from streaming chunks. Re-save the normalized final content.
                if (
                    save_to_chat
                    and ENABLE_REALTIME_CHAT_SAVE
                    and (
                        output_changed
                        or provider_response_id
                        or anthropic_replays_from_output(output)
                    )
                ):
                    Chats.upsert_message_to_chat_by_id_and_message_id(
                        metadata["chat_id"],
                        metadata["message_id"],
                        {
                            "content": serialize_output(output),
                            "output": output,
                            **(
                                {"provider_response_id": provider_response_id}
                                if provider_response_id
                                else {}
                            ),
                        },
                    )

                content = "".join(content_parts)
                title = (
                    Chats.get_chat_title_by_id(metadata["chat_id"])
                    if save_to_chat
                    else ""
                )
                if metadata.get("agent_run_id"):
                    usage = normalize_usage(
                        metadata.get("_agent_cumulative_usage") or usage or {}
                    )
                timing_usage = {
                    "total_time_ms": max(
                        0, round((time.perf_counter() - response_started_at) * 1000)
                    )
                }
                if response_first_token_at is not None:
                    timing_usage["first_token_ms"] = max(
                        0,
                        round((response_first_token_at - response_started_at) * 1000),
                    )
                usage = {**(usage or {}), **timing_usage}

                data = {
                    "done": True,
                    "content": serialize_output(output),
                    "output": output,
                    "title": title,
                    "usage": usage,
                    **(
                        {"provider_response_id": provider_response_id}
                        if provider_response_id
                        else {}
                    ),
                }

                if save_to_chat and not ENABLE_REALTIME_CHAT_SAVE:
                    # Save message in the database
                    Chats.upsert_message_to_chat_by_id_and_message_id(
                        metadata["chat_id"],
                        metadata["message_id"],
                        {
                            "done": True,
                            "content": serialize_output(output),
                            "output": output,
                            **({"usage": usage} if usage else {}),
                            **(
                                {"provider_response_id": provider_response_id}
                                if provider_response_id
                                else {}
                            ),
                        },
                    )
                elif save_to_chat and (usage or provider_response_id):
                    Chats.upsert_message_to_chat_by_id_and_message_id(
                        metadata["chat_id"],
                        metadata["message_id"],
                        {
                            "done": True,
                            **({"usage": usage} if usage else {}),
                            **(
                                {"provider_response_id": provider_response_id}
                                if provider_response_id
                                else {}
                            ),
                        },
                    )

                # Send a webhook notification if the user is not active
                if save_to_chat and not Users.is_user_active(user.id):
                    webhook_url = Users.get_user_webhook_url_by_id(user.id)
                    if webhook_url:
                        await post_webhook(
                            request.app.state.WEBUI_NAME,
                            webhook_url,
                            f"{title} - {request.app.state.config.WEBUI_URL}/c/{metadata['chat_id']}\n\n{content}",
                            {
                                "action": "chat",
                                "message": content,
                                "title": title,
                                "url": f"{request.app.state.config.WEBUI_URL}/c/{metadata['chat_id']}",
                            },
                        )

                await event_emitter(
                    {
                        "type": "chat:completion",
                        "data": data,
                    }
                )

                record_assistant_completed(
                    metadata,
                    output=output,
                    content=content,
                    usage=usage,
                    replay_state={
                        "output": output,
                        "anthropic_replays": anthropic_replays_from_output(output),
                    },
                    provider_response_id=(
                        str(provider_response_id)
                        if provider_response_id is not None
                        else None
                    ),
                )

                await background_tasks_handler(ctx)
            except asyncio.CancelledError:
                log.warning("Task was cancelled!")
                await event_emitter({"type": "chat:tasks:cancel"})

                if save_to_chat:
                    cancelled_state = {"done": True}
                    if not ENABLE_REALTIME_CHAT_SAVE:
                        cancelled_state.update(
                            {
                                "content": serialize_output(output),
                                "output": output,
                            }
                        )
                    Chats.upsert_message_to_chat_by_id_and_message_id(
                        metadata["chat_id"],
                        metadata["message_id"],
                        cancelled_state,
                    )
                if metadata.get("agent_run_id"):
                    raise

            if response.background is not None:
                await response.background()

        return await response_handler(response, events)

    else:
        # Fallback to the original response
        async def stream_wrapper(original_generator, events):
            def wrap_item(item):
                return f"data: {item}\n\n"

            for event in events:
                event, _ = await process_filter_functions(
                    request=request,
                    filter_functions=filter_functions,
                    filter_type="stream",
                    form_data=event,
                    extra_params=extra_params,
                )

                if event:
                    yield wrap_item(json.dumps(event))

            async for data in original_generator:
                data, _ = await process_filter_functions(
                    request=request,
                    filter_functions=filter_functions,
                    filter_type="stream",
                    form_data=data,
                    extra_params=extra_params,
                )

                if data:
                    yield data

        return StreamingResponse(
            stream_wrapper(response.body_iterator, events),
            headers=dict(response.headers),
            background=response.background,
        )


async def process_chat_response(response, ctx):
    # Non-streaming response
    if not isinstance(response, StreamingResponse):
        return await non_streaming_chat_response_handler(response, ctx)

    # Non standard response
    if not any(
        content_type in response.headers["Content-Type"]
        for content_type in ["text/event-stream", "application/x-ndjson"]
    ):
        return response

    # Streaming response
    return await streaming_chat_response_handler(response, ctx)
