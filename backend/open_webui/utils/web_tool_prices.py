"""Small, shared cache for on-demand New API tool price display."""

import asyncio
import copy
import hashlib
import time
from decimal import Decimal

import aiohttp

from open_webui.env import AIOHTTP_CLIENT_SESSION_SSL
from open_webui.utils.model_prices import _number, project_price
from open_webui.utils.new_api_billing import normalize_new_api_base_url
from open_webui.utils.web_tools import WEB_TOOL_MODELS, resolve_web_tool_connection_ref

_CACHE_TTL = 30
_FAILURE_TTL = 5
_CACHE = {}
_INFLIGHT = {}


def unavailable_tool_prices():
    return {tool: {'mode': 'unavailable'} for tool in WEB_TOOL_MODELS}


def project_tool_prices(payload, *, configured_group=''):
    prices = unavailable_tool_prices()
    if not isinstance(payload, dict) or payload.get('success') is not True:
        return prices
    rows, ratios = payload.get('data'), payload.get('group_ratio')
    if not isinstance(rows, list) or not isinstance(ratios, dict):
        return prices
    for tool, model in WEB_TOOL_MODELS.items():
        matches = [row for row in rows if isinstance(row, dict) and row.get('model_name') == model]
        if len(matches) != 1:
            continue
        row = matches[0]
        groups = row.get('enable_groups')
        if not isinstance(groups, list) or not groups:
            continue
        # Legacy connections have no group setting. Only the unambiguous
        # default route is displayed; never guess among multiple group prices.
        group = configured_group or ('default' if groups == ['default'] else '')
        if not group or group not in groups:
            continue
        ratio = _number(ratios.get(group))
        price = project_price(row)
        if ratio is None or price.get('mode') != 'request':
            continue
        prices[tool] = {'mode': 'request', 'request': float(Decimal(str(price['request'])) * ratio)}
    return prices


async def _fetch_tool_prices(root, configured_group):
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=3)) as session:
        async with session.get(f'{root}/api/pricing', ssl=AIOHTTP_CLIENT_SESSION_SSL,
                               allow_redirects=False) as response:
            if response.status != 200:
                return unavailable_tool_prices()
            return project_tool_prices(await response.json(), configured_group=configured_group)


async def get_web_tool_prices(config, connection_ref):
    """Fetch only for settings/market requests, coalescing concurrent readers."""
    connection = resolve_web_tool_connection_ref(config, connection_ref)
    if connection is None:
        return unavailable_tool_prices()
    root = normalize_new_api_base_url(connection['url'])
    group = str(connection['config'].get('new_api_group') or connection['config'].get('group') or '')
    identity = hashlib.sha256(f"{root}\0{connection['key']}\0{group}".encode()).hexdigest()
    cached = _CACHE.get(identity)
    if cached and cached[0] > time.monotonic():
        return copy.deepcopy(cached[1])
    task_key = (asyncio.get_running_loop(), identity)
    task = _INFLIGHT.get(task_key)
    if task is None:
        async def fetch():
            try:
                result = await _fetch_tool_prices(root, group)
            except (aiohttp.ClientError, TimeoutError, ValueError, TypeError):
                result = unavailable_tool_prices()
            ttl = _CACHE_TTL if any(item['mode'] == 'request' for item in result.values()) else _FAILURE_TTL
            if len(_CACHE) >= 128:
                _CACHE.clear()
            _CACHE[identity] = (time.monotonic() + ttl, result)
            return result
        task = asyncio.create_task(fetch())
        _INFLIGHT[task_key] = task
        task.add_done_callback(lambda done: _INFLIGHT.pop(task_key, None))
    return copy.deepcopy(await asyncio.shield(task))
