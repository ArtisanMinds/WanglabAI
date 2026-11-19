"""Group-based settlement policy for newly ingested New API receipts."""

import re
import time
from decimal import Decimal
from threading import Lock

from open_webui.utils.image_generation import image_model_family
from open_webui.utils.model_presentation import model_group_name, provider_for_group_name

from open_webui.utils.billing_settings import BillingSettings
from open_webui.utils.provider_models import infer_catalog_provider

_catalog_lock = Lock()
_catalog_expires_at = 0.0
_catalog_revision = None
_catalog: dict[str, dict] = {}
_CATALOG_TTL_SECONDS = 15.0


def _model_key(value: object) -> str:
    return re.sub(r'\s+', '-', str(value or '').strip().casefold()).rsplit('/', 1)[-1]


def _load_billing_models() -> list[dict]:
    from open_webui.internal.db import get_db
    from open_webui.models.models import Model

    with get_db() as db:
        return [dict(row._mapping) for row in db.query(
            Model.id, Model.name, Model.base_model_id, Model.meta
        ).all()]


def invalidate_billing_model_catalog() -> None:
    global _catalog_expires_at
    with _catalog_lock:
        _catalog_expires_at = 0.0


def billing_model_metadata(model_id: object, *, revision: int | None = None) -> dict | None:
    """Reuse one small metadata snapshot across receipts; no provider lookup."""
    global _catalog, _catalog_expires_at, _catalog_revision
    key = _model_key(model_id)
    if not key:
        return None
    with _catalog_lock:
        if time.monotonic() >= _catalog_expires_at or revision != _catalog_revision:
            models = _load_billing_models()
            catalog = {_model_key(model['id']): model for model in models}
            for model in models:
                meta = model.get('meta') or {}
                for alias in (model.get('name'), model.get('base_model_id'), meta.get('catalogModelId')):
                    if alias:
                        catalog.setdefault(_model_key(alias), model)
            _catalog = catalog
            _catalog_revision = revision
            _catalog_expires_at = time.monotonic() + _CATALOG_TTL_SECONDS
        return _catalog.get(key)


def model_cost_multiplier(model_id: object, model: dict | None = None, *, settings: BillingSettings | None = None) -> Decimal:
    if str(model_id or '') in {'deepseek-search', 'deepseek-fetch', 'web_search', 'web_fetch', 'web_research'}:
        return Decimal(1)
    settings = settings or BillingSettings()
    model = model or {}
    meta = (model.get('info') or {}).get('meta') or model.get('meta') or {}
    names = (model_id, model.get('id'), model.get('base_model_id'),
             model.get('catalogModelId'), meta.get('catalogModelId'))
    # Known image-model IDs must stay in Image even when a connection's
    # provider family or a stale group tag says Doubao/OpenAI.
    if any(image_model_family(name) for name in names):
        return settings.for_group('Image')
    if (meta.get('capabilities') or {}).get('is_image_model') is True:
        return settings.for_group('Image')
    # The model namespace is authoritative for known provider-owned IDs. This
    # repairs stale catalog metadata saved when an OpenAI-compatible connection
    # was mistaken for the upstream provider.
    namespace_provider = next(
        (provider for name in names if (provider := infer_catalog_provider(name))),
        '',
    )
    provider = namespace_provider or str(
        meta.get('catalogProvider') or model.get('catalogProvider') or ''
    ).casefold()
    group = model_group_name(model)
    group_provider = provider_for_group_name(group)
    if group.casefold() not in {'', 'default'}:
        if provider and group_provider and group_provider != provider:
            return settings.for_group(provider)
        return settings.for_group(group)
    if provider in settings.groups:
        return settings.for_group(provider)
    if provider == 'doubao':
        return settings.for_group('Doubao')
    name = _model_key(model_id)
    if name.startswith('claude-'):
        return settings.for_group('Anthropic')
    if name.startswith('gemini-'):
        return settings.for_group('Google')
    if model and 'default' in settings.groups:
        return settings.for_group('Default')
    return settings.default_multiplier
