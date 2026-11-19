"""Offline contracts for dedicated run-scoped Search/Fetch and receipt pricing."""

import asyncio
import json
import time
from contextlib import contextmanager
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import aiohttp
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from open_webui import config
from open_webui.internal import db as database
from open_webui.models import agents as agent_models, credits as credit_models
from open_webui.models.agents import AgentRun, AgentUsage, Agents
from open_webui.models.credits import Credit, CreditLog, CreditLogSimpleModel, billing_records
from open_webui.models.models import Model
from open_webui.models.users import User
from open_webui.routers import agents as relay, configs, dsh_web, models
from open_webui.utils import auth, billing_policy, harness_runtime, new_api_billing, web_tool_prices
from open_webui.utils.billing_settings import BillingSettings, load_billing_settings, save_billing_settings
from open_webui.utils.new_api_billing import NewAPIBillingRecord, new_api_billed_cost, merge_new_api_billing_record
from open_webui.utils.web_tools import (
    resolve_web_tool_connection, web_tool_capabilities,
    web_tool_connections, web_tool_connection_options, web_tool_request_snapshot,
)


def connection_config():
    return SimpleNamespace(
        OPENAI_API_BASE_URLS=['https://gateway.test/v1', 'https://other.test/v1'],
        OPENAI_API_KEYS=['private-key-a', 'private-key-b'], OPENAI_API_CONFIGS={},
        DEFAULT_MODELS='', DEFAULT_PINNED_MODELS='', MODEL_ORDER_LIST=[], MODEL_GROUPS=[],
        DEFAULT_MODEL_METADATA={}, DEFAULT_MODEL_PARAMS={},
    )


def enabled_settings(settings_config, *, search=True, fetch=True):
    return BillingSettings(default_multiplier='9', groups={'deepseek': '7'}, web_tools={
        'connection_ref': web_tool_connections(settings_config)[0]['ref'],
        'search': {'enabled': search},
        'fetch': {'enabled': fetch},
    })


@pytest.fixture
def runtime(monkeypatch):
    engine = create_engine('sqlite://', poolclass=StaticPool, connect_args={'check_same_thread': False})
    for table in (config.Config, Model, AgentRun, AgentUsage, Credit, CreditLog, User):
        table.__table__.create(engine)
    now = int(time.time() * 1000)
    with Session(engine) as db:
        db.add(config.Config(data={'version': 0, 'other': {'keep': True}}, version=1))
        db.add(User(id='owner', name='Owner', email='owner@example.test', role='user',
                    created_at=1, updated_at=1, last_active_at=1))
        db.add(Credit(id='balance', user_id='owner', credit=Decimal('10'), created_at=1, updated_at=1))
        db.add(AgentRun(id='run', session_id='session', user_id='owner', chat_id='chat',
                        message_id='message', harness_session_id='dsh', model_id='unrelated-chat',
                        protocol='openai-completions', status='completed', task_id='task',
                        current_turn=1, request_payload='encrypted-unused', config={},
                        created_at=now - 1000, updated_at=now, finished_at=now))
        db.commit()

    @contextmanager
    def get_db():
        with Session(engine, expire_on_commit=False) as db:
            yield db

    monkeypatch.setattr(config, 'get_db', get_db)
    monkeypatch.setattr(config, 'CONFIG_DATA', {})
    monkeypatch.setattr(config, 'CONFIG_VERSION', 0)
    monkeypatch.setattr(database, 'get_db', get_db)
    monkeypatch.setattr(database, 'DATABASE_ENABLE_SESSION_SHARING', False)
    monkeypatch.setattr(agent_models, 'get_db_context', get_db)
    monkeypatch.setattr(credit_models, 'get_db', get_db)
    user = SimpleNamespace(id='owner', role='user')
    monkeypatch.setattr(relay.Users, 'get_user_by_id', lambda _id: user)
    monkeypatch.setattr(relay.Models, 'get_model_by_id', lambda *_args, **_kw: None)
    monkeypatch.setattr(new_api_billing, 'billing_model_metadata', lambda *_args, **_kw: None)
    monkeypatch.setattr(relay, '_wake_pending_relay_reconcile', lambda: None)
    monkeypatch.setattr(relay, '_RELAY_RECONCILE_MIN_AGE_MS', 0)
    monkeypatch.setattr(relay, '_RELAY_RECONCILE_CURSORS', {})
    monkeypatch.setattr(web_tool_prices, '_CACHE', {})
    monkeypatch.setattr(web_tool_prices, '_INFLIGHT', {})
    monkeypatch.setattr(web_tool_prices, '_fetch_tool_prices', AsyncMock(return_value={
        name: {'mode': 'request', 'request': 0.0125} for name in ('search', 'fetch')}))
    cfg = connection_config()
    settings = enabled_settings(cfg)
    save_billing_settings(settings)
    app = FastAPI()
    app.state.config = cfg
    request = Request({'type': 'http', 'method': 'POST', 'scheme': 'http',
                       'path': '/relay/runs/run/v1/tools/search', 'query_string': b'',
                       'headers': [], 'app': app})
    request.state.token = SimpleNamespace(credentials='signed-run-token')
    claims = {'id': user.id, 'harness_relay': True, 'agent_run_id': 'run', 'web_tools': ['search', 'fetch']}
    monkeypatch.setattr(relay, 'decode_token', lambda _token: claims)
    credit_check = Mock()
    monkeypatch.setattr(relay, 'ensure_sufficient_credit', credit_check)
    upstream = SimpleNamespace(status=200,
        headers={'Content-Type': 'application/json', 'X-Oneapi-Request-Id': 'receipt'},
        read=AsyncMock(return_value=b'{"results":[{"url":"https://result.test"}]}'), release=Mock())
    post = AsyncMock(return_value=upstream)
    monkeypatch.setattr(relay, '_get_relay_http_session', AsyncMock(return_value=SimpleNamespace(post=post)))
    receipts, lookups = {}, []

    async def resolve(usage, *, request_id, base_url, api_key, **_kwargs):
        lookups.append((request_id, base_url, api_key))
        record = receipts.get(request_id)
        return (merge_new_api_billing_record(usage, record), record) if record else (usage, None)

    monkeypatch.setattr(relay, 'resolve_new_api_usage', resolve)

    async def invoke(tool='search', body=None, **kwargs):
        return await relay.harness_web_tool_relay(request, 'run', tool,
            body if body is not None else {'query': 'offline query', 'count': 5},
            x_wanglab_agent_run_id=kwargs.pop('header', None), user=kwargs.pop('user', user), **kwargs)

    run = Agents.get_run('run', user_id=user.id)
    yield SimpleNamespace(engine=engine, user=user, run=run, cfg=cfg, app=app, request=request,
        settings=settings, claims=claims, credit_check=credit_check, upstream=upstream,
        post=post, receipts=receipts, lookups=lookups, invoke=invoke)
    engine.dispose()


def test_defaults_validation_and_independent_capabilities():
    defaults = BillingSettings()
    assert not defaults.web_tools.search.enabled and defaults.web_tools.fetch.enabled
    assert defaults.web_tools.search.model_dump() == {'enabled': False, 'result_count': 8, 'timeout_seconds': 45}
    cfg = connection_config()
    settings = enabled_settings(cfg, fetch=False)
    assert web_tool_capabilities(cfg, defaults) == []
    defaults.web_tools.connection_ref = web_tool_connections(cfg)[0]['ref']
    assert web_tool_capabilities(cfg, defaults) == ['fetch']
    disabled = BillingSettings(web_tools={'connection_ref': defaults.web_tools.connection_ref,
                                          'fetch': {'enabled': False}})
    assert web_tool_capabilities(cfg, disabled) == []
    cfg_without_keys = connection_config()
    cfg_without_keys.OPENAI_API_KEYS = []
    assert web_tool_capabilities(cfg_without_keys, defaults) == []
    assert web_tool_capabilities(cfg, settings) == ['search']
    snapshot = web_tool_request_snapshot(settings, 'search')
    assert snapshot == {'tool': 'search', 'quantity': 1, 'pricing_source': 'new_api',
                        'connection_ref': settings.web_tools.connection_ref}
    assert BillingSettings(web_tools={'search': {'coefficient': '0.025'}}).web_tools.search.model_dump() == {'enabled': False, 'result_count': 8, 'timeout_seconds': 45}
    assert billing_policy.model_cost_multiplier('web_search', settings=settings) == 1
    assert billing_policy.model_cost_multiplier('web_fetch', settings=settings) == 1


@pytest.mark.parametrize('field,value', [('result_count', 0), ('result_count', 21), ('result_count', True),
    ('result_count', 1.5), ('timeout_seconds', 4), ('timeout_seconds', 181), ('timeout_seconds', False)])
def test_search_limits_reject_invalid_administrator_values(field, value):
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        BillingSettings(web_tools={'search': {field: value}})


@pytest.mark.asyncio
@pytest.mark.parametrize('requested,expected', [(None, 6), (3, 3), (20, 6)])
async def test_search_uses_admin_default_clamps_model_count_and_sets_request_timeout(runtime, requested, expected):
    runtime.settings.web_tools.search.result_count = 6
    runtime.settings.web_tools.search.timeout_seconds = 17
    save_billing_settings(runtime.settings)
    body = {'query': 'offline query', 'need_content': False}
    if requested is not None:
        body['count'] = requested
    await runtime.invoke(body=body)
    assert runtime.post.call_args.kwargs['json'] == {**body, 'count': expected}
    timeout = runtime.post.call_args.kwargs['timeout']
    assert timeout.total == 17 and timeout.connect == 10
    runtime.post.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize('count', [0, 21, True, 2.5, '8'])
async def test_search_invalid_model_count_never_calls_upstream(runtime, count):
    with pytest.raises(HTTPException) as error:
        await runtime.invoke(body={'query': 'offline query', 'count': count})
    assert error.value.status_code == 422
    runtime.post.assert_not_awaited()


def test_connection_reorder_key_rotation_delete_and_ambiguous_ids():
    cfg = connection_config()
    settings = enabled_settings(cfg)
    ref = settings.web_tools.connection_ref
    assert 'private-key' not in ref and 'gateway.test' not in ref
    cfg.OPENAI_API_BASE_URLS.reverse()
    cfg.OPENAI_API_KEYS.reverse()
    assert resolve_web_tool_connection(cfg, settings)['key'] == 'private-key-a'
    cfg.OPENAI_API_KEYS[1] = 'rotated'
    assert resolve_web_tool_connection(cfg, settings) is None
    cfg.OPENAI_API_KEYS[1] = 'private-key-a'
    cfg.OPENAI_API_BASE_URLS.pop()
    cfg.OPENAI_API_KEYS.pop()
    assert web_tool_capabilities(cfg, settings) == []
    cfg = connection_config()
    cfg.OPENAI_API_CONFIGS = {'0': {'id': 'stable'}, '1': {'id': 'stable'}}
    assert resolve_web_tool_connection(cfg, enabled_settings(cfg)) is None


@pytest.mark.parametrize('url', ['https://user:secret@gateway.test/v1', 'https://gateway.test/v1?key=secret',
                               'https://gateway.test/v1#secret', 'not-a-url', 'https://[invalid'])
def test_invalid_connection_urls_are_not_offered(url):
    cfg = connection_config()
    cfg.OPENAI_API_BASE_URLS = [url]
    assert web_tool_connections(cfg) == []


def test_shared_protocol_slots_offer_one_connection_but_distinct_tokens_and_ids_stay_distinct():
    cfg = connection_config()
    cfg.OPENAI_API_BASE_URLS = ['https://gateway.test/v1'] * 5
    cfg.OPENAI_API_KEYS = ['same-secret'] * 5
    cfg.OPENAI_API_CONFIGS = {str(i): {'api_type': api_type} for i, api_type in enumerate(
        ('anthropic', 'image', 'responses', 'gemini', 'openai'))}
    assert len(web_tool_connections(cfg)) == len(web_tool_connection_options(cfg)) == 1
    cfg.OPENAI_API_KEYS[-1] = 'different-secret'
    options = web_tool_connection_options(cfg)
    assert len(options) == len({item['ref'] for item in options}) == 2
    assert len({item['label'] for item in options}) == 2
    assert 'secret' not in json.dumps(options)
    cfg.OPENAI_API_CONFIGS = {'0': {'id': 'first'}, '1': {'id': 'second'}}
    assert len(web_tool_connection_options(cfg)) == 4


def test_admin_config_has_only_safe_refs_and_preserves_existing_data(runtime, monkeypatch):
    app = runtime.app
    app.include_router(configs.router, prefix='/configs')
    current = SimpleNamespace(id='owner', role='admin')
    app.dependency_overrides[auth.get_current_user] = lambda: current
    monkeypatch.setattr(configs, 'invalidate_model_directory', AsyncMock())
    with TestClient(app) as client:
        response = client.get('/configs/models')
        assert response.status_code == 200, response.text
        body = response.json()
        assert 'private-key' not in response.text
        assert all(set(item) == {'ref', 'label'} for item in body['WEB_TOOL_CONNECTIONS'])
        body['EXPECTED_MODEL_BILLING'] = json.loads(json.dumps(body['MODEL_BILLING']))
        body['MODEL_BILLING']['web_tools']['connection_ref'] = 'missing-ref'
        assert client.post('/configs/models', json=body).status_code == 422
        assert load_billing_settings()[0] == runtime.settings
        body['MODEL_BILLING']['web_tools']['connection_ref'] = runtime.settings.web_tools.connection_ref
        body['MODEL_BILLING']['web_tools']['fetch']['enabled'] = False
        saved = client.post('/configs/models', json=body)
        assert saved.status_code == 200, saved.text
        assert 'private-key' not in saved.text
        assert load_billing_settings()[0].web_tools.fetch.enabled is False
        prices = client.get('/configs/models/web-tools/prices', params={'connection_ref': runtime.settings.web_tools.connection_ref})
        assert prices.status_code == 200 and prices.json()['prices']['search']['request'] == 0.0125
        assert 'private-key' not in prices.text
        body.pop('MODEL_BILLING')
        body.pop('EXPECTED_MODEL_BILLING')
        assert client.post('/configs/models', json=body).status_code == 200
        assert load_billing_settings()[0].web_tools.fetch.enabled is False
        current.role = 'user'
        assert client.get('/configs/models').status_code == 401
    with Session(runtime.engine) as db:
        assert db.query(config.Config).one().data['other'] == {'keep': True}


def test_search_claims_follow_tools_configuration_independently_of_chat(runtime):
    for provider in ('openai', 'anthropic', 'google', 'deepseek', 'unknown'):
        claims = harness_runtime.harness_search_route_claims(runtime.run,
            {'id': 'unrelated-chat', 'catalogProvider': provider}, config=runtime.cfg)
        assert claims['web_tools'] == ['search', 'fetch']
        assert 'private-key' not in json.dumps(claims)
        assert 'connection_ref' not in claims
    save_billing_settings(enabled_settings(runtime.cfg, search=False, fetch=True))
    assert harness_runtime.harness_search_route_claims(runtime.run, {}, config=runtime.cfg)['web_tools'] == ['fetch']
    save_billing_settings(BillingSettings())
    assert 'web_tools' not in harness_runtime.harness_search_route_claims(runtime.run, {}, config=runtime.cfg)


@pytest.mark.asyncio
@pytest.mark.parametrize('mutation,expected', [
    ('other_user', 403), ('other_run', 403), ('header', 403), ('no_capability', 403),
    ('string_capability', 403), ('no_identity', 403), ('disabled', 409), ('connection_deleted', 409),
    ('invalid_run', 409), ('unknown_tool', 404), ('body_model', 422), ('blank_query', 422),
])
async def test_relay_denies_invalid_identity_capability_and_body(runtime, mutation, expected):
    kwargs = {}
    if mutation == 'other_user': runtime.claims['id'] = 'other'
    if mutation == 'other_run': runtime.claims['agent_run_id'] = 'other'
    if mutation == 'header': kwargs['header'] = 'other'
    if mutation == 'no_capability': runtime.claims.pop('web_tools')
    if mutation == 'string_capability': runtime.claims['web_tools'] = 'search'
    if mutation == 'no_identity': runtime.claims.pop('harness_relay')
    if mutation == 'disabled': save_billing_settings(BillingSettings())
    if mutation == 'connection_deleted': runtime.cfg.OPENAI_API_BASE_URLS.clear()
    if mutation == 'invalid_run':
        with Session(runtime.engine) as db:
            db.query(AgentRun).update({'status': 'failed'})
            db.commit()
    if mutation == 'unknown_tool': kwargs['tool'] = 'other'
    if mutation == 'body_model': kwargs['body'] = {'query': 'hello', 'model': 'forged'}
    if mutation == 'blank_query': kwargs['body'] = {'query': ' '}
    with pytest.raises(HTTPException) as error:
        await runtime.invoke(**kwargs)
    assert error.value.status_code == expected
    runtime.post.assert_not_awaited()
    with Session(runtime.engine) as db:
        assert db.query(AgentUsage).count() == db.query(CreditLog).count() == 0


@pytest.mark.asyncio
@pytest.mark.parametrize('tool,body,payload', [
    ('search', {'query': 'one query', 'count': 5}, b'{"results":[{"url":"https://result.test"}]}'),
    ('fetch', {'url': 'https://page.test'}, b'{"url":"https://page.test","content":"hello"}'),
])
async def test_success_passthrough_uses_receipt_price_and_zero_token_billing(runtime, tool, body, payload):
    runtime.upstream.read.return_value = payload
    response = await runtime.invoke(tool, body)
    assert response.status_code == 200 and response.body == payload
    call = runtime.post.call_args
    assert call.args == (f'https://gateway.test/v1/tools/{tool}',)
    assert call.kwargs['json'] == body and 'model' not in call.kwargs['json']
    assert call.kwargs['headers']['Authorization'] == 'Bearer private-key-a'
    assert call.kwargs['allow_redirects'] is False
    runtime.credit_check.assert_called_once()
    with Session(runtime.engine) as db:
        pending = db.query(AgentUsage).one()
        assert pending.provider_usage['new_api_billing_pending'] is True
        assert pending.provider_usage['wanglab_web_tool']['pricing_source'] == 'new_api'
        assert 'coefficient' not in pending.provider_usage['wanglab_web_tool']
        assert 'private-key' not in json.dumps(pending.provider_usage)
        assert db.query(CreditLog).count() == 0
    save_billing_settings(BillingSettings(default_multiplier='99', web_tools=runtime.settings.web_tools))
    runtime.receipts['receipt'] = NewAPIBillingRecord.from_log('receipt', {
        'request_id': 'receipt', 'model_name': f'web_{tool}', 'quota': 6250,
        'prompt_tokens': 0, 'completion_tokens': 0,
    })
    assert await relay.reconcile_pending_relay_billing_once(runtime.app) == 1
    assert await relay.reconcile_pending_relay_billing_once(runtime.app) == 0
    with Session(runtime.engine) as db:
        settled = db.query(AgentUsage).one()
        assert settled.cost['new_api_quota'] == 6250
        assert settled.cost['new_api_billing_multiplier'] == '1'
        assert new_api_billed_cost(settled.cost) == Decimal('0.0125')
        assert settled.uncached_input_tokens == settled.output_tokens == 0
        assert db.query(Credit).one().credit == Decimal('9.9875')
        log = db.query(CreditLog).one()
        assert log.idempotency_key == 'provider:receipt'
        assert log.summary['api_params']['model']['id'] == f'web_{tool}'
        assert log.summary['api_params']['model']['name'] == f'web_{tool}'
        assert CreditLogSimpleModel.model_validate({'user_id': 'owner', 'detail': log.summary}).detail.usage.total_price == Decimal('0.0125')
        charges = billing_records(user_ids=['owner'])
        assert db.scalar(select(func.sum(charges.c.total_cost))) == Decimal('0.0125')
        summary = Agents.billing_summary('session', 'owner', db=db)
        assert summary['state'] == 'settled' and summary['conversationCost'] == '0.0125'
        assert summary['toolUsage'] == {f'web_{tool}': {'successfulRequests': 1, 'totalCost': '0.0125'}}
    # Replayed response and a later price change cannot overwrite or charge this receipt again.
    await runtime.invoke(tool, body)
    assert await relay.reconcile_pending_relay_billing_once(runtime.app) == 0
    with Session(runtime.engine) as db:
        assert db.query(AgentUsage).count() == db.query(CreditLog).count() == 1
        assert db.query(Credit).one().credit == Decimal('9.9875')
    # A later upstream price affects only its own new consume receipt.
    runtime.upstream.headers['X-Oneapi-Request-Id'] = 'new-price'
    runtime.receipts['new-price'] = NewAPIBillingRecord.from_log('new-price', {
        'request_id': 'new-price', 'model_name': f'web_{tool}', 'quota': 12500,
        'prompt_tokens': 0, 'completion_tokens': 0,
    })
    await runtime.invoke(tool, body)
    assert await relay.reconcile_pending_relay_billing_once(runtime.app) == 1
    with Session(runtime.engine) as db:
        assert db.query(Credit).one().credit == Decimal('9.9625')
        assert Agents.billing_summary('session', 'owner', db=db)['toolUsage'][f'web_{tool}'] == {
            'successfulRequests': 2, 'totalCost': '0.0375'}


@pytest.mark.asyncio
@pytest.mark.parametrize('tool,payload', [('search', b'{"results":[]}'), ('fetch', b'{"content":""}')])
async def test_empty_success_is_terminal_free_without_pending_or_credit(runtime, tool, payload):
    runtime.upstream.read.return_value = payload
    response = await runtime.invoke(tool, {'query': 'empty'} if tool == 'search' else {'url': 'https://empty.test'})
    assert response.body == payload
    assert await relay.reconcile_pending_relay_billing_once(runtime.app) == 0
    with Session(runtime.engine) as db:
        row = db.query(AgentUsage).one()
        assert row.provider_usage['wanglab_web_tool_state'] == 'free'
        assert not row.provider_usage.get('new_api_billing_pending')
        assert row.cost['total_price'] == 0
        assert db.query(CreditLog).count() == 0
        summary = Agents.billing_summary('session', 'owner', db=db)
        assert summary['state'] == 'settled' and summary['conversationCost'] == '0'
        assert 'toolUsage' not in summary


@pytest.mark.asyncio
@pytest.mark.parametrize('status', [400, 401, 429, 500, 302])
async def test_upstream_errors_pass_through_without_receipt_or_fallback(runtime, status):
    runtime.upstream.status = status
    runtime.upstream.read.return_value = b'{"error":"upstream"}'
    response = await runtime.invoke()
    assert response.status_code == status and response.body == b'{"error":"upstream"}'
    runtime.post.assert_awaited_once()
    with Session(runtime.engine) as db:
        assert db.query(AgentUsage).count() == db.query(CreditLog).count() == 0


@pytest.mark.asyncio
@pytest.mark.parametrize('failure', [TimeoutError(), aiohttp.ClientPayloadError('closed'), asyncio.CancelledError()])
async def test_lost_response_preserves_recoverable_request_identity(runtime, failure):
    runtime.upstream.read.side_effect = failure
    with pytest.raises(asyncio.CancelledError if isinstance(failure, asyncio.CancelledError) else HTTPException):
        await runtime.invoke()
    runtime.upstream.release.assert_called_once()
    with Session(runtime.engine) as db:
        pending = db.query(AgentUsage).one()
        assert pending.provider_usage['new_api_billing_pending']
        assert pending.provider_usage['wanglab_web_tool']['pricing_source'] == 'new_api'
        assert db.query(CreditLog).count() == 0
    runtime.receipts['receipt'] = NewAPIBillingRecord.from_log('receipt', {
        'request_id': 'receipt', 'model_name': 'web_search', 'quota': 6250,
    })
    assert await relay.reconcile_pending_relay_billing_once(runtime.app) == 1


@pytest.mark.asyncio
async def test_pending_reconciliation_uses_original_connection_and_rejects_chat_receipt(runtime):
    # Another token at the same endpoint must not hijack this request's lookup.
    runtime.cfg.OPENAI_API_BASE_URLS[1] = runtime.cfg.OPENAI_API_BASE_URLS[0]
    await runtime.invoke()
    runtime.cfg.OPENAI_API_KEYS.reverse()
    runtime.receipts['receipt'] = NewAPIBillingRecord.from_log('receipt', {
        'request_id': 'receipt', 'model_name': 'unrelated-chat', 'quota': 6250,
    })
    assert await relay.reconcile_pending_relay_billing_once(runtime.app) == 0
    assert runtime.lookups[-1][2] == 'private-key-a'
    with Session(runtime.engine) as db:
        assert db.query(CreditLog).count() == 0
        assert db.query(AgentUsage).one().provider_usage['new_api_billing_pending']
    runtime.cfg.OPENAI_API_KEYS[1] = 'rotated'
    runtime.lookups.clear()
    assert await relay.reconcile_pending_relay_billing_once(runtime.app) == 0
    assert runtime.lookups == []


@pytest.mark.asyncio
async def test_distinct_http_queries_and_retries_each_have_one_charge(runtime):
    for index, query in enumerate(('first', 'second', 'first')):
        request_id = f'receipt-{index}'
        runtime.upstream.headers['X-Oneapi-Request-Id'] = request_id
        await runtime.invoke(body={'query': query, 'count': 1 if index == 0 else 20})
        runtime.receipts[request_id] = NewAPIBillingRecord.from_log(request_id, {
            'request_id': request_id, 'model_name': 'web_search', 'quota': 6250,
        })
    assert await relay.reconcile_pending_relay_billing_once(runtime.app) == 3
    with Session(runtime.engine) as db:
        assert db.query(AgentUsage).count() == db.query(CreditLog).count() == 3
        assert db.query(Credit).one().credit == Decimal('9.9625')
        assert Agents.billing_summary('session', 'owner', db=db)['toolUsage'] == {
            'web_search': {'successfulRequests': 3, 'totalCost': '0.0375'}}


@pytest.mark.asyncio
async def test_provider_cannot_inject_local_tool_price(runtime):
    await relay._record_relay_usage(run=runtime.run, user_id=runtime.user.id,
        raw_usage={'wanglab_web_tool': {'tool': 'search', 'coefficient': '99'},
                   'wanglab_web_tool_state': 'free'},
        provider_response_id=None, request_hash='forgery', provider_request_id='forged',
        billing_base_url='https://gateway.test/v1', credit_model_id='unrelated-chat')
    with Session(runtime.engine) as db:
        provider_usage = db.query(AgentUsage).one().provider_usage
        assert 'wanglab_web_tool' not in provider_usage
        assert 'wanglab_web_tool_state' not in provider_usage


@pytest.mark.asyncio
async def test_price_catalog_has_separate_available_tools_without_chat_entries(runtime, monkeypatch):
    monkeypatch.setattr(dsh_web, '_authorized_model_catalog', lambda *_args: {})
    result = await models.get_model_prices(runtime.request, runtime.user)
    assert result['items'] == []
    assert result['tools'] == [
        {'id': 'web_search', 'name': 'web_search', 'price': {'mode': 'request', 'request': 0.0125}},
        {'id': 'web_fetch', 'name': 'web_fetch', 'price': {'mode': 'request', 'request': 0.0125}},
    ]
    save_billing_settings(enabled_settings(runtime.cfg, search=False))
    assert [x['id'] for x in (await models.get_model_prices(runtime.request, runtime.user))['tools']] == ['web_search', 'web_fetch']
    runtime.cfg.OPENAI_API_KEYS.clear()
    assert (await models.get_model_prices(runtime.request, runtime.user))['tools'] == []


def test_tool_price_projection_reads_only_fixed_request_prices_and_known_groups():
    def payload(expression='tier("request", fixed(0.0125))'):
        return {'success': True, 'group_ratio': {'default': 1}, 'data': [
            {'model_name': f'web_{tool}', 'enable_groups': ['default'],
             'quota_type': 1, 'model_price': 0.0125, 'billing_expr': expression}
            for tool in ('search', 'fetch')]}
    assert web_tool_prices.project_tool_prices(payload()) == {
        tool: {'mode': 'request', 'request': 0.0125} for tool in ('search', 'fetch')}
    for expression in ('tier("request", fixed(unknown))', 'fixed(0.0125)', 'tier("request", fixed(0.0125 * 2))'):
        assert web_tool_prices.project_tool_prices(payload(expression)) == web_tool_prices.unavailable_tool_prices()
    ambiguous = payload()
    ambiguous['data'][0]['enable_groups'] = ['default', 'other']
    assert web_tool_prices.project_tool_prices(ambiguous)['search'] == {'mode': 'unavailable'}
    assert web_tool_prices.project_tool_prices(ambiguous, configured_group='default')['search']['request'] == 0.0125


@pytest.mark.asyncio
async def test_tool_price_cache_coalesces_readers_refreshes_and_never_estimates_failures(runtime, monkeypatch):
    fetch = web_tool_prices._fetch_tool_prices
    reference = runtime.settings.web_tools.connection_ref
    values = await asyncio.gather(*[web_tool_prices.get_web_tool_prices(runtime.cfg, reference) for _ in range(8)])
    assert all(value['search']['request'] == 0.0125 for value in values)
    fetch.assert_awaited_once()
    values[0]['search']['request'] = 99
    assert (await web_tool_prices.get_web_tool_prices(runtime.cfg, reference))['search']['request'] == 0.0125
    fetch.return_value = {tool: {'mode': 'request', 'request': 0.025} for tool in ('search', 'fetch')}
    for key, (_, result) in web_tool_prices._CACHE.items():
        web_tool_prices._CACHE[key] = (0, result)
    assert (await web_tool_prices.get_web_tool_prices(runtime.cfg, reference))['search']['request'] == 0.025
    web_tool_prices._CACHE.clear()
    fetch.side_effect = TimeoutError()
    assert await web_tool_prices.get_web_tool_prices(runtime.cfg, reference) == web_tool_prices.unavailable_tool_prices()
    before = fetch.await_count
    assert await web_tool_prices.get_web_tool_prices(runtime.cfg, reference) == web_tool_prices.unavailable_tool_prices()
    assert fetch.await_count == before
