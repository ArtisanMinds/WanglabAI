"""Verify the context budget and trim message history if needed."""

import logging
from typing import Dict, Any

from open_webui.utils.context_limits import get_context_limits, strip_routing_prefix
from open_webui.utils.file_tokens import estimate_files_token_budget

log = logging.getLogger(__name__)

TRUNCATION_NOTICE = "\n[...content truncated due to context limit...]"


def _get_encoder(model_id: str):
    from open_webui.utils.credit.usage import calculator

    return calculator.get_encoder(
        strip_routing_prefix(model_id),
        allow_download=False,
    )


def _calculate_image_tokens(model_id: str, image_url_data: dict) -> int:
    from open_webui.utils.credit.utils import calculate_image_token, ImageURL

    url = ""
    detail = "auto"
    if isinstance(image_url_data, dict):
        inner = image_url_data.get("image_url", image_url_data)
        url = inner.get("url", "")
        detail = inner.get("detail", "auto")
    return calculate_image_token(model_id, ImageURL(url=url, detail=detail))


def _truncate_text_to_budget(text: str, max_tokens: int, encoder) -> str:
    if max_tokens <= 0:
        return ""

    encoded = encoder.encode(text or "")
    if len(encoded) <= max_tokens:
        return text

    notice_tokens = encoder.encode(TRUNCATION_NOTICE)
    if len(notice_tokens) >= max_tokens:
        return encoder.decode(encoded[:max_tokens])

    safe_tokens = max_tokens - len(notice_tokens)
    return encoder.decode(encoded[:safe_tokens]) + TRUNCATION_NOTICE


def estimate_message_tokens(
    messages: list, model_id: str, files: list[dict] | None = None
) -> int:
    """
    Estimate total tokens in a messages list using tiktoken.
    Uses actual image token calculation (same as billing).
    """
    encoder = _get_encoder(model_id)
    total = 0
    for msg in messages:
        content = msg.get("content", "")
        if isinstance(content, str):
            total += len(encoder.encode(content or ""))
        elif isinstance(content, list):
            for item in content:
                if isinstance(item, dict):
                    if item.get("type") == "text":
                        total += len(encoder.encode(item.get("text", "")))
                    elif item.get("type") == "image_url":
                        total += _calculate_image_tokens(model_id, item)
    return total + (estimate_files_token_budget(files) if files else 0)


def _truncate_message_content(msg: dict, max_tokens: int, model_id: str) -> dict:
    """Truncate a single message's text content to fit within max_tokens.

    For multimodal messages: first truncates text, then drops images
    from the end until the budget is met.
    """
    encoder = _get_encoder(model_id)
    content = msg.get("content", "")
    truncated = {**msg}

    if isinstance(content, str):
        if len(encoder.encode(content or "")) > max_tokens:
            truncated["content"] = _truncate_text_to_budget(
                content or "", max_tokens, encoder
            )
    elif isinstance(content, list):
        new_parts = []
        used = 0
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                text = item.get("text", "")
                encoded = encoder.encode(text)
                remaining = max(0, max_tokens - used)
                if remaining <= 0:
                    continue
                if len(encoded) > remaining:
                    truncated_text = _truncate_text_to_budget(text, remaining, encoder)
                    new_parts.append({"type": "text", "text": truncated_text})
                    used += len(encoder.encode(truncated_text))
                else:
                    new_parts.append(item)
                    used += len(encoded)
            elif isinstance(item, dict) and item.get("type") == "image_url":
                item_tokens = _calculate_image_tokens(model_id, item)
                new_parts.append(item)
                used += item_tokens
            else:
                new_parts.append(item)

        while used > max_tokens and new_parts:
            for i in range(len(new_parts) - 1, -1, -1):
                if isinstance(new_parts[i], dict) and new_parts[i].get("type") == "image_url":
                    dropped = new_parts.pop(i)
                    used -= _calculate_image_tokens(model_id, dropped)
                    break
            else:
                break

        truncated["content"] = new_parts

    return truncated


def verify_and_trim_messages(
    model_id: str,
    messages: list,
    files: list[dict] | None = None,
    model_meta: dict | None = None,
) -> Dict[str, Any]:
    """
    Verify final messages fit within the model's context window, trimming the
    oldest non-system messages if needed.

    Returns a dict with:
      - messages: the (possibly trimmed) messages list
      - max_context: model max context
      - recommended_context: model recommended context
      - estimated_tokens: final estimated tokens
      - truncated: whether any trimming happened
    """
    max_ctx, rec_ctx = get_context_limits(model_id, model_meta=model_meta)

    file_tokens = estimate_files_token_budget(files)
    final_tokens = estimate_message_tokens(messages, model_id, files)

    result = {
        "messages": messages,
        "max_context": max_ctx,
        "recommended_context": rec_ctx,
        "estimated_tokens": final_tokens,
        "file_tokens": file_tokens,
        "truncated": False,
    }

    if final_tokens <= max_ctx:
        return result

    # Need to trim: keep system messages + last user message, trim from oldest
    log.warning(
        "Context overflow: %d tokens > %d limit (model=%s, file_tokens=%d). Trimming messages.",
        final_tokens,
        max_ctx,
        model_id,
        file_tokens,
    )

    system_msgs = [m for m in messages if m.get("role") == "system"]
    other_msgs = [m for m in messages if m.get("role") != "system"]

    if not other_msgs:
        result["estimated_tokens"] = final_tokens
        return result

    # Always keep the last message (user's current input)
    last_msg = other_msgs[-1]
    middle_msgs = other_msgs[:-1]

    # Start with system + last message
    trimmed = system_msgs + [last_msg]
    current_tokens = estimate_message_tokens(trimmed, model_id, files)

    # If system + last message alone exceed the hard limit,
    # truncate the last message content to fit.
    if current_tokens > max_ctx:
        sys_tokens = estimate_message_tokens(system_msgs, model_id) if system_msgs else 0
        available_for_last = max(0, max_ctx - sys_tokens - file_tokens)
        last_msg = _truncate_message_content(last_msg, available_for_last, model_id)
        trimmed = system_msgs + [last_msg]
        current_tokens = estimate_message_tokens(trimmed, model_id, files)

        # If STILL over (system messages themselves are too large), truncate system too
        if current_tokens > max_ctx and system_msgs:
            last_tokens = estimate_message_tokens([last_msg], model_id)
            available_for_sys = max(0, max_ctx - last_tokens - file_tokens)
            # Truncate each system message proportionally
            truncated_sys = []
            sys_used = 0
            for sm in system_msgs:
                sm_tokens = estimate_message_tokens([sm], model_id)
                remaining = max(0, available_for_sys - sys_used)
                if remaining <= 0:
                    continue
                if sm_tokens > remaining:
                    truncated_sys.append(
                        _truncate_message_content(sm, remaining, model_id)
                    )
                    sys_used += remaining
                else:
                    truncated_sys.append(sm)
                    sys_used += sm_tokens
            system_msgs = truncated_sys
            trimmed = system_msgs + [last_msg]
            current_tokens = estimate_message_tokens(trimmed, model_id, files)

        log.warning(
            "Base messages exceeded hard limit; truncated to ~%d tokens",
            current_tokens,
        )

    # Add messages from most recent backward until budget is reached
    kept_middle = []
    for msg in reversed(middle_msgs):
        msg_tokens = estimate_message_tokens([msg], model_id)
        if current_tokens + msg_tokens <= max_ctx:
            kept_middle.insert(0, msg)
            current_tokens += msg_tokens
        else:
            break

    trimmed = system_msgs + kept_middle + [last_msg]
    result["messages"] = trimmed
    result["estimated_tokens"] = current_tokens
    result["truncated"] = True

    log.info(
        "Trimmed from %d to %d messages, %d -> %d tokens",
        len(messages),
        len(trimmed),
        final_tokens,
        current_tokens,
    )

    return result
