"""Professional search returns evidence and records exactly one priced receipt."""
import json
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlalchemy import select, func
from sqlalchemy.orm import Session

from open_webui.models.agents import Agents, AgentEvent, AgentUsage, AgentSession
from open_webui.models.credits import CreditLog, Credit
from open_webui.utils import professional_search as search
from open_webui.test.unit.test_web_tools import runtime


def test_configuration_masks_key_and_preserves_it_on_price_edit(runtime):
    first = search.save_professional_search(search.ProfessionalSearchConfig(enabled=True, key='test-secret'))
    assert first.price == Decimal('0.075')
    assert first.public()['key'] == '' and first.public()['key_saved']
    assert 'test-secret' not in json.dumps(first.public())
    second = search.save_professional_search(search.ProfessionalSearchConfig(enabled=True, price='0.09'))
    assert second.key.get_secret_value() == 'test-secret'
    assert second.price == Decimal('0.09')


@pytest.mark.parametrize('response', [
    {'isError': True, 'content': [{'type': 'text', 'text': '{"code":4011}'}]},
    {'content': [{'type': 'text', 'text': '{"code":4011,"items":[]}'}]},
    {'content': [{'type': 'text', 'text': 'invalid'}]},
])
def test_mcp_business_errors_never_look_like_success(response):
    with pytest.raises(HTTPException):
        search.search_result(response)


def test_mcp_json_and_sse_keep_structured_source_data():
    payload = {'jsonrpc': '2.0', 'id': 2, 'result': {'content': [{'type': 'text', 'text': json.dumps({
        'code': 0, 'items': [{'value': 3, 'unit': '%', 'source': 'IMF', 'date': '2025'}], 'dataset_type': 'macro',
    })}]}}
    for raw in [json.dumps(payload), 'event: message\r\ndata: '+json.dumps(payload)+'\r\n\r\n']:
        result = search.search_result(search.decode_mcp_response(raw, 2))
        assert result['items'][0] == {'value': 3, 'unit': '%', 'source': 'IMF', 'date': '2025'}
        assert result['truncated'] is False


@pytest.mark.asyncio
async def test_paid_query_replay_preserves_price_and_conversation_totals(runtime, monkeypatch):
    AgentEvent.__table__.create(runtime.engine)
    AgentSession.__table__.create(runtime.engine)
    with Session(runtime.engine) as db:
        db.add(AgentSession(id='session', user_id='owner', harness_session_id='dsh', created_at=1, updated_at=1))
        db.commit()
    runtime.run.lease_generation = None
    search.save_professional_search(search.ProfessionalSearchConfig(enabled=True, key='test-secret'))
    query = AsyncMock(return_value={'items': [{'source': 'public'}], 'total': 1, 'truncated': False})
    monkeypatch.setattr(search, 'query_professional_search', query)
    monkeypatch.setattr('open_webui.utils.credit.utils.ensure_sufficient_credit', lambda *a, **kw: None)
    result = await search.execute_professional_search(runtime.request, runtime.run, runtime.user, {'query': 'macro GDP'}, call_id='call-1')
    search.save_professional_search(search.ProfessionalSearchConfig(enabled=True, price='0.2'))
    assert await search.execute_professional_search(runtime.request, runtime.run, runtime.user, {'query': 'macro GDP'}, call_id='call-1') == result
    query.assert_awaited_once()
    with Session(runtime.engine) as db:
        assert db.scalar(select(func.count()).select_from(CreditLog)) == 1
        assert db.scalar(select(Credit.credit)) == Decimal('9.925')
        assert db.scalar(select(func.count()).select_from(AgentUsage)) == 1
    summary = Agents.billing_summary('session', 'owner')
    assert summary['conversationCost'] == '0.075'
    assert summary['turnToolUsage']['1']['web_research'] == {'successfulRequests': 1, 'totalCost': '0.075'}


@pytest.mark.asyncio
async def test_failed_or_disabled_search_does_not_charge(runtime, monkeypatch):
    AgentEvent.__table__.create(runtime.engine)
    AgentSession.__table__.create(runtime.engine)
    with Session(runtime.engine) as db:
        db.add(AgentSession(id='session', user_id='owner', harness_session_id='dsh', created_at=1, updated_at=1))
        db.commit()
    runtime.run.lease_generation = None
    query = AsyncMock(side_effect=HTTPException(502, 'upstream failure'))
    monkeypatch.setattr(search, 'query_professional_search', query)
    monkeypatch.setattr('open_webui.utils.credit.utils.ensure_sufficient_credit', lambda *a, **kw: None)
    with pytest.raises(HTTPException) as disabled:
        await search.execute_professional_search(runtime.request, runtime.run, runtime.user, {'query': 'macro GDP'}, call_id='call-1')
    assert disabled.value.status_code == 503
    query.assert_not_awaited()
    search.save_professional_search(search.ProfessionalSearchConfig(enabled=True, key='test-secret'))
    with pytest.raises(HTTPException):
        await search.execute_professional_search(runtime.request, runtime.run, runtime.user, {'query': 'macro GDP'}, call_id='call-2')
    with Session(runtime.engine) as db:
        assert db.scalar(select(func.count()).select_from(CreditLog)) == 0
        assert db.scalar(select(Credit.credit)) == Decimal('10')
