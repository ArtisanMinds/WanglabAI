import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from open_webui.utils.dsh_wire import GatewayMux, remote_request
from open_webui.utils.dsh_scope_wire import ScopedStreams, internal_request, scoped_access_baseline
from open_webui.utils import harness_runtime
from open_webui.routers import dsh_web


def test_named_rpc_arguments_and_original_import_generation():
    assert remote_request('commands/execute', {'args': {'agentId': 'mine', 'line': '/compact', 'images': []}}, 'id')['payload'] == {
        'args': {'agentId': 'mine', 'line': '/compact', 'submittedAttachments': []}}
    assert remote_request('session.list', {}, 'id')['payload'] == {'args': {'request': {}}}
    assert remote_request('agentPreset.list', {}, 'id')['payload'] == {'args': {}}
    assert remote_request('session.history', {'sessionId': 'mine', 'maxMessages': 50}, 'id')['payload'] == {
        'args': {'request': {'address': {'kind': 'session', 'sessionId': 'mine'}, 'maxMessages': 50}}}
    assert remote_request('subagent.history', {'parentSessionId': 'mine', 'childSessionId': 'child', 'mode': 'continuable'}, 'id')['payload'] == {
        'args': {'request': {'address': {'kind': 'subagent', 'parentSessionId': 'mine', 'childSessionId': 'child', 'mode': 'continuable'}}}}


@pytest.mark.parametrize('method', ['session/bindModel', 'session/setTools', 'session/importHistory', 'credentials/set', 'settings/update'])
def test_browser_cannot_mutate_shared_runtime(method):
    with pytest.raises(ValueError, match='restricted'):
        internal_request({'method': method, 'payload': {'args': {'request': {'sessionId': 'mine'}}}})


def test_session_list_preserves_requested_scope_through_both_adapters():
    payload = {'sessionIds': ['mine']}
    envelope = remote_request('session.list', payload, 'list-id')
    assert internal_request(envelope) == {
        'type': 'client-request', 'rpcId': 'list-id', 'method': 'session.list', 'payload': payload,
    }
    with pytest.raises(ValueError, match='arguments do not match'):
        internal_request({'method': 'session/list', 'payload': {'args': {'_request': {}}}})


@pytest.mark.parametrize('method', ['session.history', 'session.page'])
@pytest.mark.parametrize('kind', ['session', 'subagent'])
def test_history_reads_validate_native_addresses_without_a_second_session_id(method, kind):
    context = dsh_web.DshChatContext(
        chat_id='chat', chat={}, session={'harness_session_id': 'mine', 'user_id': 'owner'},
    )
    address = ({'kind': 'session', 'sessionId': 'mine'} if kind == 'session' else {
        'kind': 'subagent', 'parentSessionId': 'mine', 'childSessionId': 'child', 'mode': 'continuable',
    })
    request = remote_request(method, {'address': address}, 'read-id')
    assert dsh_web._validate_scoped_rpc_envelope(context, internal_request(request), SimpleNamespace(id='owner')) is None
    owner_key = 'sessionId' if kind == 'session' else 'parentSessionId'
    request['payload']['args']['request']['address'] = {**address, owner_key: 'other'}
    response = dsh_web._validate_scoped_rpc_envelope(context, internal_request(request), SimpleNamespace(id='owner'))
    assert json.loads(response.body)['result']['error']['code'] == 'session-not-found'


@pytest.mark.parametrize('identity,allowed', [('mine', True), ('other', False), (None, False)])
def test_projection_reads_use_the_native_session_identity(identity, allowed):
    context = dsh_web.DshChatContext(
        chat_id='chat', chat={}, session={'harness_session_id': 'mine', 'user_id': 'owner'},
    )
    request = remote_request('session.projections', {'sessionId': identity}, 'projections-id')
    response = dsh_web._validate_scoped_rpc_envelope(context, internal_request(request), SimpleNamespace(id='owner'))
    assert (response is None) is allowed
    if not allowed:
        assert json.loads(response.body)['result']['ok'] is False


def open_frame(stream, endpoint, args):
    return {'type': 'open', 'streamId': stream, 'endpoint': endpoint, 'payload': {'args': args}}


def test_chat_access_snapshot_drives_existing_session_controls():
    baseline = scoped_access_baseline(['mine'])
    assert baseline['type'] == 'baseline' and baseline['owner'] is False
    grants = {grant['resource']['kind']: grant for grant in baseline['grants']}
    assert grants['session']['resource'] == {'kind': 'session', 'id': 'mine'}
    assert {
        'session/prompt', 'session/cancel', 'session/fork', 'fileUploads/upload',
        'session/selectModel', 'agentPresets/select', 'skills/list',
        'session/toolCatalog', 'session/selectTools', 'session/selectSkills',
        'workspaceFiles/list', 'workspaceFiles/changes', 'workspaceFiles/read',
        'workspaceFiles/readBytes', 'workspaceFiles/stat',
    } <= set(grants['session']['actions'])
    assert {'session/create', 'session/modelCatalog', 'agentPresets/list', 'agentPresets/read'} <= set(grants['global']['actions'])
    assert 'session/prompt' not in grants['global']['actions']
    assert 'workspace/create' not in grants['global']['actions']
    assert 'settings/mutate' not in grants['global']['actions']


def test_embedded_html_and_live_access_share_the_chat_snapshot():
    source = '<html><head><script>globalThis["__DSH_REMOTE_ACCESS__"] = {"type":"baseline","owner":true}</script><script>window.boot = true</script></head></html>'
    rendered = dsh_web.rewrite_dsh_html(source, '/chat/mine', session_id='mine', embedded=True)
    assignment = rendered.split('window.__DSH_REMOTE_ACCESS__ = ', 1)[1]
    initial, _ = json.JSONDecoder().raw_decode(assignment)
    guard = ScopedStreams(lambda value: value == 'mine', '/workspace/mine',
        access_snapshot=lambda: scoped_access_baseline(['mine']))
    assert guard.admit(open_frame('access', 'remoteAccess/follow', {}))
    upstream = {'type': 'item', 'streamId': 'access', 'value': {'type': 'baseline', 'owner': True}}
    assert guard.filter(upstream)['value'] == initial == scoped_access_baseline(['mine'])
    assert upstream['value'] == {'type': 'baseline', 'owner': True}
    assert guard.streams == {'access': 'remoteAccess/follow'}
    assert 'globalThis["__DSH_REMOTE_ACCESS__"]' not in rendered
    assert 'window.boot = true' in rendered


def test_readonly_page_access_retains_history_and_file_reading():
    baseline = scoped_access_baseline(['mine'], read_only=True)
    session = next(grant for grant in baseline['grants'] if grant['resource']['kind'] == 'session')
    assert {'session/history', 'session/follow', 'workspaceFiles/read', 'workspaceFiles/stat'} <= set(session['actions'])
    assert not {'session/prompt', 'session/cancel', 'session/fork', 'fileUploads/upload', 'session/selectModel'} & set(session['actions'])
    rendered = dsh_web.rewrite_dsh_html('<head></head>', '/viewer/mine',
        session_id='mine', embedded=True, read_only=True)
    initial, _ = json.JSONDecoder().raw_decode(rendered.split('window.__DSH_REMOTE_ACCESS__ = ', 1)[1])
    assert initial == baseline


@pytest.mark.parametrize('activate', [True, False])
def test_follow_preserves_explicit_rc1_activation_choice(activate):
    guard = ScopedStreams(lambda value: value == 'mine', '/workspace/mine')
    frame = open_frame('history', 'session/follow', {'request': {
        'address': {'kind': 'session', 'sessionId': 'mine'},
        'assistantStream': True, 'activate': activate,
    }})
    assert guard.admit(frame)
    assert frame['payload']['args']['request']['activate'] is activate
    assert guard.streams == {'history': 'session/follow'}


@pytest.mark.parametrize('activate', [None, 0, 1, 'true', [], {}])
def test_follow_activation_field_requires_a_boolean(activate):
    guard = ScopedStreams(lambda value: value == 'mine', '/workspace/mine')
    assert not guard.admit(open_frame('history', 'session/follow', {'request': {
        'address': {'kind': 'session', 'sessionId': 'mine'}, 'activate': activate,
    }}))
    assert guard.streams == {}


@pytest.mark.asyncio
@pytest.mark.parametrize('preview', ['x' * 118 + '\ud83d…', '\ude00', '中文 😀 \\ud83d'])
async def test_scoped_downlink_preserves_unicode_and_continues_after_old_preview(preview):
    from starlette.websockets import WebSocket

    guard = ScopedStreams(lambda value: value == 'mine', '/workspace/mine')
    assert guard.admit(open_frame('control', 'session/control', {}))
    values = [preview, '后续消息仍可用 😀']
    frames = [
        {'type': 'item', 'streamId': 'control', 'value': {
            'type': 'projection', 'sessionId': 'mine', 'key': 'turnOutline',
            'value': [{'response': text}],
        }} for text in values
    ]
    received = []

    async def asgi_send(message):
        if message['type'] == 'websocket.send':
            # ASGI servers encode text frames as strict UTF-8 before sending.
            received.append(message['text'].encode('utf-8'))

    websocket = WebSocket({'type': 'websocket', 'path': '/'},
                          AsyncMock(return_value={'type': 'websocket.connect'}), asgi_send)
    await websocket.accept()

    async def incoming():
        for frame in frames:
            yield SimpleNamespace(type=dsh_web.aiohttp.WSMsgType.TEXT, data=json.dumps(frame))

    await dsh_web._upstream_to_client(websocket, incoming(), streams=guard)
    assert [json.loads(item) for item in received] == frames
    if preview.startswith('中文'):
        assert '中文'.encode() in received[0]
    assert '后续消息仍可用 😀'.encode() in received[1]


def test_carrier_rejects_cross_account_scopes_and_duplicate_stream_ids():
    guard = ScopedStreams(lambda value: value == 'mine', '/workspace/mine')
    assert not guard.admit(open_frame('a', 'session/follow', {'request': {'address': {'kind': 'session', 'sessionId': 'other'}}}))
    assert not guard.admit(open_frame('b', 'workspaceFiles/changes', {'workspaceFileScopeId': 'other', 'path': '/workspace/other'}))
    assert not guard.admit(open_frame('c', 'job/list', {'request': {}}))
    assert guard.admit(open_frame('a', 'session/follow', {'request': {'address': {'kind': 'subagent', 'parentSessionId': 'mine', 'childSessionId': 'child', 'mode': 'one-shot'}}}))
    assert not guard.admit(open_frame('a', '$events', {}))
    assert not guard.admit({'type': 'cancel', 'streamId': 'unknown'})


def test_host_wide_baselines_and_events_are_filtered():
    guard = ScopedStreams(lambda value: value == 'mine', '/workspace/mine')
    assert guard.admit(open_frame('control', 'session/control', {}))
    frame = {'type': 'item', 'streamId': 'control', 'value': {'type': 'baseline', 'value': {'projections': {'mine': {'asOfSeq': 1, 'values': {}}, 'other': {'asOfSeq': 9, 'values': {'private': 'secret'}}}}}}
    assert list(guard.filter(frame)['value']['value']['projections']) == ['mine']
    assert 'other' in frame['value']['value']['projections']
    assert guard.filter({'type': 'item', 'streamId': 'control', 'value': {'type': 'projection', 'sessionId': 'other'}}) is None
    assert guard.admit(open_frame('host', '$events', {}))
    ready = guard.filter({'type': 'item', 'streamId': 'host', 'value': {'type': 'ready', 'clientId': 'client', 'host': {'home': '/root'}}})
    assert ready['value']['host']['home'] == '/workspace/mine'
    assert guard.filter({'type': 'item', 'streamId': 'host', 'value': {'type': 'waterfall', 'agentId': 'other', 'eventId': 'secret', 'event': 'approval/request'}}) is None
    owned = {'type': 'item', 'streamId': 'host', 'value': {'type': 'waterfall', 'agentId': 'mine', 'eventId': 'ours', 'event': 'approval/request'}}
    assert guard.filter(owned) == owned
    assert guard.pending == {'ours': 'mine'}
    assert guard.filter({'type': 'item', 'streamId': 'host', 'value': {'type': 'emit', 'event': 'settings/document-updated', 'args': ['secret']}}) is None


def test_control_baseline_does_not_copy_unowned_projections():
    class UnownedProjection(dict):
        def __deepcopy__(self, memo):
            pytest.fail('Unowned projections must be removed before copying')

    guard = ScopedStreams(lambda value: value == 'mine', '/workspace/mine')
    assert guard.admit(open_frame('control', 'session/control', {}))
    owned = {'asOfSeq': 1, 'values': {'modelSelection': {'next': {'model': 'native'}}}}
    projections = {f'other-{index}': UnownedProjection(values={'private': index}) for index in range(6000)}
    projections['mine'] = owned
    frame = {'type': 'item', 'streamId': 'control', 'value': {
        'type': 'baseline', 'value': {'projections': projections},
    }}
    result = guard.filter(frame)
    returned = result['value']['value']['projections']
    assert list(returned) == ['mine']
    assert returned['mine'] == owned
    returned['mine']['values']['modelSelection']['next']['model'] = 'public'
    assert owned['values']['modelSelection']['next']['model'] == 'native'
    assert len(projections) == 6001


def test_workspace_baseline_does_not_copy_discarded_directory():
    class SharedDirectory(dict):
        def __deepcopy__(self, memo):
            pytest.fail('Shared workspace directory must not be copied')

    guard = ScopedStreams(lambda value: value == 'mine', '/workspace/mine')
    assert guard.admit(open_frame('workspace', 'workspace/follow', {}))
    directory = SharedDirectory(items=[{'name': 'private', 'path': '/other'}])
    frame = {'type': 'item', 'streamId': 'workspace', 'value': {
        'type': 'baseline', 'value': directory,
    }}
    result = guard.filter(frame)
    assert result['value']['value'] == {'items': [], 'archivedSessionIds': [], 'pinnedSessionIds': []}
    assert frame['value']['value'] is directory
    assert directory['items'] == [{'name': 'private', 'path': '/other'}]


@pytest.mark.parametrize('args,forwarded', [
    (['mine', 'standard'], True),
    (['mine', 'minimal'], True),
    (['other', 'standard'], False),
    ([], False),
    (['mine'], False),
    (['mine', 'standard', 'unexpected'], False),
    ([{'sessionId': 'mine'}, 'standard'], False),
    (['mine', None], False),
    (['mine', ''], False),
])
def test_preset_commit_refreshes_only_owned_session_command_catalog(args, forwarded):
    guard = ScopedStreams(lambda value: value == 'mine', '/workspace/mine')
    assert guard.admit(open_frame('host', '$events', {}))
    frame = {'type': 'item', 'streamId': 'host', 'value': {
        'type': 'emit', 'event': 'agent-preset/selected', 'args': args,
    }}
    assert guard.filter(frame) == (frame if forwarded else None)
    # A shared worker's unscoped notification cannot refresh every tenant.
    assert guard.filter({'type': 'item', 'streamId': 'host', 'value': {
        'type': 'emit', 'event': 'commands/change', 'args': [],
    }}) is None


@pytest.fixture
def executor(monkeypatch):
    monkeypatch.setattr(harness_runtime, 'get_event_emitter', lambda *a, **k: AsyncMock())
    instance = harness_runtime.HarnessRunExecutor(
        request=SimpleNamespace(), run=SimpleNamespace(id='run', session_id='local', harness_session_id='mine', message_id='reply', chat_id='chat', model_id='model', protocol='openai-responses', lease_owner=None, lease_generation=0),
        user=SimpleNamespace(id='user'), model={}, form_data={'messages': [{'role': 'user', 'content': 'hello'}]}, metadata={'dsh_native': True}, client=SimpleNamespace(), connection={})
    instance.target_turn = instance.latest_turn = 1
    instance._append_event = AsyncMock()
    instance._checkpoint_context = AsyncMock()
    instance._record_usage = AsyncMock(return_value={'input_tokens': 10, 'output_tokens': 3})
    return instance


@pytest.mark.asyncio
@pytest.mark.parametrize('replay_state', [
    {'responseId': 'response-a'},
    {'response': {'kind': 'pi-ai', 'version': 3, 'responseId': 'response-a'}, 'blocks': []},
])
async def test_native_usage_keeps_exact_provider_response_identity(executor, monkeypatch, replay_state):
    recorded = []

    def record_usage(**kwargs):
        recorded.append(kwargs)
        return SimpleNamespace(cost={}), True

    monkeypatch.setattr(harness_runtime.Agents, 'record_usage', record_usage)
    message = {'source': {'provider': executor.provider, 'replayState': replay_state}}
    await harness_runtime.HarnessRunExecutor._record_usage(
        executor, {'seq': 557, 'data': {'usage': {'outputTokens': 2330}}}, 9, 13, message,
    )

    assert recorded[0]['provider_response_id'] == 'response-a'
    assert recorded[0]['idempotency_key'] == 'usage:response-a'
    assert recorded[0]['step_key'] == '9:13'


@pytest.mark.asyncio
@pytest.mark.parametrize('saved_run,saved_session,baseline_session,expected', [
    ('previous-run', 'old-native', 'old-native', 72),
    ('run', 'old-native', 'old-native', 72),
    ('previous-run', 'mine', 'mine', 74),
    ('run', 'mine', 'mine', 60),
    ('run', 'mine', None, 72),
])
async def test_projection_baseline_uses_only_its_native_session_prefix(
    executor, monkeypatch, saved_run, saved_session, baseline_session, expected
):
    executor.run.config = {'harness_session': {'mode': 'continue'}}
    executor.projections = {'sessionStats': {'steps': 72}}
    harness = {
        'run_id': saved_run, 'session_id': saved_session,
        'projection_baseline_session_id': baseline_session,
        'projection_baseline': {'sessionStats': {'steps': 60}},
        'projections': {'sessionStats': {'steps': 74}},
    }
    monkeypatch.setattr(harness_runtime.Agents, 'get_session',
        lambda *a: SimpleNamespace(context_state={'harness': harness}))

    await executor._initialize_projection_baseline([])

    assert executor.projection_baseline['sessionStats']['steps'] == expected
    executor.projections = {'sessionStats': {'steps': 85}}
    assert executor._projection_delta('sessionStats', ('steps',)) == {'steps': 85 - expected}


@pytest.mark.asyncio
@pytest.mark.parametrize('saved_run', ['run', None])
async def test_legacy_recovery_checkpoint_cannot_supply_its_own_prefix(executor, monkeypatch, saved_run):
    executor.run.config = {'harness_session': {'mode': 'continue'}}
    executor.projections = {'sessionStats': {'steps': 85}}
    monkeypatch.setattr(harness_runtime.Agents, 'get_session', lambda *a: SimpleNamespace(
        context_state={'harness': {
            'run_id': saved_run, 'session_id': executor.run.harness_session_id,
            'projection_baseline': {'sessionStats': {'steps': 74}},
            'projections': {'sessionStats': {'steps': 80}},
        }}))
    events = [
        {'type': 'turn/start', 'data': {'turn': 9}},
        {'type': 'user/message', 'data': {'source': {'rpcId': executor.prompt_rpc_id}}},
    ]

    await executor._initialize_projection_baseline(events)

    assert executor.projection_baseline == {}
    assert executor._projection_delta('sessionStats', ('steps',)) == {}


@pytest.mark.asyncio
async def test_checkpoint_preserves_native_baseline_identity_for_recovery(executor, monkeypatch):
    executor.run.config = {'harness_session': {'mode': 'continue'}}
    executor.projection_baseline = {'sessionStats': {'steps': 72}}
    executor.projections = {'sessionStats': {'steps': 80}}
    session = SimpleNamespace(context_state={}, context_source_seq=-1, context_version=0)
    monkeypatch.setattr(harness_runtime.Agents, 'get_session', lambda *a: session)

    def update_context(*args, **kwargs):
        session.context_state = kwargs['state']
        return session

    monkeypatch.setattr(harness_runtime.Agents, 'update_context', update_context)
    await harness_runtime.HarnessRunExecutor._checkpoint_context(executor)
    executor.projection_baseline = {}
    executor.projections = {'sessionStats': {'steps': 85}}
    events = [
        {'type': 'turn/start', 'data': {'turn': 9}},
        {'type': 'user/message', 'data': {'source': {'rpcId': executor.prompt_rpc_id}}},
    ]

    await executor._initialize_projection_baseline(events)

    assert executor._projection_delta('sessionStats', ('steps',)) == {'steps': 13}


@pytest.mark.asyncio
async def test_binding_another_native_session_discards_cumulative_state(executor, monkeypatch):
    executor.projection_baseline = {'sessionStats': {'steps': 74}}
    executor.projections = {'sessionStats': {'steps': 85}}
    executor.projection_seqs = {'sessionStats': 900}
    executor.client.headers = {}
    monkeypatch.setattr(harness_runtime.Agents, 'bind_harness_session',
        lambda *a, **k: SimpleNamespace(**{**vars(executor.run), 'harness_session_id': 'new-native'}))

    await executor._bind_harness_session('new-native')

    assert executor.projection_baseline == executor.projections == executor.projection_seqs == {}
    executor._projection('sessionStats', {'steps': 72}, 100)
    assert executor.projections['sessionStats']['steps'] == 72


@pytest.mark.asyncio
async def test_live_stream_and_durable_commit_do_not_duplicate_text_or_usage(executor):
    await executor._frame('mux', {'type': 'assistant-stream', 'frame': {'type': 'start', 'attemptId': 'attempt', 'turn': 1, 'step': 1, 'startedAfterSeq': 0, 'revision': 1}})
    for index, text in enumerate(['hello', ' world']):
        await executor._frame('mux', {'type': 'assistant-stream', 'frame': {'type': 'chunk', 'attemptId': 'attempt', 'index': index, 'revision': index + 2, 'time': 100 + index, 'chunk': {'type': 'text-delta', 'index': 0, 'text': text}}})
    event = {'type': 'assistant/message', 'seq': 1, 'time': 200, 'surfaceOp': 'append', 'data': {'turn': 1, 'step': 1, 'message': {'role': 'assistant', 'content': [{'type': 'text', 'text': 'hello world'}]}, 'stream': [{'type': 'text-chunks', 'index': 0, 'time0': 100, 'dt': [1], 'texts': ['hello', ' world']}]}}
    await executor._frame('mux', {'type': 'event', 'event': event})
    await executor._frame('mux', {'type': 'event', 'event': event})
    assert executor.output()[0]['content'][0]['text'] == 'hello world'
    executor._record_usage.assert_awaited_once()
    assert executor.steps[(1, 1)].first_token_ms == 100


@pytest.mark.asyncio
async def test_failed_attempt_retains_usage_without_a_fake_visible_reply(executor):
    await executor._frame('mux', {'type': 'event', 'event': {'type': 'assistant/attempt', 'seq': 1, 'time': 300, 'data': {'turn': 1, 'step': 1, 'stream': [
        {'type': 'reasoning-chunks', 'index': 0, 'time0': 100, 'dt': [20], 'texts': ['', 'think']},
        {'type': 'chunk', 'time': 250, 'chunk': {'type': 'usage', 'usage': {'inputTokens': 10, 'outputTokens': 3}}}]}}})
    assert executor.output() == []
    assert executor.steps[(1, 1)].first_token_ms == 120
    executor._record_usage.assert_awaited_once()
    assert executor._append_event.await_args.args[0] == 'provider.attempt.completed'


@pytest.mark.asyncio
@pytest.mark.parametrize('target_known', [False, True])
async def test_first_step_timing_survives_prompt_admission_and_event_replay(executor, target_known):
    executor.target_turn = 1 if target_known else None
    executor.latest_turn = None
    executor._emit = AsyncMock()
    recorded_boundaries = []

    async def record_boundary(*args, **kwargs):
        recorded_boundaries.append(executor.dsh_event_provenance.copy())

    executor._append_event.side_effect = record_boundary
    events = [
        {'type': 'turn/start', 'seq': 1, 'time': 10, 'data': {'turn': 0}},
        {'type': 'step/start', 'seq': 2, 'time': 20, 'data': {'turn': 0, 'step': 1}},
        {'type': 'turn/start', 'seq': 3, 'time': 90, 'data': {'turn': 1}},
        {'type': 'step/start', 'seq': 4, 'time': 100, 'data': {'turn': 1, 'step': 1}},
        {'type': 'user/message', 'seq': 5, 'time': 101, 'data': {
            'source': {'rpcId': executor.prompt_rpc_id},
        }},
        {'type': 'assistant/chunk', 'seq': 6, 'time': 120, 'data': {
            'turn': 1, 'step': 1, 'chunk': {'type': 'text-delta', 'index': 0, 'text': 'reply'},
        }},
        {'type': 'turn/start', 'seq': 7, 'time': 200, 'data': {'turn': 2}},
        {'type': 'step/start', 'seq': 8, 'time': 210, 'data': {'turn': 2, 'step': 1}},
        {'type': 'user/message', 'seq': 9, 'time': 211, 'data': {
            'source': {'rpcId': 'another-request'},
        }},
    ]
    for event in events:
        await executor._session_event(event)
    first_pass = executor._append_event.await_args_list[:]
    for event in events:
        await executor._session_event(event)
    assert executor._append_event.await_args_list == first_pass
    assert [call.args[0] for call in first_pass] == [
        'turn.started', 'provider.started', 'prompt.accepted',
    ]
    assert [call.kwargs['dedupe_key'] for call in first_pass] == [
        'harness:event:3', 'harness:event:4', 'harness:event:5',
    ]
    assert recorded_boundaries == [
        {'harness:event:3': {'seq': 3, 'time': 90}},
        {'harness:event:4': {'seq': 4, 'time': 100}},
        {'harness:event:5': {'seq': 5, 'time': 101}},
    ]
    assert set(executor.steps) == {(1, 1)}
    assert executor.steps[(1, 1)].started_ms == 100
    executor.projection_baseline = {'sessionStats': {'ttftMs': 0, 'ttftSteps': 0}}
    executor.projections = {'sessionStats': {'ttftMs': 600, 'ttftSteps': 2}}
    assert executor._timing_usage({})['time_to_first_token_ms'] == 20


@pytest.mark.parametrize('record,expected', [
    ({'type': 'tool-call-chunks', 'time0': 100, 'dt': [], 'args': [''], 'name': 'bash'}, 100),
    ({'type': 'tool-call-chunks', 'time0': 100, 'dt': [20], 'args': ['', '{}']}, 120),
    ({'type': 'chunk', 'time': 100, 'chunk': {
        'type': 'tool-call-delta', 'index': 0, 'name': 'bash', 'argumentsDelta': '',
    }}, 100),
    ({'type': 'tool-call-chunks', 'time0': 100, 'dt': [], 'args': ['']}, 150),
])
def test_durable_stream_counts_the_first_tool_token(executor, record, expected):
    step = executor._step(1, 1)
    executor._embedded_stream_stats(step, [record, {
        'type': 'text-chunks', 'time0': 150, 'dt': [], 'texts': ['later text'],
    }])
    assert step.first_token_ms == expected
    # A retry must preserve the first attempt's original token boundary.
    executor._embedded_stream_stats(step, [{
        'type': 'tool-call-chunks', 'time0': 200, 'dt': [], 'args': ['{}'],
    }])
    assert step.first_token_ms == expected


@pytest.mark.asyncio
@pytest.mark.parametrize('transport', ['assistant-stream', 'session-event'])
async def test_live_tool_token_timing_ignores_other_turns_and_survives_retry(executor, transport):
    async def send(turn, seq, time, chunk):
        if transport == 'assistant-stream':
            await executor._assistant_chunk(turn, 1, time, chunk)
        else:
            await executor._session_event({'type': 'assistant/chunk', 'seq': seq, 'time': time,
                'data': {'turn': turn, 'step': 1, 'chunk': chunk}})

    chunk = {'type': 'tool-call-delta', 'index': 0, 'name': 'bash', 'argumentsDelta': ''}
    await send(2, 1, 50, chunk)
    assert executor.steps == {}
    await send(1, 2, 100, {'type': 'tool-call-delta', 'index': 0, 'argumentsDelta': ''})
    assert executor.steps[(1, 1)].first_token_ms is None
    await send(1, 3, 120, chunk)
    await executor._assistant_stream({'type': 'start', 'attemptId': 'retry', 'turn': 1, 'step': 1})
    await send(1, 4, 200, {**chunk, 'argumentsDelta': '{}'})
    assert executor.steps[(1, 1)].first_token_ms == 120


@pytest.mark.asyncio
async def test_new_jobs_and_projection_baselines_establish_readiness(executor):
    executor._sync_jobs = AsyncMock()
    await executor._frame('jobs', {'type': 'rows', 'jobs': []})
    assert executor._jobs_snapshot_ready.is_set()
    await executor._frame('control', {'type': 'baseline', 'value': {'projections': {'mine': {'asOfSeq': 4, 'values': {'inbox': {'next-turn': [{'id': 'pending', 'source': {'rpcId': 'queued'}}], 'next-step': []}}}}}})
    assert executor.queue_items[0]['placement'] == 'queued'
    assert 'queued' in executor._queued_prompt_rpc_ids


@pytest.mark.asyncio
async def test_slow_logical_stream_does_not_block_other_streams():
    slow, fast = asyncio.Queue(maxsize=1), asyncio.Queue(maxsize=2)
    slow.put_nowait('old')
    class Socket:
        closed = False
        send_json = AsyncMock()
        def __aiter__(self):
            async def frames():
                for stream in ['slow', 'fast']:
                    yield SimpleNamespace(data=json.dumps({'type': 'item', 'streamId': stream, 'value': {'type': 'ok'}}))
            return frames()
    mux = GatewayMux(None, '', {})
    mux.socket = Socket()
    mux.streams = {'slow': slow, 'fast': fast}
    await asyncio.wait_for(mux._read(), 1)
    assert isinstance(slow.get_nowait(), RuntimeError)
    mux.socket.send_json.assert_awaited_once_with({'type': 'cancel', 'streamId': 'slow'})
    # Carrier closure tells the fast consumer to recover its durable snapshot.
    assert isinstance(fast.get_nowait(), RuntimeError)


def test_browser_cannot_open_host_terminals():
    guard = ScopedStreams(lambda identity: identity == 'mine', '/workspace/mine')
    for endpoint in ('terminal/retain', 'terminal/follow'):
        assert not guard.admit(open_frame(endpoint, endpoint, {'sessionId': 'mine'}))
