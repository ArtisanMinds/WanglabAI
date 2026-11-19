import asyncio
import logging
from fastapi import APIRouter, Depends, Request, HTTPException
from pydantic import BaseModel, Field, field_validator, model_validator
from typing import Optional

from open_webui.utils.auth import get_admin_user, get_verified_user
from open_webui.config import BannerModel
from open_webui.utils.model_cache import invalidate_model_directory
from open_webui.utils.model_presentation import normalize_model_group
from open_webui.utils.billing_settings import BillingSettings, load_billing_settings, save_billing_settings
from open_webui.utils.web_tools import resolve_web_tool_connection, web_tool_connection_options
from open_webui.utils.web_tool_prices import get_web_tool_prices

router = APIRouter()

log = logging.getLogger(__name__)


############################
# SetDefaultModels
############################
class ModelGroupConfig(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    icon_url: Optional[str] = Field(default=None, max_length=2_000_000)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        return normalize_model_group(value)


class ModelsConfigForm(BaseModel):
    DEFAULT_MODELS: Optional[str]
    DEFAULT_PINNED_MODELS: Optional[str]
    MODEL_ORDER_LIST: Optional[list[str]]
    MODEL_GROUPS: Optional[list[ModelGroupConfig]] = None
    MODEL_BILLING: Optional[BillingSettings] = None
    WEB_TOOL_CONNECTIONS: list[dict[str, str]] = Field(default_factory=list)
    DEFAULT_MODEL_METADATA: Optional[dict] = None
    DEFAULT_MODEL_PARAMS: Optional[dict] = None

    @field_validator("DEFAULT_MODEL_METADATA")
    @classmethod
    def remove_retired_output_setting(cls, value):
        if value is not None:
            return {
                key: item for key, item in value.items()
                if key != "recommended_output_tokens"
            }
        return value

    @field_validator("MODEL_GROUPS")
    @classmethod
    def unique_groups(cls, value):
        if value is not None:
            names = [group.name.casefold() for group in value]
            if len(names) != len(set(names)):
                raise ValueError("Model group names must be unique")
        return value


class ModelsConfigUpdate(ModelsConfigForm):
    EXPECTED_MODEL_BILLING: Optional[BillingSettings] = None
    MODEL_GROUP_RENAMES: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_renames(self):
        groups = {group.name for group in self.MODEL_GROUPS or []}
        self.MODEL_GROUP_RENAMES = {
            normalize_model_group(source): normalize_model_group(target)
            for source, target in self.MODEL_GROUP_RENAMES.items()
        }
        if any(target not in groups for target in self.MODEL_GROUP_RENAMES.values()):
            raise ValueError("Renamed model groups must appear in MODEL_GROUPS")
        return self


@router.get("/models", response_model=ModelsConfigForm)
async def get_models_config(request: Request, user=Depends(get_admin_user)):
    return {
        "DEFAULT_MODELS": request.app.state.config.DEFAULT_MODELS,
        "DEFAULT_PINNED_MODELS": request.app.state.config.DEFAULT_PINNED_MODELS,
        "MODEL_ORDER_LIST": request.app.state.config.MODEL_ORDER_LIST,
        "MODEL_GROUPS": request.app.state.config.MODEL_GROUPS,
        "MODEL_BILLING": load_billing_settings()[0],
        "WEB_TOOL_CONNECTIONS": web_tool_connection_options(request.app.state.config),
        "DEFAULT_MODEL_METADATA": request.app.state.config.DEFAULT_MODEL_METADATA,
        "DEFAULT_MODEL_PARAMS": request.app.state.config.DEFAULT_MODEL_PARAMS,
    }


@router.get('/models/web-tools/prices')
async def get_models_web_tool_prices(request: Request, connection_ref: str, user=Depends(get_admin_user)):
    return {'prices': await get_web_tool_prices(request.app.state.config, connection_ref)}


@router.post("/models", response_model=ModelsConfigForm)
async def set_models_config(
    request: Request, form_data: ModelsConfigUpdate, user=Depends(get_admin_user)
):
    if form_data.MODEL_BILLING is not None or form_data.MODEL_GROUP_RENAMES:
        billing = form_data.MODEL_BILLING
        if billing is not None and (billing.web_tools.search.enabled or (
                billing.web_tools.connection_ref and billing.web_tools.fetch.enabled)):
            if resolve_web_tool_connection(request.app.state.config, billing) is None:
                raise HTTPException(status_code=422, detail="Select an available connection for web tools.")
        try:
            save_billing_settings(form_data.MODEL_BILLING, renames=form_data.MODEL_GROUP_RENAMES,
                                  expected=form_data.EXPECTED_MODEL_BILLING)
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
    request.app.state.config.DEFAULT_MODELS = form_data.DEFAULT_MODELS
    request.app.state.config.DEFAULT_PINNED_MODELS = form_data.DEFAULT_PINNED_MODELS
    request.app.state.config.MODEL_ORDER_LIST = form_data.MODEL_ORDER_LIST
    if form_data.MODEL_GROUPS is not None:
        request.app.state.config.MODEL_GROUPS = [
            group.model_dump() for group in form_data.MODEL_GROUPS
        ]
    request.app.state.config.DEFAULT_MODEL_METADATA = form_data.DEFAULT_MODEL_METADATA
    request.app.state.config.DEFAULT_MODEL_PARAMS = form_data.DEFAULT_MODEL_PARAMS
    await invalidate_model_directory(request)
    return {
        "DEFAULT_MODELS": request.app.state.config.DEFAULT_MODELS,
        "DEFAULT_PINNED_MODELS": request.app.state.config.DEFAULT_PINNED_MODELS,
        "MODEL_ORDER_LIST": request.app.state.config.MODEL_ORDER_LIST,
        "MODEL_GROUPS": request.app.state.config.MODEL_GROUPS,
        "MODEL_BILLING": load_billing_settings()[0],
        "WEB_TOOL_CONNECTIONS": web_tool_connection_options(request.app.state.config),
        "DEFAULT_MODEL_METADATA": request.app.state.config.DEFAULT_MODEL_METADATA,
        "DEFAULT_MODEL_PARAMS": request.app.state.config.DEFAULT_MODEL_PARAMS,
    }


############################
# SetBanners
############################


class SetBannersForm(BaseModel):
    banners: list[BannerModel]


@router.post("/banners", response_model=list[BannerModel])
async def set_banners(
    request: Request,
    form_data: SetBannersForm,
    user=Depends(get_admin_user),
):
    data = form_data.model_dump()
    request.app.state.config.BANNERS = data["banners"]
    return request.app.state.config.BANNERS


@router.get("/banners", response_model=list[BannerModel])
async def get_banners(
    request: Request,
    user=Depends(get_verified_user),
):
    return request.app.state.config.BANNERS


############################
# Usage
############################


class UsageConfigForm(BaseModel):
    CREDIT_DEFAULT_CREDIT: float = Field(default=0, ge=0)


@router.get("/usage", response_model=UsageConfigForm)
async def get_usage_config(request: Request, _=Depends(get_admin_user)):
    return {
        "CREDIT_DEFAULT_CREDIT": request.app.state.config.CREDIT_DEFAULT_CREDIT,
    }


@router.post("/usage", response_model=UsageConfigForm)
async def set_usage_config(
    request: Request, form_data: UsageConfigForm, _=Depends(get_admin_user)
):
    request.app.state.config.CREDIT_DEFAULT_CREDIT = form_data.CREDIT_DEFAULT_CREDIT

    return {
        "CREDIT_DEFAULT_CREDIT": request.app.state.config.CREDIT_DEFAULT_CREDIT,
    }


from open_webui.utils.professional_search import (
    ProfessionalSearchConfig, load_professional_search, save_professional_search,
)


@router.get('/tools/professional-search')
async def get_professional_search_config(user=Depends(get_admin_user)):
    return load_professional_search().public()


@router.post('/tools/professional-search')
async def set_professional_search_config(form_data: ProfessionalSearchConfig, user=Depends(get_admin_user)):
    try:
        return save_professional_search(form_data).public()
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


from open_webui.utils.library import reference_sources


@router.get('/library/reference-sources')
async def get_reference_sources(user=Depends(get_admin_user)):
    return await asyncio.to_thread(reference_sources.public)


@router.post('/library/reference-sources')
async def set_reference_sources(form_data: reference_sources.ReferenceSourcesUpdate, user=Depends(get_admin_user)):
    return await asyncio.to_thread(reference_sources.save, form_data)
