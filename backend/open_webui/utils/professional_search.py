"""Configured MCP search with run receipts and per-request credit settlement."""

import asyncio
import copy
import json
import time
from decimal import Decimal
from urllib.parse import urlsplit

import aiohttp
from fastapi import HTTPException
from pydantic import BaseModel, Field, SecretStr, field_validator


class ProfessionalSearchConfig(BaseModel):
    enabled: bool = False
    name: str = Field(default='Professional search', min_length=1, max_length=128)
    tool_name: str = Field(default='dataPro_search', pattern=r'^[A-Za-z0-9_.:-]{1,128}$')
    url: str = 'https://datapro.hqd.cn-beijing.volces.com/mcp'
    key: SecretStr = SecretStr('')
    price: Decimal = Field(default=Decimal('0.075'), ge=0, le=100, decimal_places=6, allow_inf_nan=False)

    @field_validator('url')
    @classmethod
    def validate_url(cls, value):
        value = value.strip().rstrip('/')
        parts = urlsplit(value)
        if parts.scheme != 'https' or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError('Use an HTTPS MCP endpoint without credentials or query parameters')
        return value

    def public(self):
        return {**self.model_dump(mode='json', exclude={'key'}), 'key': '', 'key_saved': bool(self.key.get_secret_value())}


def load_professional_search():
    from open_webui.config import Config
    from open_webui.internal.db import get_db
    with get_db() as db:
        row = db.query(Config.data['tools']['professional_search']).order_by(Config.id.desc()).first()
    return ProfessionalSearchConfig.model_validate(row[0] or {}) if row else ProfessionalSearchConfig()


def save_professional_search(value: ProfessionalSearchConfig):
    from open_webui import config
    with config.get_db() as db:
        entry = db.query(config.Config).order_by(config.Config.id.desc()).with_for_update().first()
        data = copy.deepcopy(entry.data if entry else config.DEFAULT_CONFIG)
        previous = data.setdefault('tools', {}).get('professional_search', {})
        key = value.key.get_secret_value() or previous.get('key', '')
        if value.enabled and not key:
            raise ValueError('API key is required')
        data['tools']['professional_search'] = {**value.model_dump(mode='json', exclude={'key'}), 'key': key}
        config.CONFIG_DATA, config.CONFIG_VERSION = config._save_to_db_in_session(db, data)
    return load_professional_search()


def decode_mcp_response(raw: str, request_id: int):
    """Accept JSON and SSE responses, matching only the current RPC reply."""
    candidates = [raw] if raw.lstrip().startswith('{') else [
        '\n'.join(line[5:].lstrip() for line in event.splitlines() if line.startswith('data:'))
        for event in raw.replace('\r\n', '\n').split('\n\n')
    ]
    for candidate in candidates:
        if not candidate.strip():
            continue
        try:
            payload = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(payload, dict) and payload.get('id') == request_id:
            if 'error' in payload or not isinstance(payload.get('result'), dict):
                raise HTTPException(502, 'Professional search returned an MCP error')
            return payload['result']
    raise HTTPException(502, 'Professional search returned an invalid MCP response')


def search_result(result: dict):
    if result.get('isError'):
        raise HTTPException(502, 'Professional search failed; check the connection key and dataset access')
    payload = result.get('structuredContent')
    if not isinstance(payload, dict):
        payload = None
        for block in result.get('content', []):
            if isinstance(block, dict) and block.get('type') == 'text':
                try:
                    parsed = json.loads(block.get('text', ''))
                except (ValueError, TypeError):
                    continue
                if isinstance(parsed, dict):
                    payload = parsed
                    break
    if not isinstance(payload, dict) or payload.get('code') != 0 or not isinstance(payload.get('items'), list):
        raise HTTPException(502, 'Professional search did not return a successful result')
    # Preserve structured fields and service order; do not invent relevance scores.
    items, size = [], 0
    for item in payload['items']:
        encoded = json.dumps(item, ensure_ascii=False)
        if size + len(encoded) > 60000:
            if not items:
                items.append({'content_excerpt': encoded[:58000], 'truncated': True})
            break
        items.append(item)
        size += len(encoded)
    return {
        'items': items, 'total': len(payload['items']), 'truncated': len(items) < len(payload['items']) or any(isinstance(item, dict) and item.get('truncated') is True for item in items),
        **{key: payload[key] for key in ('dataset_type', 'trace_id', 'hint') if key in payload},
    }


async def query_professional_search(config: ProfessionalSearchConfig, query: str):
    headers = {'X-Agent-Plan-Key': config.key.get_secret_value(), 'Accept': 'application/json, text/event-stream'}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=90)) as session:
        async def rpc(method, params, identity=None):
            body = {'jsonrpc': '2.0', 'method': method, 'params': params}
            if identity is not None:
                body['id'] = identity
            async with session.post(config.url, headers=headers, json=body, allow_redirects=False) as response:
                if response.status not in (200, 202, 204):
                    raise HTTPException(502, f'Professional search connection failed (HTTP {response.status})')
                if response.headers.get('Mcp-Session-Id'):
                    headers['Mcp-Session-Id'] = response.headers['Mcp-Session-Id']
                chunks, count = [], 0
                async for chunk in response.content.iter_chunked(65536):
                    count += len(chunk)
                    if count > 2 * 1024 * 1024:
                        raise HTTPException(502, 'Professional search response is too large')
                    chunks.append(chunk)
                if identity is None:
                    return None
                return decode_mcp_response(b''.join(chunks).decode('utf-8'), identity)
        initialized = await rpc('initialize', {'protocolVersion': '2025-03-26', 'capabilities': {},
            'clientInfo': {'name': 'WanglabAI', 'version': '0.9.1'}}, 1)
        headers['MCP-Protocol-Version'] = initialized.get('protocolVersion', '2025-03-26')
        await rpc('notifications/initialized', {})
        result = await rpc('tools/call', {'name': config.tool_name, 'arguments': {'query': query}}, 2)
        return search_result(result)


async def execute_professional_search(request, run, user, arguments, *, call_id):
    from open_webui.models.agents import Agents
    from open_webui.models.credits import AddCreditForm, Credits, SetCreditFormDetail
    from open_webui.utils.credit.utils import ensure_sufficient_credit

    query = arguments.get('query')
    if set(arguments) != {'query'} or not isinstance(query, str) or not 1 <= len(query.strip()) <= 32000:
        raise HTTPException(422, 'Professional search requires a query of 1–32000 characters')
    receipt_id = f'professional-search:{run.id}:{call_id}'
    stored = await asyncio.to_thread(Agents.get_event_by_dedupe_key, run.id, receipt_id, user_id=user.id)
    if stored is None:
        config = await asyncio.to_thread(load_professional_search)
        if not config.enabled or not config.key.get_secret_value():
            raise HTTPException(503, 'Professional search connection is unavailable')
        ensure_sufficient_credit(str(user.id), request=request, metadata={'chat_id': run.chat_id})
        try:
            result = await query_professional_search(config, query.strip())
        except (aiohttp.ClientError, TimeoutError) as error:
            raise HTTPException(502, 'Professional search request failed') from error
        price = config.price if result['total'] else Decimal(0)
        stored = await asyncio.to_thread(Agents.append_event, run.id, 'tool.professional_search.result',
            {'result': result, 'price': str(price), 'occurred_at': int(time.time())},
            dedupe_key=receipt_id, ignorable=True,
            lease_owner=getattr(run, 'lease_owner', None), lease_generation=getattr(run, 'lease_generation', None))
    value = stored.data
    price = Decimal(value['price'])
    usage = {'configured_tool_request_id': receipt_id, 'configured_tool_billing_source': 'configured_tool',
             'wanglab_credit_model_id': 'web_research',
             'wanglab_web_tool': {'tool': 'web_research', 'quantity': 1},
             'total_cost': str(price), 'total_price': str(price), 'price_source': 'configured_tool'}
    await asyncio.to_thread(Credits.add_credit_by_user_id_once, AddCreditForm(
        user_id=user.id, amount=-price, idempotency_key=receipt_id, occurred_at=value['occurred_at'],
        detail=SetCreditFormDetail(api_path='/internal/v1/tools/execute',
            api_params={'model': {'id': 'web_research', 'name': 'web_research'}, 'agent_run_id': run.id},
            usage=usage, desc='Professional search')))
    await asyncio.to_thread(Agents.record_usage, run_id=run.id, user_id=user.id, provider='mcp',
        step_key=receipt_id, idempotency_key=receipt_id, usage={}, provider_usage=usage, cost=usage,
        lease_owner=getattr(run, 'lease_owner', None), lease_generation=getattr(run, 'lease_generation', None))
    return value['result']
