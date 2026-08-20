from __future__ import annotations

import asyncio
import copy
import json
import time
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

from fastapi import HTTPException, Request, status
from fastapi.responses import StreamingResponse

from open_webui.models.agents import (
    ACTIVE_RUN_STATUSES,
    TERMINAL_RUN_STATUSES,
    AgentEventModel,
    AgentRunModel,
    Agents,
)
from open_webui.utils.agent_events import wait_for_agent_event
from open_webui.utils.response import USAGE_COST_KEYS

_ACTIVE_POLL_INTERVAL_SECONDS = 0.08
_DISCONNECT_POLL_INTERVAL_SECONDS = 0.2
_QUEUED_FAST_POLLS = 6
_QUEUED_BASE_INTERVAL_SECONDS = 0.16
_QUEUED_MAX_INTERVAL_SECONDS = 1.0
_STATUS_REFRESH_SECONDS = 1.0
_KEEPALIVE_SECONDS = 15.0


def _json(value: dict) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _sse(value: dict) -> str:
    return f"data: {_json(value)}\n\n"


def _error_message(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("message") or value.get("detail") or value)
    return str(value or "Wanglab Harness request failed")


def _nonnegative_int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError, OverflowError):
        return 0


def _usage(value: Any) -> dict:
    source = value if isinstance(value, dict) else {}
    if not source:
        return {}
    prompt_details = source.get("prompt_tokens_details")
    prompt_details = prompt_details if isinstance(prompt_details, dict) else {}
    completion_details = source.get("completion_tokens_details")
    completion_details = completion_details if isinstance(completion_details, dict) else {}
    usage = {}
    prompt_value = source.get("prompt_tokens", source.get("input_tokens"))
    completion_value = source.get("completion_tokens", source.get("output_tokens"))
    total_value = source.get("total_tokens")
    if prompt_value is not None:
        usage["prompt_tokens"] = _nonnegative_int(prompt_value)
    if completion_value is not None:
        usage["completion_tokens"] = _nonnegative_int(completion_value)
    if total_value is not None:
        usage["total_tokens"] = _nonnegative_int(total_value)
    cache_read_tokens = _nonnegative_int(
        source.get("cache_read_tokens") or prompt_details.get("cached_tokens")
    )
    cache_write_tokens = _nonnegative_int(
        source.get("cache_write_tokens")
        or prompt_details.get("cached_tokens_write")
    )
    reasoning_tokens = _nonnegative_int(
        source.get("reasoning_tokens")
        or completion_details.get("reasoning_tokens")
    )
    if prompt_details or cache_read_tokens or cache_write_tokens:
        usage["prompt_tokens_details"] = {
            "cached_tokens": cache_read_tokens,
            "cached_tokens_write": cache_write_tokens,
        }
    if completion_details or reasoning_tokens:
        usage["completion_tokens_details"] = {
            "reasoning_tokens": reasoning_tokens,
        }
    for key in (
        "uncached_input_tokens",
        "cache_read_tokens",
        "cache_write_tokens",
        "reasoning_tokens",
        "cache_hit_ratio",
        "tokens_per_second",
        "time_to_first_token_ms",
        "first_token_ms",
        "agent_turns",
        "agent_steps",
        "llm_time_ms",
        "tool_time_ms",
    ):
        if key in source:
            usage[key] = source[key]
    for key in USAGE_COST_KEYS:
        if key in source:
            usage[key] = source[key]
    for key in (
        "provider_usage",
        "new_api_quota",
        "new_api_quota_per_unit",
        "new_api_request_id",
        "new_api_billing_source",
        "new_api_other",
        "new_api_billing_pending",
    ):
        if key in source:
            usage[key] = copy.deepcopy(source[key])
    return usage


@dataclass
class _ResponseState:
    run_id: str
    content: str = ""
    reasoning_content: str = ""
    usage: dict = field(default_factory=dict)
    finish_reason: str = "stop"
    tool_calls: list[dict] = field(default_factory=list)
    completed: bool = False

    def apply(self, event: AgentEventModel) -> tuple[str, str]:
        if event.run_id != self.run_id:
            return "", ""
        data = event.data if isinstance(event.data, dict) else {}
        if event.type == "response.delta":
            content_delta = str(data.get("content") or "")
            reasoning_delta = str(data.get("reasoning_content") or "")
            if "content_snapshot" in data or data.get("replace_content") is True:
                replacement = str(data.get("content_snapshot") or content_delta)
                content_delta = (
                    replacement[len(self.content) :]
                    if replacement.startswith(self.content)
                    else ""
                )
                self.content = replacement
            else:
                self.content += content_delta
            if (
                "reasoning_content_snapshot" in data
                or data.get("replace_reasoning_content") is True
            ):
                replacement = str(
                    data.get("reasoning_content_snapshot") or reasoning_delta
                )
                reasoning_delta = (
                    replacement[len(self.reasoning_content) :]
                    if replacement.startswith(self.reasoning_content)
                    else ""
                )
                self.reasoning_content = replacement
            else:
                self.reasoning_content += reasoning_delta
            return content_delta, reasoning_delta
        if event.type == "response.completed":
            final_content = str(
                data["content"] if "content" in data else self.content
            )
            final_reasoning = str(
                data["reasoning_content"]
                if "reasoning_content" in data
                else self.reasoning_content
            )
            content_delta = (
                final_content[len(self.content) :]
                if final_content.startswith(self.content)
                else ""
            )
            reasoning_delta = (
                final_reasoning[len(self.reasoning_content) :]
                if final_reasoning.startswith(self.reasoning_content)
                else ""
            )
            self.content = final_content
            self.reasoning_content = final_reasoning
            self.usage = _usage(data.get("usage"))
            self.finish_reason = str(data.get("finish_reason") or "stop")
            raw_tool_calls = data.get("tool_calls")
            self.tool_calls = [
                copy.deepcopy(item)
                for item in raw_tool_calls
                if isinstance(item, dict)
            ] if isinstance(raw_tool_calls, list) else []
            self.completed = True
            return content_delta, reasoning_delta
        if event.type in {"run.failed", "run.interrupted", "host.agent.failed"}:
            raise RuntimeError(_error_message(data.get("error") or data))
        if event.type == "run.cancelled":
            raise asyncio.CancelledError
        if event.type == "run.completed" and not self.completed:
            raise RuntimeError(
                "Wanglab Harness completed without a response.completed event"
            )
        return "", ""


@dataclass
class _RunPollState:
    status: str
    queued_polls: int = 0
    last_status_refresh: float = field(default_factory=time.monotonic)

    def queued_delay(self) -> float:
        if self.queued_polls < _QUEUED_FAST_POLLS:
            return _ACTIVE_POLL_INTERVAL_SECONDS
        exponent = (self.queued_polls - _QUEUED_FAST_POLLS) // 3
        return min(
            _QUEUED_MAX_INTERVAL_SECONDS,
            _QUEUED_BASE_INTERVAL_SECONDS * (2**exponent),
        )

    def observed(self, events: list[AgentEventModel]) -> None:
        if events and self.status == "queued":
            self.status = "running"
        if events:
            self.queued_polls = 0

    def update(self, run: AgentRunModel) -> None:
        self.status = run.status
        self.last_status_refresh = time.monotonic()
        if run.status != "queued":
            self.queued_polls = 0

    def status_refresh_due(self) -> bool:
        return time.monotonic() - self.last_status_refresh >= _STATUS_REFRESH_SECONDS


async def _wait_for_poll(request: Request, delay: float) -> None:
    deadline = time.monotonic() + max(0.0, delay)
    while True:
        if await request.is_disconnected():
            raise asyncio.CancelledError
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        await asyncio.sleep(min(_DISCONNECT_POLL_INTERVAL_SECONDS, remaining))


async def _wait_for_run_event(request: Request, run_id: str, delay: float) -> None:
    """Prefer a same-process event hint, with the normal polling fallback."""

    await wait_for_agent_event(run_id, delay)
    if await request.is_disconnected():
        raise asyncio.CancelledError


async def _refresh_run(run: AgentRunModel, poll: _RunPollState) -> AgentRunModel:
    current = await asyncio.to_thread(Agents.get_run, run.id)
    if current is None:
        raise RuntimeError("Wanglab Harness run disappeared")
    poll.update(current)
    return current


def _raise_for_terminal_run(run: AgentRunModel) -> None:
    if run.status == "cancelled":
        raise asyncio.CancelledError
    if run.status == "failed":
        raise RuntimeError(_error_message(run.error))
    if run.status == "completed":
        raise RuntimeError("Wanglab Harness completed without a response")


async def _event_pages(
    run: AgentRunModel, after_seq: int
) -> tuple[list[AgentEventModel], int]:
    events: list[AgentEventModel] = []
    cursor = after_seq
    while True:
        page, has_more = await asyncio.to_thread(
            Agents.list_events,
            run.session_id,
            user_id=run.user_id,
            after_seq=cursor,
            limit=500,
        )
        if not page:
            return events, cursor
        events.extend(page)
        cursor = page[-1].seq
        if not has_more:
            return events, cursor


async def _wait_for_response(request: Request, run: AgentRunModel) -> _ResponseState:
    state = _ResponseState(run_id=run.id)
    poll = _RunPollState(status=run.status)
    cursor = -1
    while not state.completed:
        current = None
        if poll.status == "queued":
            await _wait_for_poll(request, poll.queued_delay())
            poll.queued_polls += 1
            current = await _refresh_run(run, poll)
            if current.status == "queued":
                continue

        events, cursor = await _event_pages(run, cursor)
        poll.observed(events)
        for event in events:
            state.apply(event)
        if state.completed:
            break
        if current is None and poll.status_refresh_due():
            current = await _refresh_run(run, poll)
        if current is not None and current.status in TERMINAL_RUN_STATUSES:
            _raise_for_terminal_run(current)
        await _wait_for_run_event(request, run.id, _ACTIVE_POLL_INTERVAL_SECONDS)
    return state


def _chunk(
    run: AgentRunModel,
    model_id: str,
    delta: dict,
    *,
    finish_reason: str | None = None,
    usage: dict | None = None,
) -> dict:
    value = {
        "id": run.message_id,
        "object": "chat.completion.chunk",
        "created": run.created_at // 1000,
        "model": model_id,
        "choices": [
            {
                "index": 0,
                "delta": delta,
                "logprobs": None,
                "finish_reason": finish_reason,
            }
        ],
    }
    if usage is not None:
        value["usage"] = usage
    return value


def _usage_chunk(run: AgentRunModel, model_id: str, usage: dict) -> dict:
    return {
        "id": run.message_id,
        "object": "chat.completion.chunk",
        "created": run.created_at // 1000,
        "model": model_id,
        "choices": [],
        "usage": usage,
    }


async def _stream_response(
    request: Request,
    run: AgentRunModel,
    model_id: str,
    include_usage: bool,
) -> AsyncIterator[str]:
    state = _ResponseState(run_id=run.id)
    poll = _RunPollState(status=run.status)
    cursor = -1
    last_keepalive = time.monotonic()
    try:
        yield _sse(_chunk(run, model_id, {"role": "assistant", "content": ""}))
        while not state.completed:
            current = None
            if poll.status == "queued":
                await _wait_for_poll(request, poll.queued_delay())
                poll.queued_polls += 1
                current = await _refresh_run(run, poll)
                if current.status == "queued":
                    now = time.monotonic()
                    if now - last_keepalive >= _KEEPALIVE_SECONDS:
                        yield ": keep-alive\n\n"
                        last_keepalive = now
                    continue

            events, cursor = await _event_pages(run, cursor)
            poll.observed(events)
            for event in events:
                content, reasoning = state.apply(event)
                if content or reasoning:
                    delta: dict[str, str] = {}
                    if content:
                        delta["content"] = content
                    if reasoning:
                        delta["reasoning_content"] = reasoning
                    yield _sse(_chunk(run, model_id, delta))
            if state.completed:
                break
            if current is None and poll.status_refresh_due():
                current = await _refresh_run(run, poll)
            if current is not None and current.status in TERMINAL_RUN_STATUSES:
                _raise_for_terminal_run(current)
            now = time.monotonic()
            if now - last_keepalive >= _KEEPALIVE_SECONDS:
                yield ": keep-alive\n\n"
                last_keepalive = now
            await _wait_for_run_event(request, run.id, _ACTIVE_POLL_INTERVAL_SECONDS)

        for index, call in enumerate(state.tool_calls):
            function = call.get("function") if isinstance(call.get("function"), dict) else {}
            yield _sse(
                _chunk(
                    run,
                    model_id,
                    {
                        "tool_calls": [
                            {
                                "index": index,
                                "id": str(call.get("id") or call.get("call_id") or ""),
                                "type": "function",
                                "function": {
                                    "name": str(function.get("name") or call.get("name") or ""),
                                    "arguments": str(function.get("arguments") or call.get("arguments") or ""),
                                },
                            }
                        ]
                    },
                )
            )
        yield _sse(
            _chunk(
                run,
                model_id,
                {},
                finish_reason=state.finish_reason,
            )
        )
        if include_usage:
            yield _sse(_usage_chunk(run, model_id, state.usage))
        yield "data: [DONE]\n\n"
    except Exception as error:
        yield _sse(
            {
                "error": {
                    "message": _error_message(error),
                    "type": "agent_runtime_error",
                    "code": "agent_runtime_failed",
                }
            }
        )
        yield "data: [DONE]\n\n"


async def agent_api_completion_response(
    request: Request,
    run: AgentRunModel,
    *,
    model_id: str,
    stream: bool,
    include_usage: bool = False,
):
    if stream:
        return StreamingResponse(
            _stream_response(request, run, model_id, include_usage),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    try:
        result = await _wait_for_response(request, run)
    except asyncio.CancelledError:
        raise
    except Exception as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=_error_message(error),
        ) from error

    message = {"role": "assistant", "content": result.content or None}
    if result.reasoning_content:
        message["reasoning_content"] = result.reasoning_content
    if result.tool_calls:
        message["tool_calls"] = result.tool_calls
    return {
        "id": run.message_id,
        "object": "chat.completion",
        "created": run.created_at // 1000,
        "model": model_id,
        "choices": [
            {
                "index": 0,
                "message": message,
                "logprobs": None,
                "finish_reason": result.finish_reason,
            }
        ],
        "usage": result.usage,
    }
