import base64
import copy
import hashlib
import hmac
import json
import logging
import time
import uuid
import zlib
from typing import Any, Optional

from cryptography.fernet import Fernet, InvalidToken

from open_webui.env import (
    AGENT_AUTO_SKILLS,
    AGENT_DEFAULT_TERMINAL_ID,
    AGENT_QUEUE_PREFIX,
    AGENT_RUNTIME_SECRET,
    AGENT_TERMINAL_POLICY_ID,
    AGENT_USER_CPU_CORES,
    AGENT_USER_MEMORY_BYTES,
    AGENT_WORKSPACE_QUOTA_BYTES,
    ENABLE_AGENT_RUNTIME,
    WEBUI_SECRET_KEY,
)
from open_webui.models.agents import Agents, AgentJobModel, AgentRunModel
from open_webui.utils.agent_workspace import (
    ensure_workspace,
    workspace_key,
    workspace_limits,
    workspace_project_id,
)
from open_webui.utils.response import merge_usage, normalize_usage

log = logging.getLogger(__name__)

_RESUME_CURSOR_UNSET = object()

AGENT_QUEUE_KEY = f"{AGENT_QUEUE_PREFIX}:queue"
AGENT_CANCEL_CHANNEL = f"{AGENT_QUEUE_PREFIX}:cancel"
AGENT_WAKE_CHANNEL = f"{AGENT_QUEUE_PREFIX}:wake"


def is_image_model(model: Optional[dict]) -> bool:
    model = model or {}
    meta = (model.get("info") or {}).get("meta") or {}
    capabilities = meta.get("capabilities") or {}
    return bool(
        capabilities.get("is_image_model")
        or capabilities.get("image_generation")
        or model.get("type") in {"image", "image_generation"}
    )


def protocol_for_model(model: Optional[dict]) -> str:
    api_type = str(
        (model or {}).get("api_type")
        or ((model or {}).get("openai") or {}).get("api_type")
        or (((model or {}).get("info") or {}).get("meta") or {}).get("api_type")
        or ""
    ).lower()
    return {
        "responses": "openai-responses",
        "anthropic": "anthropic-messages",
        "gemini": "gemini-content",
    }.get(api_type, "openai-completions")


def should_use_agent_runtime(
    *, model: Optional[dict], chat_id: Optional[str], message_id: Optional[str]
) -> bool:
    return bool(
        ENABLE_AGENT_RUNTIME
        and chat_id
        and message_id
        and not str(chat_id).startswith("local:")
        and not is_image_model(model)
    )


def _json_value(value: Any) -> Any:
    try:
        return json.loads(json.dumps(value, ensure_ascii=False, default=str))
    except Exception:
        return str(value)


def _canonical_tool_arguments(arguments: Any) -> str:
    if isinstance(arguments, str):
        try:
            value = json.loads(arguments)
        except (json.JSONDecodeError, TypeError):
            value = arguments.strip()
    else:
        value = arguments
    return json.dumps(
        _json_value(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def stable_tool_call_id(
    metadata: dict,
    *,
    name: str,
    call_id: Optional[str],
    arguments: Any,
    call_index: int,
) -> str:
    """Return the provider ID or a deterministic replacement for missing IDs."""
    if call_id:
        return str(call_id)
    turn = int(metadata.get("agent_turn") or 1)
    step = int(metadata.get("agent_step") or 0)
    canonical_arguments = _canonical_tool_arguments(arguments)
    digest = hashlib.sha256(
        f"{turn}:{step}:{call_index}:{name}:{canonical_arguments}".encode("utf-8")
    ).hexdigest()
    return f"call_{digest[:24]}"


def tool_idempotency_key(metadata: dict, *, call_id: str, call_index: int) -> str:
    turn = int(metadata.get("agent_turn") or 1)
    step = int(metadata.get("agent_step") or 0)
    return f"tool:{turn}:{step}:{max(0, int(call_index))}:{call_id}"


def _agent_usage(metadata: dict) -> dict:
    usage = metadata.get("_agent_cumulative_usage")
    if isinstance(usage, dict):
        return normalize_usage(usage)
    run_id = metadata.get("agent_run_id")
    usage = Agents.usage_totals(run_id) if run_id else {}
    normalized = normalize_usage(usage)
    metadata["_agent_cumulative_usage"] = normalized
    return normalized


def _replay_state_with_usage(replay_state: Any, cumulative_usage: dict) -> Any:
    if replay_state is None:
        return None
    if isinstance(replay_state, dict):
        state = copy.deepcopy(replay_state)
        state["cumulative_usage"] = copy.deepcopy(cumulative_usage)
        return state
    return {
        "response": _json_value(replay_state),
        "cumulative_usage": copy.deepcopy(cumulative_usage),
    }


def _secret_bytes() -> bytes:
    secret = AGENT_RUNTIME_SECRET or WEBUI_SECRET_KEY or "wanglab-agent-runtime-local"
    return str(secret).encode("utf-8")


def _fernet() -> Fernet:
    key = base64.urlsafe_b64encode(hashlib.sha256(_secret_bytes()).digest())
    return Fernet(key)


def encrypt_json(value: Any) -> str:
    payload = json.dumps(
        _json_value(value), ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    compressed = zlib.compress(payload, level=6)
    encoded = b"Z1" + compressed if len(compressed) < len(payload) else b"J1" + payload
    return _fernet().encrypt(encoded).decode("ascii")


def decrypt_json(token: str) -> Any:
    try:
        payload = _fernet().decrypt(token.encode("ascii"))
    except (InvalidToken, ValueError, TypeError) as error:
        raise ValueError("Invalid agent runtime payload") from error
    if payload.startswith(b"Z1"):
        try:
            payload = zlib.decompress(payload[2:])
        except zlib.error as error:
            raise ValueError("Invalid compressed agent runtime payload") from error
    elif payload.startswith(b"J1"):
        payload = payload[2:]
    # Tokens written before compression support contain raw JSON.
    return json.loads(payload.decode("utf-8"))


def internal_runtime_token() -> str:
    return hmac.new(
        _secret_bytes(), b"wanglab-agent-runtime-v1", hashlib.sha256
    ).hexdigest()


def verify_internal_runtime_token(token: str) -> bool:
    return hmac.compare_digest(str(token or ""), internal_runtime_token())


def agent_lease_kwargs(metadata: dict) -> dict:
    owner = metadata.get("agent_lease_owner")
    generation = metadata.get("agent_lease_generation")
    if owner and generation is not None:
        return {
            "lease_owner": str(owner),
            "lease_generation": int(generation),
        }
    return {}


def prepare_agent_run(
    *,
    user_id: str,
    chat_id: str,
    message_id: str,
    model_id: str,
    model: dict,
    form_data: dict,
    metadata: dict,
    background_tasks: Optional[dict] = None,
    oauth_session_id: Optional[str] = None,
) -> tuple[AgentRunModel, bool]:
    ensure_workspace(user_id)
    workspace_id = workspace_key(user_id)
    workspace = Agents.get_or_create_workspace(
        workspace_id=workspace_id,
        user_id=user_id,
        terminal_id=metadata.get("terminal_id") or AGENT_DEFAULT_TERMINAL_ID or None,
        policy_id=AGENT_TERMINAL_POLICY_ID,
        project_id=workspace_project_id(user_id),
        quota_bytes=AGENT_WORKSPACE_QUOTA_BYTES,
        cpu_limit=str(AGENT_USER_CPU_CORES),
        memory_limit=str(AGENT_USER_MEMORY_BYTES),
    )
    protocol = protocol_for_model(model)
    agent_session = Agents.get_or_create_session(
        user_id=user_id,
        chat_id=chat_id,
        model_id=model_id,
        protocol=protocol,
        workspace_id=workspace.id,
    )
    encrypted_payload = encrypt_json(
        {
            "version": 1,
            "form_data": form_data,
            "metadata": metadata,
            "model_id": model_id,
            "background_tasks": background_tasks or {},
            "oauth_session_id": oauth_session_id,
        }
    )
    run, created = Agents.create_run(
        session_id=agent_session.id,
        user_id=user_id,
        chat_id=chat_id,
        message_id=message_id,
        model_id=model_id,
        protocol=protocol,
        request_payload=encrypted_payload,
        config={
            "workspace_id": workspace.id,
            "terminal_id": workspace.terminal_id,
            "terminal_policy_id": workspace.policy_id,
            "auto_skills": AGENT_AUTO_SKILLS,
            "limits": workspace_limits(),
        },
    )
    if created:
        Agents.append_event(
            run.id,
            "run.queued",
            {
                "model_id": model_id,
                "protocol": protocol,
                "workspace_id": workspace.id,
            },
            turn=1,
            step=0,
            dedupe_key="run:queued",
        )
    return run, created


def load_agent_run_payload(run_id: str) -> dict:
    token = Agents.get_encrypted_payload(run_id)
    if not token:
        raise ValueError("Agent run payload not found")
    payload = decrypt_json(token)
    if not isinstance(payload, dict) or payload.get("version") != 1:
        raise ValueError("Unsupported agent run payload version")
    return payload


def load_agent_resume_response(
    run_id: str, *, resume_cursor: Any = _RESUME_CURSOR_UNSET
) -> Optional[dict]:
    replay = (
        Agents.get_latest_replay_state(run_id)
        if resume_cursor is _RESUME_CURSOR_UNSET
        else resume_cursor
    )
    if not replay or replay.get("kind") not in (None, "response"):
        return None
    state = decrypt_json(replay["replay_state"])
    if not isinstance(state, dict):
        return None

    if isinstance(state.get("response"), dict):
        response = copy.deepcopy(state["response"])
    elif isinstance(state.get("choices"), list):
        response = copy.deepcopy(state)
    elif isinstance(state.get("output"), list):
        response = {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        **(
                            {"tool_calls": copy.deepcopy(state.get("tool_calls"))}
                            if state.get("tool_calls")
                            else {}
                        ),
                    }
                }
            ],
            "output": copy.deepcopy(state["output"]),
        }
    else:
        return None

    event_data = replay.get("data") or {}
    if event_data.get("usage") and not response.get("usage"):
        response["usage"] = copy.deepcopy(event_data["usage"])
    if event_data.get("provider_response_id"):
        response["provider_response_id"] = str(event_data["provider_response_id"])
    return {
        "event_type": replay["type"],
        "event_seq": replay["seq"],
        "response": response,
    }


def load_agent_resume_request(
    run_id: str, *, resume_cursor: Any = _RESUME_CURSOR_UNSET
) -> Optional[dict]:
    pending = (
        Agents.get_pending_provider_request(run_id)
        if resume_cursor is _RESUME_CURSOR_UNSET
        else resume_cursor
    )
    if not pending or pending.get("kind") not in (None, "request"):
        return None
    state = decrypt_json(pending["replay_state"])
    request_payload = state.get("request") if isinstance(state, dict) else None
    if not isinstance(request_payload, dict):
        return None
    return {
        "provider_call_id": pending["provider_call_id"],
        "purpose": pending["purpose"],
        "turn": pending["turn"],
        "step": pending["step"],
        "request": request_payload,
        "resume_state": (
            state.get("resume_state")
            if isinstance(state.get("resume_state"), dict)
            else {}
        ),
    }


async def enqueue_agent_run(redis, run_id: str, *, attempt: int = 0) -> None:
    if redis is None:
        raise RuntimeError("Agent runtime requires Redis")
    item = json.dumps(
        {"version": 1, "run_id": run_id, "attempt": max(0, int(attempt))},
        separators=(",", ":"),
    )
    pipe = redis.pipeline()
    pipe.lpush(AGENT_QUEUE_KEY, item)
    pipe.publish(AGENT_WAKE_CHANNEL, run_id)
    await pipe.execute()


async def cancel_agent_run(redis, run: AgentRunModel) -> None:
    if run.status == "cancelled":
        Agents.append_event(
            run.id,
            "run.cancelled",
            {},
            turn=run.current_turn,
            step=run.current_step,
            dedupe_key="run:cancelled",
        )
    if redis is not None:
        await redis.publish(
            AGENT_CANCEL_CHANNEL,
            json.dumps({"version": 1, "run_id": run.id, "task_id": run.task_id}),
        )


def attach_run_metadata(metadata: dict, run: AgentRunModel) -> None:
    metadata["agent_run_id"] = run.id
    metadata["agent_session_id"] = run.session_id
    metadata["agent_task_id"] = run.task_id
    metadata["agent_turn"] = run.current_turn
    metadata["agent_step"] = run.current_step
    params = metadata.get("params")
    if not isinstance(params, dict):
        params = {}
        metadata["params"] = params
    params["function_calling"] = "native"
    if run.lease_owner:
        metadata["agent_lease_owner"] = run.lease_owner
        metadata["agent_lease_generation"] = run.lease_generation


def record_request_snapshot(metadata: dict, form_data: dict) -> None:
    run_id = metadata.get("agent_run_id")
    turn = int(metadata.get("agent_turn") or 1)
    if not run_id:
        return
    Agents.append_event(
        run_id,
        "request.snapshot",
        {
            "model": form_data.get("model"),
            "messages": _json_value(form_data.get("messages") or []),
            "tools": _json_value(form_data.get("tools") or []),
            "context_budget": _json_value(metadata.get("context_budget") or {}),
            "terminal_id": metadata.get("terminal_id"),
            "skill_ids": _json_value(metadata.get("agent_skill_ids") or []),
        },
        turn=turn,
        dedupe_key=f"turn:{turn}:request",
        **agent_lease_kwargs(metadata),
    )


def next_provider_step(
    metadata: dict,
    *,
    purpose: str = "chat",
    request_payload: Optional[dict] = None,
    resume_state: Optional[dict] = None,
) -> tuple[Optional[str], Optional[int], Optional[int]]:
    run_id = metadata.get("agent_run_id")
    if not run_id:
        return None, None, None
    turn = int(metadata.get("agent_turn") or 1)
    step = int(metadata.get("agent_step") or 0) + 1
    metadata["agent_step"] = step
    provider_call_id = uuid.uuid4().hex
    cumulative_usage = _agent_usage(metadata)
    request_snapshot = _json_value(request_payload or {})
    encoded_request = json.dumps(
        request_snapshot,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    Agents.append_event(
        run_id,
        "provider.started",
        {
            "provider_call_id": provider_call_id,
            "purpose": purpose,
            "model": request_snapshot.get("model"),
            "stream": bool(request_snapshot.get("stream")),
            "message_count": len(request_snapshot.get("messages") or []),
            "tool_count": len(request_snapshot.get("tools") or []),
            "request_sha256": hashlib.sha256(encoded_request).hexdigest(),
        },
        turn=turn,
        step=step,
        dedupe_key=f"provider:{provider_call_id}:started",
        replay_state=encrypt_json(
            {
                "version": 1,
                "request": request_snapshot,
                "resume_state": _json_value(resume_state or {}),
                "cumulative_usage": cumulative_usage,
            }
        ),
        **agent_lease_kwargs(metadata),
    )
    return provider_call_id, turn, step


def record_provider_failed(
    metadata: dict,
    *,
    provider_call_id: Optional[str],
    turn: Optional[int],
    step: Optional[int],
    error: Any,
    retryable: bool = False,
) -> None:
    run_id = metadata.get("agent_run_id")
    if not run_id or not provider_call_id or turn is None or step is None:
        return
    Agents.append_event(
        run_id,
        "provider.failed",
        {
            "provider_call_id": provider_call_id,
            "error": _json_value(error),
            "retryable": retryable,
        },
        turn=turn,
        step=step,
        dedupe_key=f"provider:{provider_call_id}:failed",
        **agent_lease_kwargs(metadata),
    )


def record_provider_completed(
    metadata: dict,
    *,
    provider_call_id: Optional[str],
    turn: Optional[int],
    step: Optional[int],
    usage: Optional[dict],
    replay_state: Any = None,
    provider_response_id: Optional[str] = None,
) -> Optional[dict]:
    run_id = metadata.get("agent_run_id")
    if not run_id or not provider_call_id or turn is None or step is None:
        return None
    normalized = normalize_usage(usage or {})
    cumulative_usage = merge_usage(_agent_usage(metadata), normalized)
    replay_state = _replay_state_with_usage(replay_state, cumulative_usage)
    replay_token = encrypt_json(replay_state) if replay_state is not None else None
    run = Agents.get_run(run_id)
    if run:
        provider = run.protocol.split("-", 1)[0]
        response_key = provider_response_id or provider_call_id
        Agents.commit_provider_completion(
            run_id=run.id,
            user_id=run.user_id,
            provider=provider,
            provider_call_id=provider_call_id,
            turn=turn,
            step=step,
            replay_state=replay_token,
            provider_response_id=provider_response_id,
            idempotency_key=f"{turn}:{step}:{response_key}",
            usage=normalized,
            **agent_lease_kwargs(metadata),
        )
        metadata["_agent_cumulative_usage"] = cumulative_usage
        return cumulative_usage
    return None


def record_tool_call(
    metadata: dict,
    *,
    name: str,
    call_id: str,
    arguments: str,
    tool_type: Optional[str],
    call_index: int = 0,
) -> Optional[AgentJobModel]:
    run_id = metadata.get("agent_run_id")
    user_id = metadata.get("user_id")
    if not run_id or not user_id:
        return None
    turn = int(metadata.get("agent_turn") or 1)
    step = int(metadata.get("agent_step") or 0)
    operation_key = tool_idempotency_key(
        metadata, call_id=call_id, call_index=call_index
    )
    Agents.append_event(
        run_id,
        "tool.called",
        {
            "call_id": call_id,
            "name": name,
            "arguments": arguments,
            "tool_type": tool_type or "tool",
            "call_index": call_index,
            "idempotency_key": operation_key,
        },
        turn=turn,
        step=step,
        dedupe_key=f"{operation_key}:called",
        **agent_lease_kwargs(metadata),
    )
    return Agents.start_job(
        run_id=run_id,
        user_id=user_id,
        kind=tool_type or "tool",
        label=name,
        turn=turn,
        step=step,
        request={
            "call_id": call_id,
            "call_index": call_index,
            "arguments": arguments,
        },
        resource_limits=workspace_limits() if tool_type == "terminal" else {},
        idempotency_key=operation_key,
        **agent_lease_kwargs(metadata),
    )


def record_tool_result(
    metadata: dict,
    *,
    name: str,
    call_id: str,
    result: Any,
    job: Optional[AgentJobModel],
    error: Optional[str] = None,
    files: Optional[list] = None,
    embeds: Optional[list] = None,
    call_index: int = 0,
) -> None:
    run_id = metadata.get("agent_run_id")
    if not run_id:
        return
    result_value = _json_value(result)
    turn = int(metadata.get("agent_turn") or 1)
    step = int(metadata.get("agent_step") or 0)
    operation_key = tool_idempotency_key(
        metadata, call_id=call_id, call_index=call_index
    )
    if job is not None:
        job_result = {
            "output": result_value,
            **({"files": _json_value(files)} if files else {}),
            **({"embeds": _json_value(embeds)} if embeds else {}),
        }
        Agents.commit_tool_completion(
            run_id=run_id,
            job_id=job.id,
            call_id=call_id,
            name=name,
            turn=turn,
            step=step,
            result=result_value,
            job_result=job_result,
            error=error,
            **agent_lease_kwargs(metadata),
        )
        return

    Agents.append_event(
        run_id,
        "tool.completed",
        {
            "call_id": call_id,
            "name": name,
            "result": result_value,
            **({"files": _json_value(files)} if files else {}),
            **({"embeds": _json_value(embeds)} if embeds else {}),
            **({"error": error} if error else {}),
        },
        turn=turn,
        step=step,
        dedupe_key=f"{operation_key}:completed",
        surface_op="append",
        **agent_lease_kwargs(metadata),
    )


def canonical_blocks(output: Any, content: Any = "") -> list[dict]:
    blocks: list[dict] = []
    if isinstance(output, list):
        for raw_item in output:
            if not isinstance(raw_item, dict):
                continue
            item = _json_value(raw_item)
            item_type = item.get("type")
            if item_type == "message":
                text = "".join(
                    str(part.get("text") or "")
                    for part in item.get("content", [])
                    if isinstance(part, dict)
                    and part.get("type") in {"output_text", "text"}
                )
                if text:
                    blocks.append({"type": "text", "text": text})
            elif item_type in {"reasoning", "thinking", "redacted_thinking"}:
                source = item.get("summary") or item.get("content") or []
                text = "".join(
                    str(part.get("text") or part.get("thinking") or "")
                    for part in source
                    if isinstance(part, dict)
                )
                blocks.append(
                    {
                        "type": "reasoning",
                        "text": text,
                        **(
                            {"duration": item["duration"]}
                            if item.get("duration") is not None
                            else {}
                        ),
                    }
                )
            elif item_type in {"function_call", "tool_call"}:
                blocks.append(
                    {
                        "type": "tool_call",
                        "id": item.get("call_id") or item.get("id") or "",
                        "name": item.get("name") or "",
                        "arguments": item.get("arguments") or "{}",
                    }
                )
            elif item_type == "function_call_output":
                blocks.append(
                    {
                        "type": "tool_result",
                        "tool_call_id": item.get("call_id") or "",
                        "content": _json_value(item.get("output") or []),
                    }
                )
    if not blocks and content:
        blocks.append({"type": "text", "text": str(content)})
    return blocks


def record_assistant_completed(
    metadata: dict,
    *,
    output: Any,
    content: Any,
    usage: Optional[dict],
    replay_state: Any = None,
    provider_response_id: Optional[str] = None,
) -> None:
    run_id = metadata.get("agent_run_id")
    if not run_id:
        return
    turn = int(metadata.get("agent_turn") or 1)
    step = int(metadata.get("agent_step") or 0)
    cumulative_usage = normalize_usage(usage or _agent_usage(metadata))
    replay_state = _replay_state_with_usage(replay_state, cumulative_usage)
    Agents.append_event(
        run_id,
        "assistant.completed",
        {
            "message_id": metadata.get("message_id"),
            "blocks": canonical_blocks(output, content),
            "usage": cumulative_usage,
            **(
                {"provider_response_id": provider_response_id}
                if provider_response_id
                else {}
            ),
        },
        turn=turn,
        step=step,
        dedupe_key=f"turn:{turn}:assistant",
        replay_state=encrypt_json(replay_state) if replay_state is not None else None,
        surface_op="append",
        **agent_lease_kwargs(metadata),
    )


def finish_agent_run(
    metadata: dict,
    status: str,
    *,
    error: Optional[dict | str] = None,
) -> Optional[AgentRunModel]:
    run_id = metadata.get("agent_run_id")
    if not run_id:
        return None
    terminal_status = "cancelled" if status in {"cancelled", "canceled"} else status
    if terminal_status not in {"completed", "failed", "cancelled"}:
        terminal_status = "failed"
    return Agents.finish_run(
        run_id,
        terminal_status,
        error=error,
        event_data={"error": _json_value(error)} if error else {},
        turn=int(metadata.get("agent_turn") or 1),
        step=int(metadata.get("agent_step") or 0),
        **agent_lease_kwargs(metadata),
    )
