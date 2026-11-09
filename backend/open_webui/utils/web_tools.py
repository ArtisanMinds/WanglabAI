"""Run-scoped Search/Fetch routing with server-owned request metadata."""

import hashlib
from collections import Counter
from urllib.parse import urlsplit

from open_webui.utils.billing_settings import BillingSettings
from open_webui.utils.credit.summary import WEB_TOOL_MODEL_NAMES

WEB_TOOL_MODELS = {'search': 'deepseek-search', 'fetch': 'deepseek-fetch'}
WEB_TOOL_NAMES = {tool: WEB_TOOL_MODEL_NAMES[model] for tool, model in WEB_TOOL_MODELS.items()}


def web_tool_connections(config):
    """Resolve enabled existing connections without exposing their credentials.

    Existing explicit IDs take precedence. Legacy connections use an opaque
    URL/credential identity so reordering cannot select another connection's
    key. Rotating a legacy key requires selecting its connection again.
    """
    urls = getattr(config, 'OPENAI_API_BASE_URLS', ()) or ()
    keys = getattr(config, 'OPENAI_API_KEYS', ()) or ()
    configs = getattr(config, 'OPENAI_API_CONFIGS', {}) or {}
    configs = configs if isinstance(configs, dict) else {}
    connections = []
    seen = set()
    for index, value in enumerate(urls):
        url = str(value or '').strip().rstrip('/')
        entry = configs.get(str(index), configs.get(index, configs.get(url, {})))
        entry = entry if isinstance(entry, dict) else {}
        key = str(keys[index] or '') if index < len(keys) else ''
        try:
            parts = urlsplit(url)
        except ValueError:
            continue
        if entry.get('enable', True) is False or not key or parts.scheme not in {'http', 'https'}:
            continue
        if parts.username or parts.password or parts.query or parts.fragment or not parts.hostname:
            continue
        identity = str(entry.get('id') or entry.get('connection_id') or '').strip()
        ref = ('id:' + identity) if identity else 'route:' + hashlib.sha256(f'{url}\0{key}'.encode()).hexdigest()
        identity_key = (ref, url, key)
        if identity_key in seen:
            continue
        seen.add(identity_key)
        connections.append({'ref': ref, 'label': str(entry.get('name') or parts.netloc),
                            'url': url, 'key': key, 'config': entry, 'index': index})
    return connections


def web_tool_connection_options(config):
    """Expose unique, selectable references and readable labels, never secrets."""
    connections = web_tool_connections(config)
    refs = Counter(item['ref'] for item in connections)
    connections = [item for item in connections if refs[item['ref']] == 1]
    labels = Counter(item['label'] for item in connections)
    positions = Counter()
    options = []
    for item in connections:
        label = item['label']
        positions[label] += 1
        if labels[label] > 1:
            label = f'{label} ({positions[label]})'
        options.append({'ref': item['ref'], 'label': label})
    return options


def resolve_web_tool_connection(config, settings: BillingSettings):
    return resolve_web_tool_connection_ref(config, settings.web_tools.connection_ref)


def resolve_web_tool_connection_ref(config, connection_ref: str):
    """Return exactly one saved connection; missing or ambiguous identities deny access."""
    matches = [item for item in web_tool_connections(config)
               if item['ref'] == connection_ref]
    if not matches:
        return None
    identities = {(item['url'], item['key']) for item in matches}
    return matches[0] if len(identities) == 1 else None


def web_tool_capabilities(config, settings: BillingSettings):
    if not resolve_web_tool_connection(config, settings):
        return []
    return [name for name in WEB_TOOL_MODELS if getattr(settings.web_tools, name).enabled]


def web_tool_request_snapshot(settings: BillingSettings, tool: str):
    """Bind one request to its connection; New API's consume row owns price."""
    return {'tool': tool, 'quantity': 1, 'pricing_source': 'new_api',
            'connection_ref': settings.web_tools.connection_ref}


def billable_web_tool_response(tool: str, payload):
    if not isinstance(payload, dict):
        return False
    if tool == 'search':
        results = payload.get('results')
        return isinstance(results, list) and bool(results)
    content = payload.get('content')
    return isinstance(content, str) and bool(content)
