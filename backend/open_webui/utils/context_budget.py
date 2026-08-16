"""
Context budget preflight checker.

Two-stage approach:
  Stage 1: Before source injection — truncate file/source content to fit budget.
  Stage 2: After source injection — verify final messages fit, trim history if needed.
"""

import logging
from typing import Tuple, Dict, Any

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


def truncate_sources(
    model_id: str,
    messages: list,
    sources: list,
    files: list[dict] | None = None,
    model_meta: dict | None = None,
) -> Tuple[list, Dict[str, Any]]:
    """
    Stage 1: Truncate file/source content to fit within the model's context budget.

    Calculates: budget = max_context - existing_message_tokens
    Then allocates the remaining budget to source documents, truncating as needed.

    Returns a tuple of:
      - the (possibly truncated) sources list
      - a breakdown dict with per-source token info and truncation status
    """
    max_ctx, _ = get_context_limits(model_id, model_meta=model_meta)

    # Estimate current message tokens (without sources)
    file_tokens = estimate_files_token_budget(files)
    msg_tokens = estimate_message_tokens(messages, model_id)

    source_budget = max(0, max_ctx - msg_tokens - file_tokens)

    breakdown = {
        "max_context": max_ctx,
        "msg_tokens": msg_tokens,
        "file_tokens": file_tokens,
        "source_budget": source_budget,
        "sources": [],  # per-source info
    }

    if source_budget <= 0:
        log.warning(
            "Context budget exhausted before sources: msg_tokens=%d, file_tokens=%d, max=%d. Dropping all sources.",
            msg_tokens,
            file_tokens,
            max_ctx,
        )
        return [], breakdown

    if not sources:
        return sources, breakdown

    encoder = _get_encoder(model_id)
    used = 0
    result = []

    for source in sources:
        docs = source.get("document", [])
        source_name = ""
        meta_list = source.get("metadata", [])
        if meta_list and isinstance(meta_list, list) and len(meta_list) > 0:
            source_name = meta_list[0].get("name", "") or meta_list[0].get("source", "")

        if not docs:
            result.append(source)
            breakdown["sources"].append({
                "name": source_name,
                "original_tokens": 0,
                "kept_tokens": 0,
                "status": "kept",
            })
            continue

        source_copy = {**source}
        new_docs = []
        source_original = 0
        source_kept = 0
        status = "kept"

        doc_list = docs if isinstance(docs, list) else [docs]
        for doc in doc_list:
            doc_text = doc if isinstance(doc, str) else str(doc)
            doc_tokens = len(encoder.encode(doc_text))
            source_original += doc_tokens
            remaining = source_budget - used

            if remaining <= 0:
                # Only mark as dropped if nothing was kept from this source
                if source_kept == 0:
                    status = "dropped"
                else:
                    status = "truncated"
                break

            if doc_tokens <= remaining:
                new_docs.append(doc)
                used += doc_tokens
                source_kept += doc_tokens
            else:
                truncated_text = _truncate_text_to_budget(doc_text, remaining, encoder)
                kept_tokens = len(encoder.encode(truncated_text))
                if truncated_text:
                    new_docs.append(truncated_text)
                used += kept_tokens
                source_kept += kept_tokens
                status = "truncated"

        source_copy["document"] = new_docs
        result.append(source_copy)
        breakdown["sources"].append({
            "name": source_name,
            "original_tokens": source_original,
            "kept_tokens": source_kept,
            "status": status,
        })

    breakdown["total_source_tokens"] = used

    if used > 0:
        log.info(
            "Source budget: %d/%d tokens used (model=%s, msg_tokens=%d, file_tokens=%d)",
            used,
            source_budget,
            model_id,
            msg_tokens,
            file_tokens,
        )

    return result, breakdown


def verify_and_trim_messages(
    model_id: str,
    messages: list,
    files: list[dict] | None = None,
    model_meta: dict | None = None,
) -> Dict[str, Any]:
    """
    Stage 2: After source injection, verify final messages fit within
    the model's context window. If not, trim oldest non-system messages.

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
