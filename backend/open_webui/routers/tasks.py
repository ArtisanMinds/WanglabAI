import asyncio
import json
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from open_webui.config import ENABLE_ADMIN_CHAT_ACCESS, get_config_value
from open_webui.constants import ERROR_MESSAGES
from open_webui.internal.db import get_session
from open_webui.models.agents import Agents
from open_webui.models.chats import Chats, PLACEHOLDER_CHAT_TITLES
from open_webui.utils.auth import get_verified_user
from open_webui.utils.new_api_billing import (
    NEW_API_BILLING_PENDING,
    authoritative_new_api_cost,
)
from open_webui.utils.response import USAGE_COST_KEYS, normalize_usage
from open_webui.utils.task import (
    DEFAULT_TITLE_GENERATION_PROMPT_TEMPLATE,
    get_task_model_id,
    parse_generated_title,
    title_generation_template,
)

log = logging.getLogger(__name__)
router = APIRouter()


class ActiveChatsForm(BaseModel):
    chat_ids: list[str]


@router.post("/active/chats")
async def check_active_chats(
    request: Request,
    form_data: ActiveChatsForm,
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    from open_webui.tasks import get_active_chat_ids

    owner_id = None if user.role == "admin" and ENABLE_ADMIN_CHAT_ACCESS else user.id
    accessible_chat_ids = Chats.get_existing_chat_ids(
        form_data.chat_ids,
        user_id=owner_id,
        db=db,
    )
    active = await get_active_chat_ids(request.app.state.redis, accessible_chat_ids)
    return {"active_chat_ids": active}


def _models_for_request(request: Request) -> dict[str, dict]:
    models = getattr(request.app.state, "MODELS", {}) or {}
    if not (
        getattr(request.state, "direct", False) and hasattr(request.state, "model")
    ):
        return models

    direct_model = request.state.model
    if not isinstance(direct_model, dict) or not direct_model.get("id"):
        return models

    # Direct provider requests carry a model that is not necessarily in the
    # shared model cache. Keep the normal mapping (including RedisDict) and
    # overlay only this request's model, matching OpenWebUI's task route.
    merged = dict(models.items()) if hasattr(models, "items") else dict(models)
    merged[direct_model["id"]] = direct_model
    return merged


def _task_config(path: str, default: Any) -> Any:
    value = get_config_value(path)
    return default if value is None else value


@router.get("/config")
async def get_task_config(request: Request, user=Depends(get_verified_user)):
    return {
        "TASK_MODEL": _task_config("task.model.default", ""),
        "TASK_MODEL_EXTERNAL": _task_config("task.model.external", ""),
        "ENABLE_TITLE_GENERATION": _task_config("task.title.enable", True),
        "TITLE_GENERATION_PROMPT_TEMPLATE": _task_config(
            "task.title.prompt_template", ""
        ),
    }


def _response_data(response: Any) -> dict | None:
    if isinstance(response, dict):
        return response
    model_dump = getattr(response, "model_dump", None)
    if callable(model_dump):
        try:
            value = model_dump()
        except Exception:
            value = None
        if isinstance(value, dict):
            return value
    body = getattr(response, "body", None)
    if isinstance(body, (bytes, bytearray, str)):
        try:
            text = body.decode("utf-8") if isinstance(body, (bytes, bytearray)) else body
            value = json.loads(text)
        except (TypeError, ValueError):
            return None
        return value if isinstance(value, dict) else None
    return None


def _title_from_content(value: Any) -> str | None:
    """Read a title from one Chat/Responses content value.

    This deliberately traverses only text-bearing response fields.  It never
    treats arbitrary response metadata or the request messages as title text.
    """
    if isinstance(value, (str, dict)):
        title = parse_generated_title(value)
        if title:
            return title
    if isinstance(value, dict):
        for key in ("text", "content", "output_text"):
            title = _title_from_content(value.get(key))
            if title:
                return title
    elif isinstance(value, list):
        for item in value:
            title = _title_from_content(item)
            if title:
                return title
    return None


def _title_from_response(response: Any) -> str | None:
    data = _response_data(response) or {}

    # Responses' canonical flattened field comes first.  Some gateways expose
    # it as a string, while others retain output-text content blocks.
    title = _title_from_content(data.get("output_text"))
    if title:
        return title

    choices = data.get("choices") or []
    if choices and isinstance(choices[0], dict):
        message = choices[0].get("message") or {}
        title = _title_from_content(message.get("content"))
        if not title:
            title = _title_from_content(message.get("reasoning_content"))
        if title:
            return title

    output = data.get("output")
    if isinstance(output, list):
        for item in output:
            if not isinstance(item, dict):
                continue
            title = _title_from_content(item.get("content"))
            if title:
                return title
    return None


async def _record_title_billing(
    response: Any,
    *,
    user_id: str,
    chat_id: str,
    model_id: str,
) -> None:
    data = _response_data(response) or {}
    usage = data.get("usage")
    if not isinstance(usage, dict):
        return
    request_id = str(usage.get("new_api_request_id") or "").strip()
    if usage.get("new_api_billing_source") != "new_api" or not request_id:
        return
    runs = await asyncio.to_thread(
        Agents.list_runs,
        user_id,
        chat_id=chat_id,
        limit=1,
    )
    if not runs:
        return

    run = runs[0]
    provider_usage = {
        **usage,
        "wanglab_request_purpose": "session-title",
        "wanglab_credit_model_id": model_id,
        "wanglab_credit_api_path": "/api/v1/tasks/title/completions",
    }
    cost = authoritative_new_api_cost(usage)
    if not cost:
        for key in (
            *USAGE_COST_KEYS,
            "cost_detail",
            "new_api_quota",
            "new_api_quota_per_unit",
        ):
            provider_usage.pop(key, None)
        provider_usage[NEW_API_BILLING_PENDING] = True

    await asyncio.to_thread(
        Agents.record_usage,
        run_id=run.id,
        user_id=user_id,
        provider="new-api:title",
        provider_response_id=(str(data.get("id") or "").strip() or None),
        step_key=f"title:{request_id}",
        idempotency_key=f"title:{request_id}",
        usage=normalize_usage(usage),
        provider_usage=provider_usage,
        cost=cost,
    )
    if not cost:
        from open_webui.routers import agents as agents_router

        agents_router._wake_pending_relay_reconcile()


@router.post("/title/completions")
async def generate_title(
    request: Request,
    form_data: dict,
    user=Depends(get_verified_user),
):
    """Generate a title through the selected OpenWebUI provider adapter."""
    if not _task_config("task.title.enable", True):
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={"detail": "Title generation is disabled"},
        )

    models = _models_for_request(request)
    model_id = str(form_data.get("model") or "").strip()
    if not model_id or model_id not in models:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ERROR_MESSAGES.MODEL_NOT_FOUND(),
        )

    task_model_id = get_task_model_id(
        model_id,
        _task_config("task.model.default", ""),
        _task_config("task.model.external", ""),
        models,
    )
    template = _task_config("task.title.prompt_template", "")
    template = template or DEFAULT_TITLE_GENERATION_PROMPT_TEMPLATE
    content = title_generation_template(template, form_data.get("messages"), user)
    model = models[task_model_id]
    max_tokens = ((model.get("info") or {}).get("params") or {}).get("max_tokens", 1000)
    payload = {
        "model": task_model_id,
        "messages": [{"role": "user", "content": content}],
        "stream": False,
        # OpenWebUI's provider adapters consume ``max_tokens``.  The generic
        # OpenAI adapter translates it for reasoning models; Anthropic,
        # Gemini, and mix-think use it directly.
        "max_tokens": max_tokens,
        "metadata": {
            "task": "title_generation",
            "task_body": form_data,
            "chat_id": form_data.get("chat_id"),
        },
    }

    from open_webui.routers.openai import generate_chat_completion

    response = await generate_chat_completion(request, payload, user)
    chat_id = str(form_data.get("chat_id") or "").strip()
    if chat_id:
        await _record_title_billing(
            response,
            user_id=str(user.id),
            chat_id=chat_id,
            model_id=task_model_id,
        )
    return response


async def generate_and_persist_title(
    request: Request,
    user,
    *,
    chat_id: str,
    model_id: str,
    messages: list[dict],
    event_emitter=None,
) -> str | None:
    """Run one native OpenWebUI title task and persist only valid model output."""
    try:
        response = await generate_title(
            request,
            {"model": model_id, "messages": messages, "chat_id": chat_id},
            user,
        )
        title = _title_from_response(response)
    except Exception as error:
        log.info("OpenWebUI title generation failed for chat %s: %s", chat_id, error)
        return None
    if not title:
        return None
    updated = await asyncio.to_thread(
        Chats.update_chat_title_if_current_in,
        chat_id,
        title,
        PLACEHOLDER_CHAT_TITLES,
    )
    if updated is None:
        return None
    if event_emitter:
        await event_emitter({"type": "chat:title", "data": title})
    return title
