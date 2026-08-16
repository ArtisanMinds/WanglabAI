import copy
import json
import logging
import re
import time
from collections import Counter
from typing import Any, Optional

from starlette.responses import JSONResponse, Response, StreamingResponse

from open_webui.env import (
    AGENT_CONTEXT_COMPACTION,
    AGENT_CONTEXT_KEEP_RECENT_MESSAGES,
    AGENT_CONTEXT_SUMMARY_MAX_TOKENS,
    AGENT_CONTEXT_TRIGGER_RATIO,
)
from open_webui.models.agents import Agents
from open_webui.utils.agent_runtime import (
    agent_lease_kwargs,
    encrypt_json,
    next_provider_step,
    record_provider_completed,
    record_provider_failed,
)
from open_webui.utils.chat import generate_chat_completion
from open_webui.utils.context_budget import estimate_message_tokens
from open_webui.utils.context_limits import get_context_limits
from open_webui.utils.misc import convert_output_to_messages
from open_webui.utils.response import normalize_usage

log = logging.getLogger(__name__)

CHECKPOINT_PREAMBLE = (
    "This is an automatically generated checkpoint condensing an earlier span "
    "of the conversation to free up context. Treat the captured context as "
    "established background and build on it without restating it. Continue the "
    "task directly from the messages that follow, without acknowledging this "
    "checkpoint."
)

SUMMARY_INSTRUCTION = """You are acting as a context compaction engine for an AI assistant. Condense the conversation above into a checkpoint that another model can use to continue the work without losing essential context.

Use terse, factual bullets under exactly these headings:

## Primary Request and Intent
## Key Technical Concepts
## Files, Data, and Commands
## Decisions and Constraints
## Errors and Fixes
## Current Work
## Pending Work
## Critical Context

Preserve exact identifiers, paths, commands, numeric limits, unresolved requests, user corrections, and important tool results. Remove repetition and obsolete intermediate reasoning. If an older checkpoint is present, consolidate it with newer facts instead of copying it verbatim. Output only the checkpoint."""

TOOL_RESULT_PRUNE_MARKER = "\n\n[... tool result middle pruned ...]\n\n"

CONTEXT_OVERFLOW_CODES = {
    "context_length_exceeded",
    "context_window_exceeded",
    "model_context_window_exceeded",
    "prompt_too_long",
}

CONTEXT_OVERFLOW_PATTERNS = tuple(
    re.compile(pattern, re.IGNORECASE | re.DOTALL)
    for pattern in (
        r"\bmaximum context (?:length|window)\b",
        r"\bcontext (?:length|window)(?: (?:has been|was))? exceeded\b",
        r"\bcontext[-_ ](?:length|window)[-_ ](?:exceeded|overflow(?:ed)?)\b",
        r"\bexceeds? (?:this |the )?(?:model(?:'s)? )?context window\b",
        r"\bprompt is too long\b",
        r"\btoo many (?:input |prompt )?tokens\b",
        r"\b(?:input|prompt|request) (?:is )?too (?:long|large) for (?:this|the) model\b",
        r"\b(?:input|prompt|request) (?:is )?too large for (?:the )?model context\b",
        r"\binput token count\b.{0,160}\bexceeds?\b.{0,160}\bmaximum\b",
        r"\binput (?:length|tokens?)\b.{0,160}\bexceeds?\b.{0,160}\bcontext\b",
    )
)


def _response_error_payload(value: Any) -> tuple[Optional[int], Any, bool]:
    status_code = getattr(value, "status_code", None)
    is_exception = isinstance(value, BaseException)

    if isinstance(value, Response):
        body = getattr(value, "body", b"")
        if isinstance(body, bytes):
            text = body.decode("utf-8", "replace")
        else:
            text = str(body or "")
        try:
            value = json.loads(text)
        except json.JSONDecodeError:
            value = text
    elif is_exception:
        detail = getattr(value, "detail", None)
        value = detail if detail is not None else str(value)

    if status_code is None and isinstance(value, dict):
        error_value = value.get("error", value)
        if isinstance(error_value, dict) and isinstance(error_value.get("code"), int):
            status_code = error_value["code"]

    is_error = is_exception or (isinstance(status_code, int) and status_code >= 400)
    if isinstance(value, dict) and "error" in value:
        value = value["error"]
        is_error = True
    elif isinstance(value, dict) and value.get("type") == "error":
        is_error = True

    return status_code, value, is_error


def _structured_error_codes(value: Any) -> set[str]:
    codes: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            if key in {"code", "type", "status", "reason"} and isinstance(item, str):
                codes.add(item.strip().lower())
            codes.update(_structured_error_codes(item))
    elif isinstance(value, list):
        for item in value:
            codes.update(_structured_error_codes(item))
    return codes


def context_overflow_error_message(value: Any) -> str:
    _, payload, _ = _response_error_payload(value)
    if isinstance(payload, str):
        return payload
    try:
        return json.dumps(payload, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(payload)


def is_context_overflow_error(value: Any) -> bool:
    """Return true only for an explicit provider context-window rejection."""
    status_code, payload, is_error = _response_error_payload(value)
    if not is_error:
        return False
    if isinstance(status_code, int) and status_code not in {400, 413, 422}:
        return False

    if _structured_error_codes(payload) & CONTEXT_OVERFLOW_CODES:
        return True

    message = context_overflow_error_message(payload)
    return any(pattern.search(message) for pattern in CONTEXT_OVERFLOW_PATTERNS)


def _clean_provider_message(message: dict) -> dict:
    allowed = {
        "role",
        "content",
        "name",
        "tool_call_id",
        "tool_calls",
        "function_call",
        "provider_response_id",
    }
    return {
        key: copy.deepcopy(value) for key, value in message.items() if key in allowed
    }


def _provider_messages(messages: list[dict]) -> list[dict]:
    result: list[dict] = []
    for message in messages:
        if message.get("role") == "assistant" and message.get("output"):
            converted = convert_output_to_messages(message["output"], raw=True)
            if converted:
                result.extend(_clean_provider_message(item) for item in converted)
                continue
        result.append(_clean_provider_message(message))
    return result


def _prune_large_tool_results(messages: list[dict]) -> list[dict]:
    result = copy.deepcopy(messages)
    for message in result:
        if message.get("role") != "tool":
            continue
        content = message.get("content")
        if not isinstance(content, str) or len(content) <= 8192:
            continue
        message["content"] = content[:4096] + TOOL_RESULT_PRUNE_MARKER + content[-1024:]
    return result


def _checkpoint_message(summary: str) -> dict:
    return {
        "role": "user",
        "content": f"{CHECKPOINT_PREAMBLE}\n\n<compacted-summary>\n{summary}\n</compacted-summary>",
    }


def _has_applied_checkpoint(messages: list[dict], state: dict) -> bool:
    summary = state.get("summary")
    if not isinstance(summary, str):
        return False
    expected = _checkpoint_message(summary)
    return any(
        message.get("role") == expected["role"]
        and message.get("content") == expected["content"]
        for message in messages
    )


def apply_context_checkpoint(
    messages: list[dict], state: Optional[dict]
) -> tuple[list[dict], bool]:
    if not state or not isinstance(state.get("summary"), str):
        return messages, False
    if _has_applied_checkpoint(messages, state):
        return messages, True
    through_message_id = state.get("through_message_id")
    if not through_message_id:
        return messages, False

    boundary = next(
        (
            index
            for index, message in enumerate(messages)
            if message.get("id") == through_message_id
        ),
        None,
    )
    if boundary is None:
        return messages, False

    source_message_ids = state.get("source_message_ids")
    if isinstance(source_message_ids, list) and source_message_ids:
        expected_ids = [
            str(message_id) for message_id in source_message_ids if message_id
        ]
        current_ids = [
            str(message["id"])
            for message in messages[: boundary + 1]
            if message.get("role") != "system" and message.get("id")
        ]
        if not expected_ids or current_ids != expected_ids:
            return messages, False

    system_messages = [
        copy.deepcopy(message)
        for message in messages
        if message.get("role") == "system"
    ]
    tail = [
        copy.deepcopy(message)
        for message in messages[boundary + 1 :]
        if message.get("role") != "system"
    ]
    return [*system_messages, _checkpoint_message(state["summary"]), *tail], True


def _response_dict(response: Any) -> Optional[dict]:
    if isinstance(response, list) and len(response) == 1:
        response = response[0]
    if isinstance(response, dict):
        return response
    if isinstance(response, JSONResponse):
        body = response.body
        if isinstance(body, bytes):
            try:
                value = json.loads(body.decode("utf-8", "replace"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return None
            return value if isinstance(value, dict) else None
    return None


def _text_from_response(data: dict) -> str:
    choices = data.get("choices") or []
    if choices and isinstance(choices[0], dict):
        message = choices[0].get("message") or {}
        content = message.get("content") or message.get("reasoning_content")
        if isinstance(content, str):
            return content.strip()

    texts: list[str] = []
    for item in data.get("output") or []:
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        for part in item.get("content") or []:
            if isinstance(part, dict) and part.get("type") in {"output_text", "text"}:
                text = part.get("text")
                if isinstance(text, str):
                    texts.append(text)
    return "".join(texts).strip()


def _select_compaction_region(
    messages: list[dict], keep_recent: int
) -> tuple[list[dict], list[dict], Optional[str], list[str]]:
    system_messages = [
        message for message in messages if message.get("role") == "system"
    ]
    conversation = [message for message in messages if message.get("role") != "system"]
    latest_allowed_cut = len(conversation) - keep_recent
    if latest_allowed_cut <= 0:
        return [], messages, None, []

    balanced_cuts = _tool_pairing_balanced_cuts(conversation)
    eligible_cuts = [
        cut
        for cut in balanced_cuts
        if cut <= latest_allowed_cut and conversation[cut - 1].get("id")
    ]
    if not eligible_cuts:
        return [], messages, None, []

    assistant_cuts = [
        cut for cut in eligible_cuts if conversation[cut - 1].get("role") == "assistant"
    ]
    split = max(assistant_cuts or eligible_cuts)
    prefix = conversation[:split]
    source_ids = [
        str(message["id"])
        for message in prefix
        if isinstance(message.get("id"), str) and message.get("id")
    ]
    if not source_ids:
        return [], messages, None, []

    through_message_id = source_ids[-1]
    tail = conversation[split:]
    return (
        [*system_messages, *prefix],
        [*system_messages, *tail],
        through_message_id,
        source_ids,
    )


def _select_compaction_region_for_attempt(
    messages: list[dict], *, force: bool
) -> tuple[list[dict], list[dict], Optional[str], list[str]]:
    candidates = [max(1, AGENT_CONTEXT_KEEP_RECENT_MESSAGES)]
    if force:
        conversation_count = sum(
            1 for message in messages if message.get("role") != "system"
        )
        candidates.extend(
            [
                max(2, min(candidates[0], conversation_count // 2)),
                2,
                1,
            ]
        )

    for keep_recent in dict.fromkeys(candidates):
        region = _select_compaction_region(messages, keep_recent)
        if region[0] and region[2]:
            return region
    return [], messages, None, []


def _tool_pairing_balanced_cuts(messages: list[dict]) -> list[int]:
    """Return message cuts that do not separate a tool call from its result."""
    pending: Counter[str] = Counter()
    balanced: list[int] = []
    anonymous_calls = 0

    for index, original_message in enumerate(messages):
        for message in _provider_messages([original_message]):
            role = message.get("role")
            if role == "assistant":
                tool_calls = message.get("tool_calls") or []
                if message.get("function_call"):
                    tool_calls = [*tool_calls, message["function_call"]]
                for tool_call in tool_calls:
                    call_id = (
                        str(tool_call.get("id") or "")
                        if isinstance(tool_call, dict)
                        else ""
                    )
                    if call_id:
                        pending[call_id] += 1
                    else:
                        anonymous_calls += 1

                content = message.get("content")
                if isinstance(content, list):
                    for block in content:
                        if (
                            not isinstance(block, dict)
                            or block.get("type") != "tool_use"
                        ):
                            continue
                        call_id = str(block.get("id") or "")
                        if call_id:
                            pending[call_id] += 1
                        else:
                            anonymous_calls += 1

            if role in {"tool", "function"}:
                call_id = str(message.get("tool_call_id") or "")
                if call_id and pending.get(call_id, 0) > 0:
                    pending[call_id] -= 1
                    if pending[call_id] == 0:
                        del pending[call_id]
                elif not call_id and anonymous_calls > 0:
                    anonymous_calls -= 1
                else:
                    return []

            content = message.get("content")
            if role == "user" and isinstance(content, list):
                for block in content:
                    if (
                        not isinstance(block, dict)
                        or block.get("type") != "tool_result"
                    ):
                        continue
                    call_id = str(block.get("tool_use_id") or "")
                    if call_id and pending.get(call_id, 0) > 0:
                        pending[call_id] -= 1
                        if pending[call_id] == 0:
                            del pending[call_id]
                    elif not call_id and anonymous_calls > 0:
                        anonymous_calls -= 1
                    else:
                        return []

        if not pending and anonymous_calls == 0:
            balanced.append(index + 1)

    return balanced


def _compaction_token_estimate(messages: list[dict], model_id: str) -> int:
    serialized = json.dumps(
        messages,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
        default=str,
    )
    return estimate_message_tokens([{"role": "user", "content": serialized}], model_id)


async def maybe_compact_agent_context(
    request,
    form_data: dict,
    user,
    metadata: dict,
    model: dict,
    *,
    force: bool = False,
) -> tuple[dict, Optional[dict]]:
    run_id = metadata.get("agent_run_id")
    session_id = metadata.get("agent_session_id")
    if not AGENT_CONTEXT_COMPACTION or not run_id or not session_id:
        return form_data, None

    session = Agents.get_session(session_id, user_id=user.id)
    if session is None:
        return form_data, None

    messages, checkpoint_applied = apply_context_checkpoint(
        form_data.get("messages") or [], session.context_state
    )
    form_data["messages"] = messages

    model_id = str(form_data.get("model") or "")
    model_meta = (model.get("info") or {}).get("meta") or {}
    if hasattr(model_meta, "model_dump"):
        model_meta = model_meta.model_dump()
    max_context, _ = get_context_limits(model_id, model_meta=model_meta)
    provider_messages = _provider_messages(messages)
    estimated_tokens = estimate_message_tokens(provider_messages, model_id)
    trigger_tokens = max(1, int(max_context * AGENT_CONTEXT_TRIGGER_RATIO))
    metadata["agent_context"] = {
        "checkpoint_applied": checkpoint_applied,
        "version": session.context_version,
        "estimated_tokens": estimated_tokens,
        "trigger_tokens": trigger_tokens,
        "forced": force,
    }
    if (
        metadata.get("_agent_resume_response") or metadata.get("_agent_resume_request")
    ) and not force:
        return form_data, None
    if estimated_tokens < trigger_tokens and not force:
        return form_data, None

    prefix, tail, through_id, source_ids = _select_compaction_region_for_attempt(
        messages, force=force
    )
    if not prefix or not through_id:
        return form_data, None

    prior_source_ids = (
        session.context_state.get("source_message_ids")
        if checkpoint_applied and isinstance(session.context_state, dict)
        else None
    )
    checkpoint_source_ids = list(
        dict.fromkeys(
            [
                str(message_id)
                for message_id in [
                    *(prior_source_ids if isinstance(prior_source_ids, list) else []),
                    *source_ids,
                ]
                if message_id
            ]
        )
    )

    compactable_messages = _prune_large_tool_results(_provider_messages(prefix))
    if len(compactable_messages) < 2:
        return form_data, None

    attempt_id = f"context:{session.context_version + 1}:{through_id}"
    Agents.append_event(
        run_id,
        "context.compaction.started",
        {
            "estimated_tokens": estimated_tokens,
            "trigger_tokens": trigger_tokens,
            "source_message_ids": checkpoint_source_ids,
            "forced": force,
        },
        turn=int(metadata.get("agent_turn") or 1),
        step=int(metadata.get("agent_step") or 0),
        dedupe_key=f"{attempt_id}:started",
        ignorable=True,
        **agent_lease_kwargs(metadata),
    )

    summary_payload = {
        "model": model_id,
        "messages": [
            *compactable_messages,
            {"role": "user", "content": SUMMARY_INSTRUCTION},
        ],
        "stream": False,
        "max_tokens": AGENT_CONTEXT_SUMMARY_MAX_TOKENS,
        "metadata": {
            "user_id": user.id,
            "chat_id": metadata.get("chat_id"),
            "session_id": metadata.get("session_id"),
            "task": "agent-context-compaction",
        },
    }
    provider_call_id, turn, step = next_provider_step(
        metadata,
        purpose="context-compaction",
        request_payload=summary_payload,
    )

    try:
        response = await generate_chat_completion(
            request,
            summary_payload,
            user,
            bypass_system_prompt=True,
        )
        if isinstance(response, StreamingResponse):
            raise RuntimeError("Context summarizer returned an unexpected stream")
        response_data = _response_dict(response)
        if not response_data:
            raise RuntimeError("Context summarizer returned no JSON response")
        if response_data.get("error"):
            raise RuntimeError(str(response_data["error"]))
        summary = _text_from_response(response_data)
        if not summary:
            raise RuntimeError("Context summarizer returned an empty checkpoint")
    except Exception as error:
        record_provider_failed(
            metadata,
            provider_call_id=provider_call_id,
            turn=turn,
            step=step,
            error=str(error),
        )
        Agents.append_event(
            run_id,
            "context.compaction.failed",
            {
                "message": str(error),
                "source_message_ids": checkpoint_source_ids,
            },
            turn=turn,
            step=step,
            dedupe_key=f"{attempt_id}:failed",
            ignorable=True,
            **agent_lease_kwargs(metadata),
        )
        log.warning("Agent context compaction failed: %s", error)
        return form_data, {"status": "failed", "message": str(error)}

    usage = normalize_usage(response_data.get("usage") or {})
    provider_response_id = response_data.get(
        "provider_response_id"
    ) or response_data.get("id")
    record_provider_completed(
        metadata,
        provider_call_id=provider_call_id,
        turn=turn,
        step=step,
        usage=usage,
        replay_state=response_data,
        provider_response_id=(
            str(provider_response_id) if provider_response_id is not None else None
        ),
    )

    shadowed_messages = [
        message for message in prefix if message.get("role") != "system"
    ]
    shadowed_tokens = _compaction_token_estimate(
        _provider_messages(shadowed_messages), model_id
    )
    summary_tokens = _compaction_token_estimate(
        [_checkpoint_message(summary)], model_id
    )
    if summary_tokens >= shadowed_tokens:
        message = (
            "Context summary was not smaller than the selected history "
            f"({summary_tokens} >= {shadowed_tokens} estimated tokens)"
        )
        Agents.append_event(
            run_id,
            "context.compaction.failed",
            {
                "message": message,
                "source_message_ids": checkpoint_source_ids,
                "shadowed_tokens": shadowed_tokens,
                "summary_tokens": summary_tokens,
            },
            turn=turn,
            step=step,
            dedupe_key=f"{attempt_id}:failed",
            ignorable=True,
            **agent_lease_kwargs(metadata),
        )
        return form_data, {
            "status": "failed",
            "message": message,
            "shadowed_tokens": shadowed_tokens,
            "summary_tokens": summary_tokens,
        }

    state = {
        "version": 1,
        "summary": summary,
        "through_message_id": through_id,
        "source_message_ids": checkpoint_source_ids,
        "model_id": model_id,
        "estimated_tokens_before": estimated_tokens,
        "shadowed_tokens": shadowed_tokens,
        "summary_tokens": summary_tokens,
        "created_at": int(time.time() * 1000),
    }
    event = Agents.commit_context_checkpoint(
        run_id=run_id,
        state=state,
        expected_version=session.context_version,
        event_data={
            "through_message_id": through_id,
            "source_message_ids": checkpoint_source_ids,
            "estimated_tokens_before": estimated_tokens,
            "shadowed_tokens": shadowed_tokens,
            "summary_tokens": summary_tokens,
            "summary": summary,
            "usage": usage,
            **(
                {"provider_response_id": str(provider_response_id)}
                if provider_response_id is not None
                else {}
            ),
        },
        replay_state=encrypt_json(response_data),
        dedupe_key=f"{attempt_id}:completed",
        **agent_lease_kwargs(metadata),
    )
    if event is None:
        latest = Agents.get_session(session_id, user_id=user.id)
        if latest is not None:
            form_data["messages"], _ = apply_context_checkpoint(
                messages, latest.context_state
            )
        return form_data, {"status": "superseded"}

    tail_system = [message for message in tail if message.get("role") == "system"]
    tail_conversation = [message for message in tail if message.get("role") != "system"]
    form_data["messages"] = [
        *tail_system,
        _checkpoint_message(summary),
        *tail_conversation,
    ]
    metadata["agent_context"] = {
        "checkpoint_applied": True,
        "version": session.context_version + 1,
        "estimated_tokens": estimated_tokens,
        "trigger_tokens": trigger_tokens,
        "event_seq": event.seq,
        "forced": force,
    }
    return form_data, {
        "status": "completed",
        "event_seq": event.seq,
        "source_messages": len(checkpoint_source_ids),
    }
