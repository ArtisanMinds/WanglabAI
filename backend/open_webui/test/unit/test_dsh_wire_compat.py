"""Resident released browser pages use one explicit BFF compatibility boundary."""
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import aiohttp
import pytest
from starlette.requests import Request

from open_webui.routers import dsh_web
from open_webui.utils.dsh_scope_wire import ScopedStreams
from open_webui.utils.dsh_wire_compat import (
    adapt_browser_stream_item, browser_wire_version, legacy_projection_baseline,
)


def test_explicit_wire_negotiation():
    assert browser_wire_version() == 'legacy'
    assert browser_wire_version('rc1') == 'rc1'
    with pytest.raises(ValueError):
        browser_wire_version('unknown')


@pytest.mark.asyncio
@pytest.mark.parametrize('wire,activate,expected', [
    ('legacy', None, True), ('rc1', None, None),
    ('legacy', False, False), ('rc1', True, True),
])
async def test_real_browser_carrier_only_restores_original_follow_activation(wire, activate, expected):
    follow = {'address': {'kind': 'session', 'sessionId': 'mine'}, 'assistantStream': True}
    if activate is not None:
        follow['activate'] = activate
    frame = {'type': 'open', 'streamId': 'history', 'endpoint': 'session/follow',
             'payload': {'args': {'request': follow}}}
    websocket = SimpleNamespace(receive=AsyncMock(side_effect=[
        {'type': 'websocket.receive', 'text': json.dumps(frame)}, {'type': 'websocket.disconnect'},
    ]), close=AsyncMock())
    upstream = SimpleNamespace(send_str=AsyncMock())
    streams = ScopedStreams(lambda value: value == 'mine', '/workspace')
    await dsh_web._client_to_upstream(websocket, upstream, streams=streams, wire_version=wire)
    sent = json.loads(upstream.send_str.await_args.args[0])
    assert sent['payload']['args']['request'].get('activate') is expected
    assert streams.streams == {'history': 'session/follow'}
    websocket.close.assert_not_awaited()


@pytest.mark.asyncio
async def test_real_downlink_splits_legacy_projection_at_original_host_sequence():
    changes = [{'key': 'title', 'val': 'Updated'}, {'key': 'enabledTools', 'val': {'tools': []}}]
    frame = {'type': 'item', 'streamId': 'control', 'value': {
        'type': 'projection', 'sessionId': 'mine', 'seq': 25, 'changes': changes,
    }}
    async def messages():
        yield SimpleNamespace(type=aiohttp.WSMsgType.TEXT, data=json.dumps(frame))
    websocket = SimpleNamespace(send_text=AsyncMock(), close=AsyncMock())
    streams = ScopedStreams(lambda value: value == 'mine', '/workspace')
    assert streams.admit({'type': 'open', 'streamId': 'control', 'endpoint': 'session/control', 'payload': {'args': {}}})
    await dsh_web._upstream_to_client(websocket, messages(), streams=streams, wire_version='legacy')
    sent = [json.loads(call.args[0])['value'] for call in websocket.send_text.await_args_list]
    assert sent == [{'type': 'projection', 'sessionId': 'mine', 'seq': 25,
                     'key': change['key'], 'value': change['val']} for change in changes]
    assert adapt_browser_stream_item(frame, 'rc1') == [frame]


def test_legacy_external_catalog_entries_never_become_local_child_addresses():
    catalog = [{'id': 'child', 'mode': 'continuable', 'label': 'Local'},
               {'id': 'job', 'mode': 'external'}]
    frame = {'type': 'item', 'streamId': 'control', 'value': {
        'type': 'projection', 'sessionId': 'mine', 'seq': 25,
        'changes': [{'key': 'subagentCatalog', 'val': catalog}],
    }}
    assert adapt_browser_stream_item(frame, 'legacy')[0]['value']['value'] == catalog[:1]
    assert frame['value']['changes'][0]['val'] == catalog
    assert legacy_projection_baseline({'kind': 'sequenced', 'asOfSeq': 25,
        'values': {'subagentCatalog': catalog}}) == {
            'asOfSeq': 25, 'values': {'subagentCatalog': catalog[:1]},
        }
    with pytest.raises(ValueError):
        legacy_projection_baseline({'kind': 'migration-required', 'values': {}})


def request_for(endpoint, payload, wire='legacy'):
    incoming = json.dumps({'type': 'client-request', 'rpcId': 'browser-read',
        'method': endpoint, 'payload': {'args': {'request': payload}}}).encode()
    async def receive():
        return {'type': 'http.request', 'body': incoming}
    return Request({'type': 'http', 'method': 'POST', 'scheme': 'http',
        'path': f'/api/{endpoint}', 'query_string': b'',
        'headers': [] if wire == 'legacy' else [(b'x-wanglab-dsh-wire', wire.encode())]}, receive)


@pytest.mark.asyncio
@pytest.mark.parametrize('wire', ['legacy', 'rc1'])
async def test_browser_attachment_reads_authorized_history_reference_across_pages(monkeypatch, wire):
    context = dsh_web.DshChatContext('chat', {}, {'harness_session_id': 'mine', 'user_id': 'owner'})
    ref = {'attachmentId': 'sha256:' + 'a' * 64, 'mediaType': 'image/png',
           'bytes': 18, 'width': 1, 'height': 1, 'name': 'fixture.png'}
    payload = {'sessionId': 'mine', **({'attachmentId': ref['attachmentId']}
        if wire == 'legacy' else {'attachment': ref})}
    rpc = AsyncMock(side_effect=[
        {'events': [{'event': {'seq': 20, 'type': 'assistant/message', 'data': {'content': []}}}], 'hasMore': True},
        {'events': [{'event': {'seq': 10, 'type': 'user/message', 'data': {'content': [
            {'type': 'image', 'attachment': ref}]}}}], 'hasMore': False},
        {'attachment': ref, 'data': 'fixture'},
    ])
    target = object()
    monkeypatch.setattr(dsh_web, '_resolve_target', AsyncMock(return_value=target))
    monkeypatch.setattr(dsh_web, '_target_rpc', rpc)
    monkeypatch.setattr(dsh_web, '_current_folder_file_scope', AsyncMock(return_value=None))
    response = await dsh_web._proxy_http(request_for('session/attachment', payload, wire),
        'api/session/attachment', SimpleNamespace(id='owner'), context=context)
    assert json.loads(response.body)['result']['value']['attachment'] == ref
    assert rpc.await_args_list[1].args[2]['beforeSeq'] == 20
    assert rpc.await_args_list[2].args[2] == {'sessionId': 'mine', 'attachment': ref}


@pytest.mark.asyncio
@pytest.mark.parametrize('event_type', ['tool/result', 'system/message'])
async def test_browser_attachment_checks_the_visible_subagent_history(monkeypatch, event_type):
    monkeypatch.setattr(dsh_web, '_dsh_scope_subagents', {})
    context = dsh_web.DshChatContext('chat-image', {}, {'harness_session_id': 'mine', 'user_id': 'owner'})
    dsh_web._remember_dsh_subagent_catalog(context, 'mine', [{'id': 'child', 'mode': 'one-shot'}])
    ref = {'attachmentId': 'sha256:' + 'a' * 64, 'mediaType': 'image/png',
           'bytes': 18, 'width': 1, 'height': 1, 'name': 'fixture.png'}
    payload = {'sessionId': 'child', 'attachment': ref}
    rpc = AsyncMock(side_effect=[
        {'events': [{'event': {'seq': 0, 'time': 1, 'type': event_type, 'data': {
            'content': [{'type': 'image', 'attachment': ref}],
        }}}], 'hasMore': False},
        {'attachment': ref, 'data': 'fixture'},
    ])
    monkeypatch.setattr(dsh_web, '_resolve_target', AsyncMock(return_value=object()))
    monkeypatch.setattr(dsh_web, '_target_rpc', rpc)
    response = await dsh_web._proxy_http(request_for('session/attachment', payload, 'rc1'),
        'api/session/attachment', SimpleNamespace(id='owner'), context=context)
    history = rpc.await_args_list[0].args[2]
    assert history['address'] == {'kind': 'subagent', 'parentSessionId': 'mine', 'childSessionId': 'child', 'mode': 'one-shot'}
    result = json.loads(response.body)['result']
    if event_type == 'tool/result':
        assert result['value']['attachment'] == ref
        assert rpc.await_args_list[1].args[2] == payload
    else:
        assert result['error']['code'] == 'session/attachment-invalid'
        rpc.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['sequenced', 'migration-required'])
async def test_legacy_projection_read_never_fabricates_a_migration_cut(monkeypatch, kind):
    context = dsh_web.DshChatContext('chat', {}, {'harness_session_id': 'mine', 'user_id': 'owner'})
    value = {'kind': kind, 'values': {}}
    if kind == 'sequenced':
        value['asOfSeq'] = 25
    source = SimpleNamespace(status=200, headers={'content-type': 'application/json'}, release=Mock(),
        read=AsyncMock(return_value=json.dumps({'rpcId': 'browser-read', 'result': {'ok': True, 'value': value}}).encode()))
    target = dsh_web.DshProxyTarget('http://worker', {}, {}, 'shared-dsh', 'default', False)
    monkeypatch.setattr(dsh_web, '_resolve_target', AsyncMock(return_value=target))
    monkeypatch.setattr(dsh_web, '_get_proxy_session', AsyncMock(return_value=SimpleNamespace(request=AsyncMock(return_value=source))))
    monkeypatch.setattr(dsh_web, '_current_folder_file_scope', AsyncMock(return_value=None))
    response = await dsh_web._proxy_http(request_for('session/projections', {'sessionId': 'mine'}),
        'api/session/projections', SimpleNamespace(id='owner'), context=context)
    result = json.loads(response.body)['result']
    if kind == 'sequenced':
        assert result['value'] == {'asOfSeq': 25, 'values': {}}
    else:
        assert result['ok'] is False and result['error']['code'] == 'session/migration-required'
