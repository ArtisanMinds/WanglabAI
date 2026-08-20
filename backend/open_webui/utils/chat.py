from typing import Any

from fastapi import HTTPException, Request, status

from open_webui.env import BYPASS_MODEL_ACCESS_CONTROL
from open_webui.routers.openai import (
    generate_chat_completion as generate_openai_chat_completion,
)
from open_webui.utils.agent_runtime import is_image_model
from open_webui.utils.credit.utils import check_credit_by_user_id
from open_webui.utils.models import check_model_access


async def generate_chat_completion(
    request: Request,
    form_data: dict,
    user: Any,
    bypass_filter: bool = False,
    bypass_system_prompt: bool = False,
    bypass_model_params: bool = False,
):
    """Dispatch the only non-Harness chat path: image generation models."""
    check_credit_by_user_id(user_id=user.id, form_data=form_data, request=request)

    if getattr(request.state, "direct", False):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Direct Connections are not supported by Wanglab Harness",
        )

    metadata = getattr(request.state, "metadata", None)
    if isinstance(metadata, dict):
        form_data["metadata"] = {
            **(form_data.get("metadata") or {}),
            **metadata,
        }

    model_id = form_data.get("model")
    model = request.app.state.MODELS.get(model_id)
    if not isinstance(model, dict):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Model not found",
        )

    if not is_image_model(model):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Non-image model calls must run through Wanglab Harness",
        )

    if BYPASS_MODEL_ACCESS_CONTROL:
        bypass_filter = True
    if not bypass_filter and user.role == "user":
        check_model_access(user, model)

    return await generate_openai_chat_completion(
        request=request,
        form_data=form_data,
        user=user,
        bypass_filter=bypass_filter,
        bypass_system_prompt=bypass_system_prompt,
        bypass_model_params=bypass_model_params,
    )


chat_completion = generate_chat_completion
