import logging
import copy
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, field_validator, model_validator
from typing import Optional

from open_webui.utils.auth import get_admin_user, get_verified_user
from open_webui.config import get_config, save_config
from open_webui.config import BannerModel
from open_webui.utils.model_cache import invalidate_model_directory
from open_webui.utils.model_presentation import normalize_model_group
from open_webui.models.models import Models

router = APIRouter()

log = logging.getLogger(__name__)


LEGACY_CONFIG_PATHS = (
    ("code_execution",),
    ("code_interpreter",),
    ("direct",),
    ("native_web_search",),
    ("rag",),
    ("tool_server",),
    ("tool_servers",),
    ("terminal_server",),
    ("terminal_servers",),
    ("task", "tools"),
    ("ui", "prompt_suggestions"),
    ("ui", "directConnections"),
    ("ui", "terminalServers"),
    ("ui", "toolServers"),
)


def without_legacy_config(config: dict) -> dict:
    cleaned = copy.deepcopy(config)
    for path in LEGACY_CONFIG_PATHS:
        parent = cleaned
        for key in path[:-1]:
            parent = parent.get(key)
            if not isinstance(parent, dict):
                break
        else:
            parent.pop(path[-1], None)
    return cleaned


############################
# ImportConfig
############################


class ImportConfigForm(BaseModel):
    config: dict


@router.post("/import", response_model=dict)
async def import_config(form_data: ImportConfigForm, user=Depends(get_admin_user)):
    save_config(without_legacy_config(form_data.config))
    return without_legacy_config(get_config())


############################
# ExportConfig
############################


@router.get("/export", response_model=dict)
async def export_config(user=Depends(get_admin_user)):
    return without_legacy_config(get_config())


############################
# Connections Config
############################


class ConnectionsConfigForm(BaseModel):
    ENABLE_BASE_MODELS_CACHE: bool


@router.get("/connections", response_model=ConnectionsConfigForm)
async def get_connections_config(request: Request, user=Depends(get_admin_user)):
    return {
        "ENABLE_BASE_MODELS_CACHE": request.app.state.config.ENABLE_BASE_MODELS_CACHE,
    }


@router.post("/connections", response_model=ConnectionsConfigForm)
async def set_connections_config(
    request: Request,
    form_data: ConnectionsConfigForm,
    user=Depends(get_admin_user),
):
    request.app.state.config.ENABLE_BASE_MODELS_CACHE = (
        form_data.ENABLE_BASE_MODELS_CACHE
    )

    return {
        "ENABLE_BASE_MODELS_CACHE": request.app.state.config.ENABLE_BASE_MODELS_CACHE,
    }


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
        "DEFAULT_MODEL_METADATA": request.app.state.config.DEFAULT_MODEL_METADATA,
        "DEFAULT_MODEL_PARAMS": request.app.state.config.DEFAULT_MODEL_PARAMS,
    }


@router.post("/models", response_model=ModelsConfigForm)
async def set_models_config(
    request: Request, form_data: ModelsConfigUpdate, user=Depends(get_admin_user)
):
    if form_data.MODEL_GROUP_RENAMES:
        Models.rename_model_groups(form_data.MODEL_GROUP_RENAMES)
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
