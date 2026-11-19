"""Administrator-owned group multipliers stored with the existing configuration."""

import copy
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, Field, field_validator

from open_webui.utils.model_presentation import model_group_name, normalize_model_group

Multiplier = Annotated[Decimal, Field(gt=0, le=100, decimal_places=4, allow_inf_nan=False)]
INITIAL_GROUP_MULTIPLIERS = {
    'anthropic': Decimal('1.75'), 'claude': Decimal('1.75'),
    'google': Decimal('1.25'), 'gemini': Decimal('1.25'),
    'doubao': Decimal('1.05'), 'bytedance': Decimal('1.05'),
    'image': Decimal('1.00'), 'images': Decimal('1.00'), 'image generation': Decimal('1.00'),
}


class BillingSettings(BaseModel):
    default_multiplier: Multiplier = Decimal('1.00')
    groups: dict[str, Multiplier] = Field(default_factory=dict, max_length=1000)
    web_tools: 'WebToolsSettings' = Field(default_factory=lambda: WebToolsSettings())

    @field_validator('groups', mode='before')
    @classmethod
    def normalize_groups(cls, value):
        if not isinstance(value, dict):
            return value
        groups = {}
        for name, rate in value.items():
            if not isinstance(name, str) or not name.strip() or len(name) > 128:
                raise ValueError('Invalid model group name')
            key = normalize_model_group(name).casefold()
            if key in groups:
                raise ValueError('Duplicate model group')
            groups[key] = rate
        return groups

    def for_group(self, name: str) -> Decimal:
        key = normalize_model_group(name).casefold()
        return self.groups.get(key, INITIAL_GROUP_MULTIPLIERS.get(key, self.default_multiplier))


class WebToolSettings(BaseModel):
    enabled: bool = False


class WebFetchSettings(WebToolSettings):
    enabled: bool = True


class WebSearchSettings(WebToolSettings):
    result_count: int = Field(default=8, ge=1, le=20, strict=True)
    timeout_seconds: int = Field(default=45, ge=5, le=180, strict=True)


class WebToolsSettings(BaseModel):
    # Opaque connection identity, never a mutable list index or an API key.
    connection_ref: str = Field(default='', max_length=256)
    search: WebSearchSettings = Field(default_factory=WebSearchSettings)
    fetch: WebFetchSettings = Field(default_factory=WebFetchSettings)


BillingSettings.model_rebuild()


def load_billing_settings() -> tuple[BillingSettings, int]:
    from open_webui.config import Config
    from open_webui.internal.db import get_db

    with get_db() as db:
        row = db.query(Config.data['billing']['model_multipliers'], Config.version).order_by(Config.id.desc()).first()
    return (BillingSettings.model_validate(row[0] or {}), row[1]) if row else (BillingSettings(), 0)


def save_billing_settings(settings: BillingSettings | None = None, *, renames: dict[str, str] | None = None, initialize=False, expected: BillingSettings | None = None):
    from open_webui import config
    from open_webui.models.models import Model, Models

    with config.get_db() as db:
        entry = db.query(config.Config).order_by(config.Config.id.desc()).with_for_update().first()
        data = copy.deepcopy(entry.data if entry else config.DEFAULT_CONFIG)
        billing = data.setdefault('billing', {})
        saved = billing.get('model_multipliers')
        if expected is not None and BillingSettings.model_validate(saved or {}) != expected:
            raise ValueError('Billing multipliers changed. Reload before saving.')
        if initialize:
            if saved is not None:
                return BillingSettings.model_validate(saved)
            settings = BillingSettings(groups={
                group: INITIAL_GROUP_MULTIPLIERS.get(group, Decimal('1.05'))
                for (meta,) in db.query(Model.meta).all()
                for group in [model_group_name({'meta': meta}).casefold()]
            })
        settings = settings or BillingSettings.model_validate(saved or {})
        if renames:
            groups = dict(settings.groups)
            sources = {normalize_model_group(source).casefold() for source in renames}
            groups = {key: value for key, value in groups.items() if key not in sources}
            for source, target in renames.items():
                groups[normalize_model_group(target).casefold()] = settings.for_group(source)
            settings = settings.model_copy(update={'groups': groups})
            Models.rename_model_groups(renames, db=db, commit=False)
        billing['model_multipliers'] = settings.model_dump(mode='json')
        config.CONFIG_DATA, config.CONFIG_VERSION = config._save_to_db_in_session(db, data)
    return settings
