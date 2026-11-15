from decimal import Decimal
from contextlib import contextmanager

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from open_webui.utils import billing_policy as policy
from open_webui.utils.billing_settings import BillingSettings, INITIAL_GROUP_MULTIPLIERS

SETTINGS = BillingSettings(groups={**INITIAL_GROUP_MULTIPLIERS, "openai": "1.05", "zhipu": "1.05", "deepseek": "1.05"})

@pytest.fixture(autouse=True)
def billing_settings(monkeypatch):
    from open_webui.utils import new_api_billing
    monkeypatch.setattr(new_api_billing, "load_billing_settings", lambda: (SETTINGS, 1))

from open_webui.utils.new_api_billing import NewAPIBillingRecord, new_api_billed_cost, new_api_log_usage


@pytest.mark.parametrize('model,group,expected', [
    ('claude-sonnet-5-5', 'Anthropic', '1.75'),
    ('Claude opus 5', 'anthropic', '1.75'),
    ('alias', 'Anthropic', '1.75'),
    ('alias', 'Google', '1.25'),
    ('gemini-4-argon', 'Google', '1.25'),
    ('gpt-6.1-sol', 'OpenAI', '1.05'),
    ('glm-5.3-flash', 'Zhipu', '1.05'),
    ('deepseek-flash', 'DeepSeek', '1.05'),
    ('doubao-seed-2.1-pro', '', '1.05'),
    ('doubao-seed-2.1-pro', 'Doubao', '1.05'),
    ('doubao-seed-2.1-pro', 'OpenAI', '1.05'),
    ('doubao-seed-2.1-pro', 'Default', '1.05'),
    ('doubao-seedream-5.0-pro', '', '1'),
    ('doubao-seedream-5.0-pro', 'Doubao', '1'),
    ('seedream-5-pro', 'OpenAI', '1'),
    ('drawing-alias', 'Image', '1'),
    ('drawing-alias', 'Image Generation', '1'),
    ('nano-banana-2.1', 'Image', '1'),
    ('gemini-3-pro-image-preview', 'Image', '1'),
    ('gpt-image-2.6-flare', 'Image', '1'),
    ('gpt-image-2.5-flare', 'Image', '1'),
    ('new-model', 'Research', '1'),
    ('anthropic/claude-opus-5', '', '1.75'),
    ('google/gemini-4-argon', '', '1.25'),
    ('new-model', '', '1'),
])
def test_model_group_policy_and_image_priority(model, group, expected):
    metadata = {'meta': {'tags': [{'name': group}]}} if group else {}
    assert policy.model_cost_multiplier(model, metadata, settings=SETTINGS) == Decimal(expected)


def test_assigned_group_applies_even_when_provider_or_model_name_is_different():
    assert policy.model_cost_multiplier('custom-drawing', {'meta': {
        'tags': [{'name': 'Research'}], 'catalogProvider': 'anthropic',
    }}, settings=BillingSettings(groups={'research': '1.2345'})) == Decimal('1.2345')


def test_doubao_namespace_overrides_stale_openai_catalog_provider_for_billing():
    model = {'catalogProvider': 'openai', 'meta': {
        'catalogProvider': 'openai', 'tags': [{'name': 'OpenAI'}],
    }}
    settings = BillingSettings(groups={'openai': '1.05', 'doubao': '1.25'})
    assert policy.model_cost_multiplier('doubao-seed-2.1-pro', model, settings=settings) == Decimal('1.25')


def test_doubao_catalog_model_id_overrides_alias_and_stale_provider_for_billing():
    model = {'id': 'Doubao 2.1 Pro', 'catalogModelId': 'doubao-seed-2.1-pro',
             'catalogProvider': 'openai', 'meta': {'tags': [{'name': 'OpenAI'}]}}
    settings = BillingSettings(groups={'openai': '1.05', 'doubao': '1.25'})
    assert policy.model_cost_multiplier('Doubao 2.1 Pro', model, settings=settings) == Decimal('1.25')


def test_group_alias_lookup_reuses_metadata_and_invalidates_after_edit(monkeypatch, tmp_path):
    from open_webui.internal import db as db_module
    from open_webui.models.models import Model
    engine = create_engine(f'sqlite:///{tmp_path / "models.db"}')
    Model.__table__.create(engine)
    with Session(engine) as db:
        db.add(Model(id='Local alias', name='Local alias', meta={
            'tags': [{'name': 'Anthropic'}], 'catalogModelId': 'upstream-id',
        }))
        db.commit()
    calls = []
    @contextmanager
    def database():
        calls.append(1)
        with Session(engine) as db:
            yield db
    monkeypatch.setattr(db_module, 'get_db', database)
    policy.invalidate_billing_model_catalog()
    try:
        first = NewAPIBillingRecord.from_log('one', {'request_id': 'one', 'quota': 500000, 'model_name': 'upstream-id'})
        alias = NewAPIBillingRecord.from_log('two', {'request_id': 'two', 'quota': 500000, 'model_name': 'Local alias'})
        assert new_api_billed_cost(first.cost) == new_api_billed_cost(alias.cost) == Decimal('1.75')
        assert len(calls) == 1
        with Session(engine) as db:
            db.query(Model).filter_by(id='Local alias').update({'meta': {'tags': [{'name': 'Google'}], 'catalogModelId': 'upstream-id'}})
            db.commit()
        policy.invalidate_billing_model_catalog()
        changed = NewAPIBillingRecord.from_log('three', {'request_id': 'three', 'quota': 500000, 'model_name': 'upstream-id'})
        assert new_api_billed_cost(changed.cost) == Decimal('1.25')
        assert new_api_billed_cost(first.cost) == Decimal('1.75')
        assert len(calls) == 2
    finally:
        policy.invalidate_billing_model_catalog()
        engine.dispose()


@pytest.mark.parametrize('multiplier', ['1', '1.05', '1.25', '1.55', '1.75', '2.1234'])
def test_stored_multiplier_remains_authoritative(multiplier):
    receipt = {'new_api_quota': 125000, 'new_api_billing_multiplier': multiplier}
    assert new_api_billed_cost(receipt) == Decimal('0.25') * Decimal(multiplier)


def test_missing_model_metadata_does_not_use_new_api_account_group_as_provider():
    receipt = new_api_log_usage({'quota': 500000, 'model_name': 'gpt-6-sol', 'group': 'Google'})
    assert new_api_billed_cost(receipt) == Decimal('1')
