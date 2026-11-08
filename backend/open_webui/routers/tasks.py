import asyncio
import json
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from open_webui.config import ENABLE_ADMIN_CHAT_ACCESS
from open_webui.constants import ERROR_MESSAGES
from open_webui.internal.db import get_session
from open_webui.models.agents import Agents
from open_webui.models.chats import Chats, PLACEHOLDER_CHAT_TITLES
from open_webui.utils.auth import get_admin_user, get_verified_user
from open_webui.utils.new_api_billing import (
    NEW_API_BILLING_PENDING,
    authoritative_new_api_cost,
)
from open_webui.utils.response import USAGE_COST_KEYS, normalize_usage
from open_webui.utils.task import (
    DEFAULT_TITLE_GENERATION_PROMPT_TEMPLATE,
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


class TaskConfigForm(BaseModel):
    TASK_MODEL: str
    ENABLE_TITLE_GENERATION: bool
    TITLE_GENERATION_PROMPT_TEMPLATE: str


@router.get("/config", response_model=TaskConfigForm)
async def get_task_config(request: Request, user=Depends(get_verified_user)):
    config = request.app.state.config
    return {
        "TASK_MODEL": config.TASK_MODEL,
        "ENABLE_TITLE_GENERATION": config.ENABLE_TITLE_GENERATION,
        "TITLE_GENERATION_PROMPT_TEMPLATE": config.TITLE_GENERATION_PROMPT_TEMPLATE,
    }


@router.post("/config/update", response_model=TaskConfigForm)
async def update_task_config(
    request: Request,
    form_data: TaskConfigForm,
    user=Depends(get_admin_user),
):
    for key, value in form_data.model_dump().items():
        setattr(request.app.state.config, key, value)
    return await get_task_config(request, user)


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
        fragments: list[str] = []
        for item in value:
            title = _title_from_content(item)
            if title:
                return title
            if isinstance(item, str):
                fragments.append(item)
            elif isinstance(item, dict):
                for key in ("text", "content", "output_text"):
                    text = item.get(key)
                    if isinstance(text, str):
                        fragments.append(text)
                        break
        return parse_generated_title("".join(fragments))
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
        **(usage.get("provider_usage") if isinstance(usage.get("provider_usage"), dict) else {}),
        "wanglab_request_purpose": "session-title",
        "wanglab_credit_model_id": model_id,
        "wanglab_credit_api_path": "/api/v1/tasks/title/completions",
    }
    provider_usage.pop("provider_usage", None)
    cost = authoritative_new_api_cost(usage)
    if not cost:
        for key in (
            *USAGE_COST_KEYS,
            "cost_detail",
            "new_api_quota",
            "new_api_quota_per_unit",
            "new_api_billing_multiplier",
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
    config = request.app.state.config
    if not config.ENABLE_TITLE_GENERATION:
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={"detail": "Title generation is disabled"},
        )

    models = _models_for_request(request)
    model_id = str(form_data.get("model") or "").strip()
    configured_model = config.TASK_MODEL
    if model_id and (model_id not in models or (configured_model and configured_model not in models)):
        from open_webui.utils.models import get_all_models

        await get_all_models(request, user=user)
        models = _models_for_request(request)
    if not model_id or model_id not in models:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ERROR_MESSAGES.MODEL_NOT_FOUND(),
        )

    task_model_id = configured_model or model_id
    from open_webui.utils.agent_runtime import is_image_model

    if task_model_id not in models or is_image_model(models[task_model_id]):
        # A drawing model cannot write a title. Prefer the configured text task
        # model, otherwise choose from this user's visible text models. Never
        # send the title request to an image-generation endpoint.
        from open_webui.utils.models import get_filtered_models

        available = await asyncio.to_thread(get_filtered_models, list(models.values()), user)
        candidates = [candidate for candidate in available if not is_image_model(candidate)]
        defaults = str(getattr(config, "DEFAULT_MODELS", "") or "").split(",")

        def title_priority(candidate):
            candidate_id = str(candidate.get("id") or "")
            native = str(candidate.get("catalogModelId") or candidate_id).lower().replace(" ", "-")
            return (
                0 if candidate_id in defaults else 1,
                0 if "deepseek" in native and "flash" in native else 1,
                0 if "mini" in native else 1,
                candidate_id,
            )

        if not candidates:
            raise HTTPException(status_code=503, detail="No accessible text model is available for title generation")
        task_model_id = min(candidates, key=title_priority)["id"]
    template = (
        config.TITLE_GENERATION_PROMPT_TEMPLATE or DEFAULT_TITLE_GENERATION_PROMPT_TEMPLATE
    )
    content = title_generation_template(template, form_data.get("messages"), user)
    model = models[task_model_id]
    max_tokens = ((model.get("info") or {}).get("params") or {}).get("max_tokens", 1000)
    payload = {
        "model": task_model_id,
        "messages": [
            {
                "role": "system",
                "content": "Generate a conversation title, never answer or carry out the conversation. "
                "For image requests, name the subject of the requested image; do not draw it, "
                "write an image prompt, or explain image-generation capabilities. "
                'Return only a JSON object with one string field: "title".',
            },
            {"role": "user", "content": content},
        ],
        "stream": False,
        "response_format": {"type": "json_object"},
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
    if form_data.get("title_retry") is True:
        payload["messages"].append({
            "role": "user",
            "content": "The previous attempt did not produce a valid conversation title. "
            'Return exactly {"title":"a concise, specific title"} in the requested language. '
            "Do not return New Chat, reasoning, an explanation, or a response to the conversation.",
        })

    from open_webui.routers.openai import generate_chat_completion

    # The title task runs beside the chat request and owns its provider state.
    title_request = Request({**request.scope, "state": {}})
    # Task output must retain its JSON mode and non-streaming response even
    # when the model's ordinary chat parameters select another format.
    response = await generate_chat_completion(
        title_request,
        payload,
        user,
        bypass_system_prompt=True,
        bypass_model_params=True,
    )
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
    title = None
    for attempt in range(2):
        try:
            response = await asyncio.wait_for(
                generate_title(
                    request,
                    {
                        "model": model_id, "messages": messages, "chat_id": chat_id,
                        **({"title_retry": True} if attempt else {}),
                    },
                    user,
                ),
                timeout=60,
            )
            title = _title_from_response(response)
        except Exception as error:
            log.warning("OpenWebUI title generation failed for chat %s: %s", chat_id, error)
            if attempt == 0 and (isinstance(error, (asyncio.TimeoutError, OSError))
                or isinstance(error, HTTPException) and (error.status_code == 429 or error.status_code >= 500)):
                continue
            return None
        if title:
            break
        data = _response_data(response) or {}
        usage = data.get("usage") or {}
        log.warning(
            "Title model returned no valid title for chat %s (attempt %s, request %s)",
            chat_id, attempt + 1,
            usage.get("new_api_request_id") if isinstance(usage, dict) else None,
        )
    if title is None:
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
