import hashlib
import json
from contextlib import nullcontext
import threading
from email.parser import BytesParser
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, MagicMock

import aiohttp
import pytest
from fastapi import HTTPException
from starlette.requests import Request
from starlette.websockets import WebSocket

from open_webui.routers import dsh_web
from open_webui.routers import dsh_attachments
from open_webui.internal import db as internal_db
from open_webui.utils.dsh_scope_wire import ScopedStreams, internal_request
from open_webui.utils.dsh_workspace_wire import binary_response, file_metadata, text_page


@pytest.fixture(autouse=True)
def non_folder_native_scope(monkeypatch):
    monkeypatch.setattr(dsh_web, '_current_folder_file_scope', AsyncMock(return_value=None))


async def chunks(*values):
    for value in values:
        yield value


@pytest.mark.asyncio
async def test_prompt_file_marker_uses_exact_native_name_and_actual_committed_path(monkeypatch):
    record = SimpleNamespace(id="original", filename="paste.txt", meta={"data": {
        "native_receipt_id": "receipt", "native_session_id": "session",
        "native_file_ref": {"attachmentId": "sha256:" + "a" * 64, "name": "paste.txt", "bytes": 8},
    }})
    db = MagicMock()
    db.query.return_value.filter.return_value.all.return_value = [record]
    monkeypatch.setattr(internal_db, "get_db", lambda: nullcontext(db))
    commit = AsyncMock(return_value={"path": "paste (1).txt", "absolute_path": "/workspace/ral/paste (1).txt"})
    monkeypatch.setattr(dsh_attachments, "commit_attachment", commit)
    content = [{"type": "file", "receiptId": "receipt"}, {"type": "text", "text": "translate"}]
    user, context = SimpleNamespace(id="owner"), SimpleNamespace(chat_id="chat")
    output = await dsh_web._commit_native_prompt_files(None, user, context, "session", content)
    assert output[0] == content[0] and output[-1] == content[-1]
    assert output[1] == {"type": "text", "text": '\n<wangh-workspace-file>{"name":"paste.txt","path":"/workspace/ral/paste (1).txt"}</wangh-workspace-file>\n'}
    commit.assert_awaited_once_with(None, "chat", "original", user)


@pytest.mark.asyncio
@pytest.mark.parametrize('method', ['history', 'projections'])
async def test_session_reads_project_models_and_presets_in_one_decoded_response(monkeypatch, method):
    context = dsh_web.DshChatContext('chat', {}, {
        'harness_session_id': 'mine', 'user_id': 'owner',
        'context_state': {'agent_preset': 'standard', 'agent_mode': 'custom-mode'},
    })
    payload = ({'address': {'kind': 'session', 'sessionId': 'mine'}}
        if method == 'history' else {'sessionId': 'mine'})
    incoming = json.dumps({'type': 'client-request', 'rpcId': 'read',
        'method': f'session/{method}', 'payload': {'args': {'request': payload}}}).encode()
    async def receive():
        return {'type': 'http.request', 'body': incoming}
    request = Request({'type': 'http', 'method': 'POST', 'scheme': 'http',
        'path': f'/api/session/{method}', 'query_string': b'',
        'headers': [(b'x-wanglab-dsh-wire', b'rc1')]}, receive)
    native = json.dumps({'rpcId': 'read', 'result': {'ok': True, 'value': {
        'agentPreset': 'standard', 'nested': [{'agent_preset': 'private-native-mode'}],
        'modelSelection': {'next': {'provider': 'wanglab-run-example', 'model': 'native', 'reasoningEffort': 'low'}},
        'events': [{'type': 'assistant/message', 'data': {'text': '中文' * 1000}}],
    }}}).encode()
    source = SimpleNamespace(status=200, headers={'content-type': 'application/json'},
        read=AsyncMock(return_value=native), release=Mock())
    transport = SimpleNamespace(request=AsyncMock(return_value=source))
    target = dsh_web.DshProxyTarget('http://worker/agent', {}, {}, 'shared-dsh', 'default', False)
    monkeypatch.setattr(dsh_web, '_resolve_target', AsyncMock(return_value=target))
    monkeypatch.setattr(dsh_web, '_get_proxy_session', AsyncMock(return_value=transport))
    sync = AsyncMock(side_effect=AssertionError('History reads must not synchronize settings'))
    monkeypatch.setattr(dsh_web, '_ensure_model_catalog', sync)
    request_thread = threading.get_ident()
    lookup_threads = []
    def lookup(*_a, **_kw):
        lookup_threads.append(threading.get_ident())
        return {'public': {'id': 'public'}}
    catalog = Mock(side_effect=lookup)
    monkeypatch.setattr(dsh_web, '_authorized_model_catalog', catalog)
    monkeypatch.setattr(dsh_web, '_find_authorized_dsh_model', lambda *_args: ('public', {'id': 'public'}))
    monkeypatch.setattr(dsh_web, '_public_dsh_group_name', lambda *_args: 'group')
    monkeypatch.setattr(dsh_web, 'is_image_model', lambda _: False)
    original_loads = json.loads
    decoded_bodies = []
    def loads(value, *args, **kwargs):
        decoded_bodies.append(value)
        return original_loads(value, *args, **kwargs)
    monkeypatch.setattr(dsh_web.json, 'loads', loads)
    response = await dsh_web._proxy_http(request, f'api/session/{method}', SimpleNamespace(id='owner'), context=context)
    value = original_loads(response.body)['result']['value']
    assert value['agentPreset'] == 'custom-mode'
    assert value['nested'] == [{}]
    assert value['modelSelection']['next'] == {'provider': 'group', 'model': 'public', 'reasoningEffort': 'low'}
    assert value['events'][0]['data']['text'] == '中文' * 1000
    assert decoded_bodies.count(native) == 1
    # No serialized projected response is decoded a second time for presets.
    assert all(body in (incoming, native) for body in decoded_bodies)
    catalog.assert_called_once()
    assert lookup_threads == [lookup_threads[0]] and lookup_threads[0] != request_thread
    sync.assert_not_awaited()
    source.release.assert_called_once()


def upstream(body=b'', status=200, etag='"source"'):
    return SimpleNamespace(status=status, headers={'content-length': str(len(body)), 'etag': etag},
        content=SimpleNamespace(iter_chunked=lambda _: chunks(body)), release=Mock())


def json_request(path, payload):
    body = json.dumps(payload).encode()

    async def receive():
        return {'type': 'http.request', 'body': body}

    return Request({'type': 'http', 'method': 'POST', 'scheme': 'http', 'path': '/' + path,
        'query_string': b'', 'headers': [(b'content-type', b'application/json')]}, receive)


@pytest.mark.asyncio
@pytest.mark.parametrize(('path', 'payload'), [
    ('api/dsh-context/detail', {'sessionId': 'mine'}),
    ('api/dsh-context/detail', {'sessionId': 'child', 'head': True}),
    ('api/dsh-context/delta', {'sessionId': 'mine', 'seq': None, 'baseSeq': 1}),
    ('api/dsh-context/facts', {'sessionId': 'mine', 'parts': ['head', 'nodes'], 'window': {'nodesTail': 20}}),
    ('api/dsh-context/history', {'sessionId': 'mine', 'part': 'events', 'beforeSeq': 30, 'beforeIndex': 4, 'limit': 10}),
    ('api/dsh-context/commands', {'sessionId': 'mine', 'beforeSeq': 30, 'limit': 10}),
    ('api/dsh-context/attachment', {'sessionId': 'mine', 'attachmentId': 'sha256:' + 'a' * 64}),
    ('api/dsh-context/heads', {'ids': ['mine', 'child']}),
    ('api/dsh-rewind/candidates', {'sessionId': 'mine'}),
    ('api/dsh-rewind/v1/preview', {'sessionId': 'mine', 'seq': 3}),
    ('api/dsh-rewind/v1/preview', {'sessionId': 'mine', 'messageId': 'message-3'}),
    ('api/dsh-rewind/v1/preview', {'sessionId': 'child', 'messageId': 'child-message-3'}),
    ('api/dsh-rewind/v1/commit', {'sessionId': 'mine', 'seq': 3, 'headSeq': 5, 'mode': 'conversation'}),
    ('api/dsh-rewind/v1/commit', {'sessionId': 'mine', 'messageId': 'message-3', 'headSeq': 5, 'mode': 'conversation'}),
    ('api/dsh-rewind/v1/commit', {'sessionId': 'child', 'messageId': 'child-message-3', 'headSeq': 5, 'mode': 'conversation'}),
])
async def test_owned_plugin_routes_proxy_actual_payloads(monkeypatch, path, payload):
    context = dsh_web.DshChatContext('chat', {}, {
        'harness_session_id': 'mine', 'user_id': 'owner', 'chat_id': 'chat',
    })
    monkeypatch.setattr(dsh_web, '_dsh_scope_sessions', {})
    dsh_web._remember_dsh_session(context, 'child')
    source = SimpleNamespace(status=200, headers={'content-type': 'application/json'},
        read=AsyncMock(return_value=b'{"ok":true}'), release=Mock())
    transport = SimpleNamespace(request=AsyncMock(return_value=source))
    target = dsh_web.DshProxyTarget('http://worker/agent', {}, {}, 'shared-dsh', 'default', False)
    monkeypatch.setattr(dsh_web, '_resolve_target', AsyncMock(return_value=target))
    monkeypatch.setattr(dsh_web, '_get_proxy_session', AsyncMock(return_value=transport))

    response = await dsh_web._proxy_http(json_request(path, payload), path,
        SimpleNamespace(id='owner'), context=context)

    assert response.status_code == 200
    assert json.loads(response.body) == {'ok': True}
    call = transport.request.await_args
    assert call.args[:2] == ('POST', 'http://worker/agent/' + path)
    assert json.loads(call.kwargs['data']) == payload
    assert call.kwargs['allow_redirects'] is False
    assert response.headers['cache-control'] == 'private, no-store'
    source.release.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize('path', [
    'api/dsh-context/detail', 'api/dsh-context/delta', 'api/dsh-context/facts',
    'api/dsh-context/history', 'api/dsh-context/commands', 'api/dsh-context/attachment',
    'api/dsh-context/heads',
])
async def test_context_routes_reject_foreign_session_before_upstream(monkeypatch, path):
    context = dsh_web.DshChatContext('chat', {}, {
        'harness_session_id': 'mine', 'user_id': 'owner', 'chat_id': 'chat',
    })
    transport = SimpleNamespace(request=AsyncMock())
    monkeypatch.setattr(dsh_web, '_get_proxy_session', AsyncMock(return_value=transport))
    payload = {'ids': ['other']} if path.endswith('/heads') else {'sessionId': 'other'}
    if path.endswith('/delta'):
        payload.update(seq=1, baseSeq=0)
    elif path.endswith('/history'):
        payload['part'] = 'events'
    elif path.endswith('/attachment'):
        payload['attachmentId'] = 'sha256:' + 'a' * 64

    with pytest.raises(HTTPException) as error:
        await dsh_web._proxy_http(json_request(path, payload), path,
            SimpleNamespace(id='owner'), context=context)
    assert error.value.status_code == 403
    transport.request.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(('path', 'payload', 'expected'), [
    ('api/dsh-context/heads', {'ids': ['mine', 'other']}, 403),
    ('api/dsh-context/heads', {'ids': ['mine', 7]}, 400),
    ('api/dsh-context/heads', {'ids': []}, 400),
    ('api/dsh-context/heads', {'ids': ['mine'], 'sessionId': 'other'}, 400),
    ('api/dsh-context/detail', {'sessionId': 'mine', 'ids': ['other']}, 400),
    ('api/dsh-rewind/candidates', {'sessionId': 'other'}, 403),
    ('api/dsh-rewind/candidates', {'sessionId': 'mine', 'messageId': 'message-3'}, 400),
    ('api/dsh-rewind/v1/preview', {'sessionId': 'other', 'messageId': 'message-3'}, 403),
    ('api/dsh-rewind/v1/preview', {'sessionId': 'mine'}, 400),
    ('api/dsh-rewind/v1/preview', {'sessionId': 'mine', 'seq': 3, 'messageId': 'message-3'}, 400),
    ('api/dsh-rewind/v1/preview', {'sessionId': 'mine', 'messageId': ''}, 400),
    ('api/dsh-rewind/v1/preview', {'sessionId': 'mine', 'messageId': 3}, 400),
    ('api/dsh-rewind/v1/preview', {'sessionId': 'mine', 'seq': -1}, 400),
    ('api/dsh-rewind/v1/preview', {'sessionId': 'mine', 'seq': True}, 400),
    ('api/dsh-rewind/v1/commit', {'sessionId': 'other', 'messageId': 'message-3', 'headSeq': 5, 'mode': 'conversation'}, 403),
    ('api/dsh-rewind/v1/commit', {'sessionId': 'mine', 'messageId': 'message-3', 'mode': 'conversation'}, 400),
    ('api/dsh-rewind/v1/commit', {'sessionId': 'mine', 'messageId': 'message-3', 'headSeq': True, 'mode': 'conversation'}, 400),
    ('api/dsh-rewind/v1/commit', {'sessionId': 'mine', 'messageId': 'message-3', 'headSeq': -1, 'mode': 'conversation'}, 400),
    ('api/dsh-rewind/v1/commit', {'sessionId': 'mine', 'messageId': 'message-3', 'headSeq': 5, 'mode': 'workspace'}, 400),
    ('api/dsh-rewind/v1/commit', {'sessionId': 'mine', 'seq': 3, 'headSeq': 5, 'mode': 'workspace'}, 400),
])
async def test_owned_plugin_routes_reject_mixed_scope_and_invalid_mutations(monkeypatch, path, payload, expected):
    context = dsh_web.DshChatContext('chat', {}, {'harness_session_id': 'mine', 'user_id': 'owner'})
    other = dsh_web.DshChatContext('other-chat', {}, {'harness_session_id': 'other', 'user_id': 'other-owner'})
    monkeypatch.setattr(dsh_web, '_dsh_scope_sessions', {})
    dsh_web._remember_dsh_session(other, 'other')
    resolve = AsyncMock()
    monkeypatch.setattr(dsh_web, '_resolve_target', resolve)
    with pytest.raises(HTTPException) as error:
        await dsh_web._proxy_http(json_request(path, payload), path, SimpleNamespace(id='owner'), context=context)
    assert error.value.status_code == expected
    resolve.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('path', ['api/dsh-context/detail', 'api/dsh-rewind/candidates'])
@pytest.mark.parametrize('access', ['foreign-owner', 'no-context', 'wrong-method'])
async def test_owned_plugin_routes_require_post_and_conversation_owner(monkeypatch, path, access):
    context = dsh_web.DshChatContext('chat', {}, {'harness_session_id': 'mine', 'user_id': 'owner'})
    request = json_request(path, {'sessionId': 'mine'})
    if access == 'wrong-method':
        request.scope['method'] = 'GET'
    resolve = AsyncMock()
    monkeypatch.setattr(dsh_web, '_resolve_target', resolve)
    with pytest.raises(HTTPException) as error:
        await dsh_web._proxy_http(request, path,
            SimpleNamespace(id='other-owner' if access == 'foreign-owner' else 'owner'),
            context=None if access == 'no-context' else context)
    assert error.value.status_code == 403
    resolve.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('method', ['list', 'search'])
@pytest.mark.parametrize('projection_kind', ['sequenced', 'cached'])
async def test_session_directory_projects_owned_model_before_publishing_its_watermark(
    monkeypatch, method, projection_kind,
):
    context = dsh_web.DshChatContext('chat', {}, {
        'harness_session_id': 'mine', 'user_id': 'owner',
        'context_state': {'agent_preset': 'standard', 'agent_mode': 'custom-mode'},
    })
    args = {'query': 'fixture'} if method == 'search' else {}
    incoming = json.dumps({'type': 'client-request', 'rpcId': 'directory',
        'method': f'session/{method}', 'payload': {'args': {'request': args}}}).encode()
    async def receive():
        return {'type': 'http.request', 'body': incoming}
    request = Request({'type': 'http', 'method': 'POST', 'scheme': 'http',
        'path': f'/api/session/{method}', 'query_string': b'', 'headers': []}, receive)
    model = {'id': 'gpt-4o-mini', 'name': 'Acceptance Chat', 'catalogProvider': 'openai',
        'catalogModelId': 'gpt-4o-mini', 'info': {'meta': {'tags': [{'name': 'OpenAI'}]}}}
    selected = {'provider': dsh_web.managed_dsh_provider_name('gpt-4o-mini'),
        'model': 'gpt-4o-mini'}
    projection = {'kind': projection_kind, 'asOfSeq': 3, 'values': {
        'modelSelection': {'next': selected, 'lastUsed': None}, 'agentPreset': 'standard'}}
    native = json.dumps({'rpcId': 'directory', 'result': {'ok': True, 'value': {
        'items': [{'sessionId': 'mine', 'projections': projection},
            {'sessionId': 'unrelated', 'projections': projection}], 'hasMore': False,
    }}}).encode()
    source = SimpleNamespace(status=200, headers={'content-type': 'application/json'},
        read=AsyncMock(return_value=native), release=Mock())
    transport = SimpleNamespace(request=AsyncMock(return_value=source))
    target = dsh_web.DshProxyTarget('http://worker/agent', {}, {}, 'shared-dsh', 'default', False)
    monkeypatch.setattr(dsh_web, '_resolve_target', AsyncMock(return_value=target))
    monkeypatch.setattr(dsh_web, '_get_proxy_session', AsyncMock(return_value=transport))
    sync = AsyncMock(side_effect=AssertionError('Directory reads must not synchronize models'))
    monkeypatch.setattr(dsh_web, '_ensure_model_catalog', sync)
    request_thread = threading.get_ident()
    lookup_threads = []
    def catalog(*_args, **_kwargs):
        lookup_threads.append(threading.get_ident())
        return {'gpt-4o-mini': model}
    lookup = Mock(side_effect=catalog)
    monkeypatch.setattr(dsh_web, '_authorized_model_catalog', lookup)
    original_loads = json.loads
    decoded_bodies = []
    def loads(value, *args, **kwargs):
        decoded_bodies.append(value)
        return original_loads(value, *args, **kwargs)
    monkeypatch.setattr(dsh_web.json, 'loads', loads)

    response = await dsh_web._proxy_http(request, f'api/session/{method}',
        SimpleNamespace(id='owner'), context=context)
    result = original_loads(response.body)['result']['value']
    assert [item['sessionId'] for item in result['items']] == ['mine']
    assert result['hasMore'] is False
    carried = result['items'][0]['projections']
    assert carried['kind'] == projection_kind and carried['asOfSeq'] == 3
    assert carried['values']['modelSelection'] == {
        'next': {'provider': 'wanglab-group-openai', 'model': 'gpt-4o-mini'}, 'lastUsed': None}
    assert carried['values']['agentPreset'] == 'custom-mode'
    assert selected['provider'] == dsh_web.managed_dsh_provider_name('gpt-4o-mini')
    lookup.assert_called_once()
    assert lookup_threads[0] != request_thread
    assert decoded_bodies.count(native.decode('utf-8')) == 1
    sync.assert_not_awaited()
    source.release.assert_called_once()


def test_native_model_incremental_projection_matches_the_catalog(monkeypatch):
    catalog = {'public': {'id': 'public'}}
    lookup = Mock(return_value=catalog)
    monkeypatch.setattr(dsh_web, '_authorized_model_catalog', lookup)
    monkeypatch.setattr(dsh_web, '_find_authorized_dsh_model', lambda provider, model, authorized: ('public', catalog['public']) if model == 'internal' else None)
    monkeypatch.setattr(dsh_web, '_public_dsh_group_name', lambda *args: 'group')
    monkeypatch.setattr(dsh_web, 'is_image_model', lambda _: False)
    value = {'type': 'item', 'value': {'type': 'projection', 'key': 'modelSelection', 'value': {
        'lastUsed': {'provider': 'managed', 'model': 'internal'},
        'next': {'provider': 'managed', 'model': 'internal', 'reasoningEffort': 'high'}}}}
    dsh_web._project_native_model_wire(value, None, None, None)
    assert value['value']['value']['next'] == {'provider': 'group', 'model': 'public', 'reasoningEffort': 'high'}
    assert value['value']['value']['lastUsed']['model'] == 'public'
    lookup.assert_called_once()
    missing = {'type': 'model/selection', 'data': {'provider': 'missing', 'model': 'removed'}}
    dsh_web._project_native_model_wire(missing, None, None, None)
    assert missing['data'] == {'provider': 'missing', 'model': 'removed'}


@pytest.mark.asyncio
@pytest.mark.parametrize('wire_provider', ['wanglab-run-restored', dsh_web.managed_dsh_provider_name('deepseek-flash')])
async def test_resumed_session_announcement_projects_its_durable_model_before_delivery(monkeypatch, wire_provider):
    model = {'id': 'deepseek-flash', 'name': 'DeepSeek Flash', 'catalogProvider': 'deepseek',
        'catalogModelId': 'deepseek-flash', 'info': {'meta': {'tags': [{'name': 'DeepSeek'}]}}}
    request_thread = threading.get_ident()
    lookup_threads = []
    def catalog(*_a, **_kw):
        lookup_threads.append(threading.get_ident())
        return {'deepseek-flash': model}
    lookup = Mock(side_effect=catalog)
    monkeypatch.setattr(dsh_web, '_authorized_model_catalog', lookup)
    selected = {'provider': wire_provider, 'model': 'deepseek-flash', 'reasoningEffort': 'low'}
    summary = {'sessionId': 'mine', 'updatedAt': 1, 'agentAvailable': True, 'running': False, 'blank': False,
        'projections': {'kind': 'sequenced', 'asOfSeq': 23,
            'values': {'modelSelection': {'next': selected, 'lastUsed': selected}}}}
    frame = {'type': 'item', 'streamId': 'events', 'value': {
        'type': 'emit', 'event': 'api-session/added', 'args': [summary]}}
    streams = ScopedStreams(lambda identity: identity == 'mine', '/workspace')
    streams.streams['events'] = '$events'
    socket = SimpleNamespace(send_text=AsyncMock(), close=AsyncMock())
    await dsh_web._upstream_to_client(socket,
        chunks(SimpleNamespace(type=aiohttp.WSMsgType.TEXT, data=json.dumps(frame))),
        streams=streams, context=SimpleNamespace(chat_id='chat'), user=SimpleNamespace(id='owner'))
    delivered = json.loads(socket.send_text.call_args.args[0])['value']['args'][0]
    expected = {'provider': 'wanglab-group-deepseek', 'model': 'deepseek-flash', 'reasoningEffort': 'low'}
    assert delivered['projections']['values']['modelSelection'] == {'next': expected, 'lastUsed': expected}
    assert delivered['projections']['asOfSeq'] == 23
    assert delivered['sessionId'] == 'mine'
    assert summary['projections']['values']['modelSelection']['next'] == selected
    lookup.assert_called_once()
    assert lookup_threads == [lookup_threads[0]] and lookup_threads[0] != request_thread
    socket.close.assert_not_awaited()


@pytest.mark.asyncio
async def test_rc1_projection_batch_downlink_keeps_batch_order_and_public_model(monkeypatch):
    model = {'id': 'public-flash', 'catalogProvider': 'deepseek', 'catalogModelId': 'deepseek-flash'}
    lookup = Mock(return_value={'public-flash': model})
    monkeypatch.setattr(dsh_web, '_authorized_model_catalog', lookup)
    monkeypatch.setattr(dsh_web, 'is_image_model', lambda _: False)
    selection = {'provider': 'wanglab-run-smoke', 'model': 'deepseek-flash', 'reasoningEffort': 'low'}
    frame = {'type': 'item', 'streamId': 'control', 'value': {
        'type': 'projection', 'sessionId': 'mine', 'seq': 42, 'changes': [
            {'key': 'title', 'val': 'Current title'},
            {'key': 'modelSelection', 'val': {'next': selection, 'lastUsed': None}},
        ]}}
    streams = ScopedStreams(lambda identity: identity == 'mine', '/workspace')
    streams.streams['control'] = 'session/control'
    socket = SimpleNamespace(send_text=AsyncMock(), close=AsyncMock())
    await dsh_web._upstream_to_client(socket,
        chunks(SimpleNamespace(type=aiohttp.WSMsgType.TEXT, data=json.dumps(frame))),
        streams=streams, context=SimpleNamespace(chat_id='chat'), user=SimpleNamespace(id='owner'))
    delivered = json.loads(socket.send_text.call_args.args[0])
    assert delivered == {**frame, 'value': {**frame['value'], 'changes': [
        {'key': 'title', 'val': 'Current title'},
        {'key': 'modelSelection', 'val': {'next': {
            'provider': 'wanglab-group-default', 'model': 'public-flash', 'reasoningEffort': 'low'},
            'lastUsed': None}},
    ]}}
    lookup.assert_called_once()
    socket.close.assert_not_awaited()


@pytest.mark.parametrize('carrier', ['baseline', 'projection', 'projection-batch', 'http'])
@pytest.mark.parametrize('wire_model', ['public-flash', 'deepseek-v4-flash'])
def test_native_run_model_projects_to_the_authorized_public_catalog(monkeypatch, carrier, wire_model):
    model = {'id': 'public-flash', 'name': 'DeepSeek Flash',
        'catalogProvider': 'deepseek', 'catalogModelId': 'deepseek-v4-flash',
        'info': {'meta': {'tags': [{'name': 'DeepSeek'}]}}}
    monkeypatch.setattr(dsh_web, '_authorized_model_catalog', lambda *_a, **_kw: {'public-flash': model})
    selected = {'provider': 'wanglab-run-4fc28cf-test', 'model': wire_model, 'reasoningEffort': 'high'}
    projection = {'next': dict(selected), 'lastUsed': dict(selected)}
    if carrier == 'baseline':
        frame = {'type': 'item', 'value': {'type': 'baseline', 'value': {'projections': {
            'session': {'asOfSeq': 1, 'values': {'modelSelection': projection}},
        }}}}
    elif carrier == 'projection':
        frame = {'type': 'item', 'value': {'type': 'projection', 'sessionId': 'session',
            'key': 'modelSelection', 'value': projection, 'seq': 2}}
    elif carrier == 'projection-batch':
        frame = {'type': 'item', 'value': {'type': 'projection', 'sessionId': 'session', 'seq': 2,
            'changes': [{'key': 'title', 'val': 'Current conversation'},
                        {'key': 'modelSelection', 'val': projection}]}}
    else:
        frame = {'rpcId': 'projection', 'result': {'ok': True, 'value': {
            'asOfSeq': 1, 'values': {'modelSelection': projection}}}}
    dsh_web._project_native_model_wire(frame, None, None, None)
    expected = {'provider': 'wanglab-group-deepseek', 'model': 'public-flash', 'reasoningEffort': 'high'}
    assert projection == {'next': expected, 'lastUsed': expected}
    if carrier == 'projection-batch':
        assert frame['value']['seq'] == 2
        assert frame['value']['changes'][0] == {'key': 'title', 'val': 'Current conversation'}


@pytest.mark.parametrize('provider', ['wanglab-run-test', dsh_web.managed_dsh_provider_name('Deepseek v4 flash')])
def test_restored_model_alias_projects_to_its_authorized_canonical_row(monkeypatch, provider):
    model = {'id': 'deepseek-flash', 'name': 'DeepSeek Flash', 'catalogProvider': 'deepseek',
        'catalogModelId': 'deepseek-flash', '_wangh_alias_ids': ('Deepseek v4 flash', 'deepseek-flash')}
    monkeypatch.setattr(dsh_web, '_authorized_model_catalog', lambda *_a, **_kw: {'deepseek-flash': model})
    selection = {'provider': provider, 'model': 'Deepseek v4 flash', 'reasoningEffort': 'low'}
    dsh_web._project_native_model_selection(selection, None, None)
    assert selection == {'provider': 'wanglab-group-default', 'model': 'deepseek-flash', 'reasoningEffort': 'low'}
    assert not dsh_web._dsh_model_matches(provider, 'different-model', 'deepseek-flash', model)
    assert not dsh_web._dsh_model_matches('unrelated-provider', 'Deepseek v4 flash', 'deepseek-flash', model)


def test_live_model_projection_uses_the_current_catalog_on_one_websocket(monkeypatch):
    model = {'id': 'deepseek-flash', 'catalogProvider': 'deepseek', 'catalogModelId': 'deepseek-flash',
        'info': {'meta': {'tags': [{'name': 'Old group'}]}}}
    monkeypatch.setattr(dsh_web, '_managed_model_catalog', lambda *_a: {'deepseek-flash': model})
    monkeypatch.setattr(dsh_web, 'get_filtered_models', lambda models, user: models)
    monkeypatch.setattr(dsh_web, 'is_image_model', lambda model: False)
    socket = WebSocket({'type': 'websocket', 'app': SimpleNamespace(state=SimpleNamespace())}, AsyncMock(), AsyncMock())
    user = SimpleNamespace(id='owner')
    def projected_frame():
        selection = {'provider': dsh_web.managed_dsh_provider_name('deepseek-flash'),
            'model': 'deepseek-flash', 'reasoningEffort': 'low'}
        frame = {'type': 'item', 'value': {'type': 'projection', 'key': 'modelSelection',
            'value': {'next': selection, 'lastUsed': None}}}
        dsh_web._project_native_model_wire(frame, socket, user, None)
        return selection
    assert projected_frame()['provider'] == 'wanglab-group-old%20group'
    model = {**model, 'info': {'meta': {'tags': [{'name': 'DeepSeek'}]}}}
    assert projected_frame() == {'provider': 'wanglab-group-deepseek',
        'model': 'deepseek-flash', 'reasoningEffort': 'low'}


def test_websocket_managed_catalog_observes_shared_cache_expiry(monkeypatch):
    model = {'id': 'deepseek-flash', 'info': {'id': 'deepseek-flash'},
        'catalogProvider': 'deepseek', 'catalogModelId': 'deepseek-flash'}
    socket = WebSocket({'type': 'websocket', 'app': SimpleNamespace(state=SimpleNamespace(config=SimpleNamespace()))}, AsyncMock(), AsyncMock())
    monkeypatch.setattr(dsh_web, '_managed_model_catalog_cache', None)
    monkeypatch.setattr(dsh_web, 'time', SimpleNamespace(monotonic=Mock(side_effect=[0, dsh_web._MANAGED_MODEL_CATALOG_CACHE_SECONDS + 1])))
    monkeypatch.setattr(dsh_web, '_model_connection_directory', lambda request: None)
    monkeypatch.setattr(dsh_web, '_managed_model_state_candidates', lambda *_a: [('deepseek-flash', model)])
    monkeypatch.setattr(dsh_web, '_enabled_model_connection', lambda *_a, **_kw: {'urlIdx': 0, 'api_type': 'responses'})
    monkeypatch.setattr(dsh_web, 'protocol_for_model', lambda model: 'responses')
    from open_webui.utils import model_cache
    monkeypatch.setattr(model_cache, 'model_connection_cache_key', lambda request: 'connection')
    assert dsh_web._managed_model_catalog(socket)['deepseek-flash'].get('name') is None
    model = {**model, 'name': 'DeepSeek Flash'}
    assert dsh_web._managed_model_catalog(socket)['deepseek-flash']['name'] == 'DeepSeek Flash'


def test_model_wire_looks_up_authorization_once_and_skips_text_streams(monkeypatch):
    model = {'id': 'deepseek-flash', 'catalogProvider': 'deepseek', 'catalogModelId': 'deepseek-flash'}
    lookup = Mock(return_value={'deepseek-flash': model})
    monkeypatch.setattr(dsh_web, '_authorized_model_catalog', lookup)
    monkeypatch.setattr(dsh_web, 'is_image_model', lambda model: False)
    selection = {'provider': dsh_web.managed_dsh_provider_name('deepseek-flash'), 'model': 'deepseek-flash'}
    projection = {key: dict(selection) for key in ['next', 'lastUsed', 'pending']}
    frame = {'type': 'item', 'value': {'type': 'projection', 'key': 'modelSelection', 'value': projection}}
    dsh_web._project_native_model_wire(frame, None, None, None)
    lookup.assert_called_once()
    for value in projection.values():
        assert value == {'provider': 'wanglab-group-default', 'model': 'deepseek-flash'}
    lookup.reset_mock()
    for value in [{'type': 'assistant-stream', 'frame': {'type': 'text', 'text': 'fixture'}},
                  {'type': 'projection', 'key': 'title', 'value': 'Fixture title'}]:
        dsh_web._project_native_model_wire({'type': 'item', 'value': value}, None, None, None)
    lookup.assert_not_called()


def test_live_model_projection_keeps_user_permissions_and_public_route_roundtrips(monkeypatch):
    model = {'id': 'deepseek-flash', 'catalogProvider': 'deepseek', 'catalogModelId': 'deepseek-flash'}
    permission = {'allowed': True}
    monkeypatch.setattr(dsh_web, '_managed_model_catalog', lambda *_a: {'deepseek-flash': model})
    monkeypatch.setattr(dsh_web, 'get_filtered_models', lambda models, user: models if user.id == 'allowed' and permission['allowed'] else [])
    monkeypatch.setattr(dsh_web, 'is_image_model', lambda model: False)
    socket = WebSocket({'type': 'websocket', 'app': SimpleNamespace(state=SimpleNamespace())}, AsyncMock(), AsyncMock())
    selected = {'provider': dsh_web.managed_dsh_provider_name('deepseek-flash'),
        'model': 'deepseek-flash', 'reasoningEffort': 'low'}
    allowed = dict(selected)
    dsh_web._project_native_model_selection(allowed, socket, SimpleNamespace(id='allowed'))
    assert allowed == {'provider': 'wanglab-group-default', 'model': 'deepseek-flash', 'reasoningEffort': 'low'}
    authorized = dsh_web._authorized_model_catalog(socket, SimpleNamespace(id='allowed'))
    assert dsh_web._find_authorized_dsh_model(allowed['provider'], allowed['model'], authorized) == ('deepseek-flash', model)
    denied = dict(selected)
    dsh_web._project_native_model_selection(denied, socket, SimpleNamespace(id='denied'))
    assert denied == selected
    permission['allowed'] = False
    revoked = dict(selected)
    dsh_web._project_native_model_selection(revoked, socket, SimpleNamespace(id='allowed'))
    assert revoked == selected


def test_office_uses_scoped_named_arguments():
    assert internal_request({'method': 'officeToPdf/render', 'payload': {'args': {
        'workspaceFileScopeId': 'mine', 'path': '/workspace/mine/test.docx', 'priority': 'foreground'}}})['payload']['sessionId'] == 'mine'
    with pytest.raises(ValueError):
        internal_request({'method': 'officeToPdf/render', 'payload': {'args': {
            'workspaceFileScopeId': 'mine', 'path': 'file.docx', 'priority': 'foreground', 'root': '/'}}})


@pytest.mark.asyncio
async def test_byte_ranges_and_line_windows_preserve_utf8_and_final_newlines():
    assert file_metadata('/a', {'content-range': 'bytes 2-3/20', 'content-length': '2', 'etag': '"v"'})['bytes'] == 20
    data = 'discard\n中文\nlast\n'.encode()
    assert await text_page(chunks(*[data[i:i + 1] for i in range(len(data))]), 2, 2) == {
        'offset': 2, 'text': '中文\nlast', 'lines': 2, 'eof': False}
    assert await text_page(chunks(data), 4, 2) == {
        'offset': 4, 'text': '', 'lines': 1, 'eof': True}
    assert await text_page(chunks(b'a\nb\nc'), 1, 1) == {'offset': 1, 'text': 'a', 'lines': 1, 'eof': False}
    with pytest.raises(ValueError, match='binary'):
        await text_page(chunks(b'abc\x00def'), 1, 1)
    with pytest.raises(HTTPException) as error:
        await text_page(chunks(b'x' * (2 * 1024 * 1024 + 1)), 1, 1)
    assert error.value.status_code == 413


@pytest.mark.asyncio
@pytest.mark.parametrize('text', ['', 'a', 'a\n', 'a\n\n', '\n', '\ufeff---\r\nx: y\r\n---\r\n\r\n'])
@pytest.mark.parametrize('limit', [1, 2, 5000])
async def test_native_source_pages_round_trip_exact_text(text, limit):
    data = text.encode()
    pages = []
    offset = 1
    for _ in range(20):
        page = await text_page(chunks(*[data[i:i + 1] for i in range(len(data))]), offset, limit)
        if page['lines'] > 0:
            pages.append(page['text'])
        if page['eof']:
            break
        offset += page['lines']
    else:
        pytest.fail('Page reader did not reach EOF')
    assert '\n'.join(pages) == text


@pytest.mark.asyncio
async def test_native_multipart_keeps_binary_bytes_and_releases_the_stream():
    source = upstream(b'\x00\xffbinary\r\n')
    response = binary_response('rpc', {'absolutePath': '/a', 'version': '"v"', 'bytes': 10, 'offset': 0, 'eof': True}, source)
    encoded = b''.join([part async for part in response.body_iterator])
    message = BytesParser().parsebytes(('Content-Type: ' + response.headers['content-type'] + '\r\nMIME-Version: 1.0\r\n\r\n').encode() + encoded)
    metadata, byte_part = message.get_payload()
    value = json.loads(metadata.get_payload(decode=True))
    assert value['attachments'] == [{'codec': 'bytes', 'part': 'bytes0', 'path': ['data']}]
    assert value['result']['value']['data'] is None
    assert byte_part.get_payload(decode=True) == b'\x00\xffbinary\r\n'
    source.release.assert_called_once()


@pytest.mark.asyncio
async def test_conversion_preserves_original_source_identity_and_rechecks_changes(monkeypatch):
    context = SimpleNamespace(terminal_context_id='executor', workspace_root='/workspace')
    monkeypatch.setattr(dsh_web, '_resolve_terminal_target', AsyncMock(return_value=SimpleNamespace(base_url='http://executor', context_id='executor')))
    monkeypatch.setattr(dsh_web, '_workspace_rpc_path', lambda context, path: path)
    original, pdf, check = upstream(b'document'), upstream(b'%PDF-converted', etag='"pdf"'), upstream(b'document')
    opening = AsyncMock(side_effect=[original, pdf, check])
    monkeypatch.setattr(dsh_web, '_open_scoped_workspace_download', opening)
    envelope = {'rpcId': 'rpc', 'method': 'officeToPdf.render', 'payload': {'path': '/workspace/doc.docx', 'priority': 'foreground'}}
    response = await dsh_web._proxy_office_resource(None, None, context, envelope)
    body = b''.join([part async for part in response.body_iterator])
    assert b'"version":"\\"source\\""' in body
    assert b'"bytes":8' in body
    assert b'%PDF-converted' in body
    assert opening.await_args_list[1].kwargs['preview'] is True
    for source in [original, pdf, check]:
        source.release.assert_called_once()

    changed = upstream(b'changed', etag='"changed"')
    pdf = upstream(b'%PDF', etag='"pdf"')
    opening.side_effect = [upstream(b'document'), pdf, changed]
    response = await dsh_web._proxy_office_resource(None, None, context, envelope)
    assert json.loads(response.body)['result']['error']['details']['reason'] == 'source-changed'
    pdf.release.assert_called_once()
    changed.release.assert_called_once()
