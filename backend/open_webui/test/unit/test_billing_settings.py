from contextlib import contextmanager
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from open_webui import config
from open_webui.internal import db as database
from open_webui.models.models import Model
from open_webui.routers import configs
from open_webui.utils import auth, billing_policy
from open_webui.utils.billing_settings import BillingSettings, load_billing_settings, save_billing_settings
from open_webui.utils.new_api_billing import NewAPIBillingRecord, new_api_billed_cost


@pytest.fixture
def store(monkeypatch):
    engine = create_engine('sqlite://', poolclass=StaticPool, connect_args={'check_same_thread': False})
    config.Config.__table__.create(engine)
    Model.__table__.create(engine)
    with Session(engine) as db:
        db.add(config.Config(data={'version': 0, 'other': {'keep': True}}, version=1))
        for name, group in [('sonnet', 'Anthropic'), ('gemini', 'Google'), ('gpt', 'OpenAI'), ('image', 'Image')]:
            db.add(Model(id=name, name=name, meta={'tags': [{'name': group}]}))
        db.commit()
    @contextmanager
    def get_db():
        with Session(engine) as db:
            yield db
    monkeypatch.setattr(config, 'get_db', get_db)
    monkeypatch.setattr(config, 'CONFIG_DATA', {})
    monkeypatch.setattr(config, 'CONFIG_VERSION', 0)
    monkeypatch.setattr(database, 'get_db', get_db)
    monkeypatch.setattr(database, 'DATABASE_ENABLE_SESSION_SHARING', False)
    billing_policy.invalidate_billing_model_catalog()
    yield engine
    billing_policy.invalidate_billing_model_catalog()
    engine.dispose()


def test_seed_only_existing_groups_and_never_overwrite_saved_settings(store):
    seeded = save_billing_settings(initialize=True)
    assert seeded.default_multiplier == 1
    assert seeded.groups == {'anthropic': Decimal('1.75'), 'google': Decimal('1.25'), 'openai': Decimal('1.05'), 'image': Decimal('1')}
    assert seeded.for_group('New provider') == 1
    save_billing_settings(BillingSettings(groups={'anthropic': '1.321'}))
    save_billing_settings(initialize=True)
    assert load_billing_settings()[0].for_group('Anthropic') == Decimal('1.321')
    with Session(store) as db:
        assert db.query(config.Config).one().data['other'] == {'keep': True}


def test_new_receipts_use_persisted_custom_rates_and_keep_old_settlement(store):
    save_billing_settings(initialize=True)
    old = NewAPIBillingRecord.from_log('old', {'request_id': 'old', 'quota': 500000, 'model_name': 'sonnet'})
    save_billing_settings(BillingSettings(groups={'anthropic': '2.1234', 'image': '1.3'}))
    new = NewAPIBillingRecord.from_log('new', {'request_id': 'new', 'quota': 500000, 'model_name': 'sonnet'})
    image = NewAPIBillingRecord.from_log('image', {'request_id': 'image', 'quota': 500000, 'model_name': 'image'})
    assert new_api_billed_cost(old.cost) == Decimal('1.75')
    assert new_api_billed_cost(new.cost) == Decimal('2.1234')
    assert new_api_billed_cost(image.cost) == Decimal('1.3')
    assert load_billing_settings()[0].for_group('New provider') == Decimal('1.00')


def test_group_rename_moves_saved_rate_and_refreshes_cached_metadata(store):
    save_billing_settings(initialize=True)
    # Warm a second worker's metadata snapshot, then save without its local invalidation.
    old = NewAPIBillingRecord.from_log('old', {'request_id': 'old', 'quota': 500000, 'model_name': 'sonnet'})
    saved = save_billing_settings(renames={'Anthropic': 'Research'})
    new = NewAPIBillingRecord.from_log('new', {'request_id': 'new', 'quota': 500000, 'model_name': 'sonnet'})
    assert saved.for_group('Research') == Decimal('1.75')
    assert 'anthropic' not in saved.groups
    assert new_api_billed_cost(new.cost) == new_api_billed_cost(old.cost) == Decimal('1.75')
    with Session(store) as db:
        assert db.get(Model, 'sonnet').meta['tags'] == [{'name': 'Research'}]


def test_failed_config_write_rolls_back_group_rename(store, monkeypatch):
    save_billing_settings(initialize=True)
    def fail(*_args):
        raise RuntimeError('database failure')
    monkeypatch.setattr(config, '_save_to_db_in_session', fail)
    with pytest.raises(RuntimeError):
        save_billing_settings(renames={'Anthropic': 'Research'})
    with Session(store) as db:
        assert db.get(Model, 'sonnet').meta['tags'] == [{'name': 'Anthropic'}]
    assert load_billing_settings()[0].for_group('Anthropic') == Decimal('1.75')


def test_concurrent_admin_does_not_overwrite_newer_rates(store):
    old = save_billing_settings(initialize=True)
    save_billing_settings(BillingSettings(groups={'anthropic': '2.2'}), expected=old)
    with pytest.raises(ValueError, match='Reload'):
        save_billing_settings(old, expected=old, renames={'Anthropic': 'Research'})
    assert load_billing_settings()[0].for_group('Anthropic') == Decimal('2.2')
    with Session(store) as db:
        assert db.get(Model, 'sonnet').meta['tags'] == [{'name': 'Anthropic'}]


@pytest.mark.parametrize('value', ['nan', 'Infinity', '-1', '0', '100.1', '1.12345', None, True])
def test_rates_reject_invalid_values(value):
    with pytest.raises(ValidationError):
        BillingSettings(groups={'Anthropic': value})


def test_normalized_group_keys_are_unique():
    with pytest.raises(ValidationError):
        BillingSettings(groups={'Anthropic': '1', ' ANTHROPIC ': '2'})
    assert BillingSettings(groups={' Ａnthropic ': '1.75'}).for_group('Anthropic') == Decimal('1.75')


def test_admin_api_roundtrip_permissions_and_old_clients(store, monkeypatch):
    save_billing_settings(initialize=True)
    app = FastAPI()
    app.include_router(configs.router, prefix='/configs')
    app.state.config = SimpleNamespace(DEFAULT_MODELS='', DEFAULT_PINNED_MODELS='', MODEL_ORDER_LIST=[],
        MODEL_GROUPS=[{'name': 'Anthropic'}], DEFAULT_MODEL_METADATA={}, DEFAULT_MODEL_PARAMS={})
    current_user = SimpleNamespace(id='user', role='user')
    app.dependency_overrides[auth.get_current_user] = lambda: current_user
    async def invalidate(_request):
        billing_policy.invalidate_billing_model_catalog()
    monkeypatch.setattr(configs, 'invalidate_model_directory', invalidate)
    with TestClient(app) as client:
        assert client.get('/configs/models').status_code == 401
        assert client.post('/configs/models', json={}).status_code == 401
        current_user.role = 'admin'
        body = client.get('/configs/models').json()
        assert body['MODEL_BILLING']['groups']['anthropic'] == '1.75'
        body['EXPECTED_MODEL_BILLING'] = body['MODEL_BILLING']
        body['MODEL_BILLING'] = {'default_multiplier': '1', 'groups': {'Anthropic': '1.4321'}}
        result = client.post('/configs/models', json=body)
        assert result.status_code == 200, result.text
        assert result.json()['MODEL_BILLING']['groups']['anthropic'] == '1.4321'
        assert client.post('/configs/models', json=body).status_code == 409
        body.pop('EXPECTED_MODEL_BILLING')
        body.pop('MODEL_BILLING')
        assert client.post('/configs/models', json=body).status_code == 200
        assert client.get('/configs/models').json()['MODEL_BILLING']['groups']['anthropic'] == '1.4321'


def test_default_named_group_does_not_override_unknown_models():
    settings = BillingSettings(groups={'default': '1.05', 'anthropic': '1.75'})
    assert billing_policy.model_cost_multiplier('unregistered', settings=settings) == 1
    assert billing_policy.model_cost_multiplier('claude-sonnet-5-5', settings=settings) == Decimal('1.75')
    assert billing_policy.model_cost_multiplier('known', {'id': 'known'}, settings=settings) == Decimal('1.05')
