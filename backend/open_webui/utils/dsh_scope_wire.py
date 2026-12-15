"""Scope the current DSH Remote protocol using WangH's existing ownership policy."""
from __future__ import annotations

from copy import deepcopy
from collections.abc import Callable, Iterable
import posixpath

from open_webui.utils.dsh_wire import _METHODS

ALIASES = {value: key for key, value in _METHODS.items() if key != 'subagent.history'}
ALIASES.update({
    'directoryPicker/list': 'host.listDirectory',
    'directoryPicker/createDirectory': 'host.createDirectory',
    'directoryPicker/pick': 'host.pickDirectory',
    'permissionPresets/catalog': 'permissionPresets.catalog',
    'officeKit/generation': 'officeToPdf.generation',
    'officeKit/render': 'officeToPdf.render',
})
SERVICE_ONLY = frozenset({
    'session/bindModel', 'session/setTools', 'session/importHistory',
    'session/initializeDefaultModel', 'settings/update', 'settings/replace',
    'settings/mutate', 'settings/openSettingsDocument',
})

# Generated from the candidate's Remote signatures, not from the retired RPC API.
BROWSER_ARGUMENTS = {
    'officeKit/generation': (frozenset(), frozenset()),
    'officeKit/render': (frozenset(['workspaceFileScopeId', 'path', 'priority']), frozenset(['workspaceFileScopeId', 'path', 'priority'])),
    'officeToPdf/generation': (frozenset(), frozenset()),
    'officeToPdf/render': (frozenset(['workspaceFileScopeId', 'path', 'priority']), frozenset(['workspaceFileScopeId', 'path', 'priority'])),
    'agentPresets/list': (frozenset([]), frozenset([])),
    'agentPresets/read': (frozenset(['agentPreset']), frozenset(['agentPreset'])),
    'agentPresets/select': (frozenset(['agentId', 'agentPreset']), frozenset(['agentId', 'agentPreset'])),
    'agentTeams/setEnabled': (frozenset(['agentId', 'enabled']), frozenset(['agentId', 'enabled'])),
    'commands/execute': (frozenset(['agentId', 'line', 'submittedAttachments']), frozenset(['agentId', 'line', 'submittedAttachments'])),
    'commands/list': (frozenset(['agentId']), frozenset(['agentId'])),
    'directoryPicker/createDirectory': (frozenset(['path', 'name']), frozenset(['path', 'name'])),
    'directoryPicker/list': (frozenset([]), frozenset(['path'])),
    'directoryPicker/pick': (frozenset([]), frozenset([])),
    'fileReferences/list': (frozenset(['agentId', 'query']), frozenset(['agentId', 'query'])),
    'goals/clear': (frozenset(['agentId', 'ref']), frozenset(['agentId', 'ref'])),
    'goals/complete': (frozenset(['agentId', 'ref']), frozenset(['agentId', 'ref'])),
    'goals/create': (frozenset(['agentId', 'request']), frozenset(['agentId', 'request'])),
    'goals/edit': (frozenset(['agentId', 'ref', 'request']), frozenset(['agentId', 'ref', 'request'])),
    'goals/get': (frozenset(['agentId']), frozenset(['agentId'])),
    'goals/pause': (frozenset(['agentId', 'ref']), frozenset(['agentId', 'ref'])),
    'goals/resume': (frozenset(['agentId', 'ref']), frozenset(['agentId', 'ref'])),
    'job/kill': (frozenset(['request']), frozenset(['request'])),
    'permissionPresets/catalog': (frozenset([]), frozenset([])),
    'session/attachment': (frozenset(['request']), frozenset(['request'])),
    'session/cancel': (frozenset(['request']), frozenset(['request'])),
    'session/create': (frozenset(['request']), frozenset(['request'])),
    'session/editAssistantText': (frozenset(['request']), frozenset(['request'])),
    'session/events': (frozenset(['request']), frozenset(['request'])),
    'session/fork': (frozenset(['request']), frozenset(['request'])),
    'session/history': (frozenset(['request']), frozenset(['request'])),
    'session/list': (frozenset(['request']), frozenset(['request'])),
    'session/modelCatalog': (frozenset([]), frozenset([])),
    'session/page': (frozenset(['request']), frozenset(['request'])),
    'session/projections': (frozenset(['request']), frozenset(['request'])),
    'session/prompt': (frozenset(['request']), frozenset(['request'])),
    'session/rename': (frozenset(['request']), frozenset(['request'])),
    'session/search': (frozenset(['request']), frozenset(['request'])),
    'session/selectModel': (frozenset(['request']), frozenset(['request'])),
    'session/selectSkills': (frozenset(['request']), frozenset(['request'])),
    'session/selectTools': (frozenset(['request']), frozenset(['request'])),
    'session/setPermission': (frozenset(['request']), frozenset(['request'])),
    'session/toolCatalog': (frozenset(['request']), frozenset(['request'])),
    'session/updateQueue': (frozenset(['request']), frozenset(['request'])),
    'sessionReferenceResolver/candidates': (frozenset(['agentId', 'query']), frozenset(['agentId', 'query'])),
    'settings/describe': (frozenset([]), frozenset([])),
    'skills/list': (frozenset(['request']), frozenset(['request'])),
    'subagents/interruptByParent': (frozenset(['childSessionId', 'parentSessionId', 'mode']), frozenset(['childSessionId', 'parentSessionId', 'mode'])),
    'subagents/prompt': (frozenset(['request']), frozenset(['request'])),
    'terminal/close': (frozenset(['agentId', 'id']), frozenset(['agentId', 'id'])),
    'terminal/create': (frozenset(['agentId', 'request']), frozenset(['agentId', 'request'])),
    'terminal/environment': (frozenset(['agentId']), frozenset(['agentId'])),
    'terminal/list': (frozenset(['sessionId']), frozenset(['sessionId'])),
    'terminal/rename': (frozenset(['agentId', 'id', 'title']), frozenset(['agentId', 'id', 'title'])),
    'terminal/resize': (frozenset(['agentId', 'id', 'attachmentId', 'cols', 'rows']), frozenset(['agentId', 'id', 'attachmentId', 'cols', 'rows'])),
    'terminal/shells': (frozenset(['agentId']), frozenset(['agentId'])),
    'terminal/write': (frozenset(['agentId', 'id', 'attachmentId', 'data']), frozenset(['agentId', 'id', 'attachmentId', 'data'])),
    'userQuestions/answer': (frozenset(['agentId', 'callId', 'answer']), frozenset(['agentId', 'callId', 'answer'])),
    'workspace/archiveSession': (frozenset(['request']), frozenset(['request'])),
    'workspace/insertSessionBefore': (frozenset(['request']), frozenset(['request'])),
    'workspace/pinSession': (frozenset(['request']), frozenset(['request'])),
    'workspace/unarchiveSession': (frozenset(['request']), frozenset(['request'])),
    'workspace/unpinSession': (frozenset(['request']), frozenset(['request'])),
    'workspaceFiles/list': (frozenset(['workspaceFileScopeId', 'path']), frozenset(['workspaceFileScopeId', 'path'])),
    'workspaceFiles/read': (frozenset(['workspaceFileScopeId', 'path', 'range']), frozenset(['workspaceFileScopeId', 'path', 'range'])),
    'workspaceFiles/readBytes': (frozenset(['workspaceFileScopeId', 'path', 'options']), frozenset(['workspaceFileScopeId', 'path', 'options'])),
    'workspaceFiles/search': (frozenset(['workspaceFileScopeId', 'request']), frozenset(['workspaceFileScopeId', 'request'])),
    'workspaceFiles/stat': (frozenset(['workspaceFileScopeId', 'path']), frozenset(['workspaceFileScopeId', 'path'])),
}

OFFICE_PREVIEW_METHODS = frozenset({
    'officeKit/generation', 'officeKit/render',
    'officeToPdf/generation', 'officeToPdf/render',
})

# Only the embedded product's supported surface is reachable. New upstream
# namespaces stay private until their owner and billing boundary are adapted.
BROWSER_METHODS = frozenset({
    *OFFICE_PREVIEW_METHODS,
    'session/list', 'session/search', 'session/create', 'session/history',
    'session/page', 'session/events', 'session/projections', 'session/modelCatalog',
    'session/selectModel', 'session/editAssistantText', 'session/setPermission',
    'session/rename', 'session/fork', 'session/prompt', 'session/attachment',
    'session/updateQueue', 'session/cancel', 'session/toolCatalog',
    'session/selectTools', 'session/selectSkills', 'skills/list',
    'commands/list', 'commands/execute', 'fileReferences/list',
    'sessionReferenceResolver/candidates', 'agentPresets/list', 'agentPresets/read',
    'agentPresets/select', 'permissionPresets/catalog', 'settings/describe',
    'subagents/prompt', 'subagents/interruptByParent',
    'agentTeams/setEnabled',
    'directoryPicker/list', 'directoryPicker/createDirectory', 'directoryPicker/pick',
    'workspace/archiveSession', 'workspace/unarchiveSession', 'workspace/pinSession',
    'workspace/unpinSession', 'workspace/insertSessionBefore',
    'job/kill', 'userQuestions/answer',
    *{f'goals/{name}' for name in ('get', 'create', 'edit', 'pause', 'resume', 'complete', 'clear')},
    *{f'workspaceFiles/{name}' for name in ('read', 'readBytes', 'stat', 'list', 'search')},
})

# rc1 resolves these calls without a Session; create also accepts a bound Session.
_GLOBAL_ACCESS_METHODS = frozenset({
    'officeKit/generation', 'officeToPdf/generation', 'session/list', 'session/search', 'session/create',
    'session/modelCatalog', 'agentPresets/list', 'agentPresets/read',
    'permissionPresets/catalog', 'settings/describe',
    'directoryPicker/list', 'directoryPicker/createDirectory', 'directoryPicker/pick',
})
_GLOBAL_STREAMS = frozenset({'session/control', 'workspace/follow', 'remoteAccess/follow'})
_SESSION_STREAMS = frozenset({'session/follow', 'job/list', 'job/follow', 'workspaceFiles/changes'})
_READ_ACCESS_NAMES = frozenset({
    'generation', 'list', 'search', 'history', 'page', 'events', 'projections', 'modelCatalog',
    'toolCatalog', 'attachment', 'read', 'readBytes', 'stat', 'catalog', 'describe', 'get',
})


def scoped_access_baseline(session_ids: Iterable[str], *, read_only: bool = False) -> dict:
    """Describe existing embedded capabilities for only this chat's owned Sessions."""
    global_actions = (BROWSER_METHODS & _GLOBAL_ACCESS_METHODS) | _GLOBAL_STREAMS
    session_actions = ((BROWSER_METHODS - _GLOBAL_ACCESS_METHODS)
        | _SESSION_STREAMS | {'session/create', 'fileUploads/upload', 'userQuestions/attachWait'})
    if read_only:
        global_actions = {action for action in global_actions
            if action in _GLOBAL_STREAMS or action.rsplit('/', 1)[-1] in _READ_ACCESS_NAMES}
        session_actions = {action for action in session_actions
            if action in _SESSION_STREAMS or action in OFFICE_PREVIEW_METHODS
            or action.rsplit('/', 1)[-1] in _READ_ACCESS_NAMES}
    return {'type': 'baseline', 'owner': False, 'grants': [
        {'resource': {'kind': 'global'}, 'actions': sorted(global_actions)},
        *({'resource': {'kind': 'session', 'id': session_id}, 'actions': sorted(session_actions)}
          for session_id in sorted(set(session_ids)) if session_id),
    ]}


def workspace_path_allowed(root: str, path: object, base_file: object = None) -> bool:
    """Check browser paths lexically; the Executor also resolves real paths."""
    if not isinstance(path, str) or not path or '\x00' in path or '://' in path:
        return False
    def confined(value):
        normalized = posixpath.normpath(value.replace('\\', '/'))
        target = normalized if normalized.startswith('/') else posixpath.join(root, normalized)
        target = posixpath.normpath(target)
        return target == root or target.startswith(root.rstrip('/') + '/')
    if base_file is not None:
        if not isinstance(base_file, str) or not confined(base_file):
            return False
        if not path.startswith('/'):
            path = posixpath.join(posixpath.dirname(base_file), path)
    return confined(path)


def internal_request(envelope: object) -> dict:
    """Decode named arguments for existing WangH admission and ownership checks."""
    if not isinstance(envelope, dict):
        raise ValueError('Invalid DSH request envelope')
    method = envelope.get('method')
    payload = envelope.get('payload')
    if not isinstance(method, str) or not isinstance(payload, dict):
        raise ValueError('Invalid DSH request envelope')
    if method.startswith('credentials/') or method in SERVICE_ONLY:
        raise ValueError('This operation is restricted to the runtime service')
    if method not in BROWSER_METHODS:
        raise ValueError('This DSH operation is unavailable in the embedded application')
    args = payload.get('args')
    if not isinstance(args, dict):
        raise ValueError('DSH Remote requires named arguments')
    required, accepted = BROWSER_ARGUMENTS[method]
    if not required.issubset(args) or not set(args).issubset(accepted):
        raise ValueError('DSH Remote arguments do not match the method')
    internal = ALIASES.get(method, method.replace('/', '.'))
    if method == 'session/modelCatalog':
        data = {}
    elif method == 'session/list':
        data = args.get('request', {})
    elif method == 'agentPresets/select':
        data = {'sessionId': args.get('agentId'), 'agentPreset': args.get('agentPreset')}
    elif method == 'agentTeams/setEnabled':
        data = {'sessionId': args.get('agentId'), 'enabled': args.get('enabled')}
    elif method.startswith('directoryPicker/'):
        data = dict(args)
    elif method.startswith(('workspaceFiles/', 'terminal/')) or internal == 'officeToPdf.render':
        data = dict(args)
        data['sessionId'] = args.get('workspaceFileScopeId', args.get('agentId', args.get('sessionId')))
    elif method.startswith('goals/'):
        data = dict(args)
        data['sessionId'] = data.pop('agentId', None)
    elif method in {'commands/list', 'commands/execute', 'fileReferences/list', 'sessionReferenceResolver/candidates'}:
        data = {'args': {**args, 'images': args.get('submittedAttachments', [])}}
        internal = method
    elif method == 'subagents/interruptByParent':
        data = dict(args)
    elif method == 'userQuestions/answer':
        data = {**args, 'sessionId': args.get('agentId')}
    elif method.startswith('session/') or method.startswith(('skills/', 'subagents/', 'workspace/', 'job/')):
        data = args.get('request', {})
    else:
        data = dict(args)
    if not isinstance(data, dict):
        raise ValueError('DSH Remote request is invalid')
    return {**envelope, 'method': internal, 'payload': data}


def session_address_allowed(address: object, allowed, subagent_allowed=None) -> bool:
    """Validate ordinary and direct-child addresses before DSH resolves them."""
    if not isinstance(address, dict):
        return False
    if address.get('kind') == 'session':
        return set(address) == {'kind', 'sessionId'} and allowed(address.get('sessionId'))
    if address.get('kind') == 'subagent':
        return (set(address) == {'kind', 'parentSessionId', 'childSessionId', 'mode'}
            and subagent_allowed is not None
            and isinstance(address['parentSessionId'], str)
            and isinstance(address['childSessionId'], str)
            and isinstance(address['mode'], str)
            and subagent_allowed(address['parentSessionId'], address['childSessionId'], address['mode']))
    return False


_PRIVATE_SUBAGENT_EVENTS = frozenset({
    'developer/message', 'system/message', 'request/header',
    'session/chat-tags-llm-request', 'session/title-llm-request', 'web/hosted-search-request',
})


def subagent_public_record(record: dict) -> dict:
    """Keep journal sequence positions while concealing internal model inputs."""
    event = record['event']
    if event['type'] not in _PRIVATE_SUBAGENT_EVENTS:
        return record
    return {**record, 'event': {'type': 'wangh/private-event', 'seq': event['seq'],
        'time': event['time'], 'data': {}, 'ignorable': True}}


class ScopedStreams:
    """Track only authorized logical streams and filter their Host-wide downlinks."""
    def __init__(self, allowed, workspace_root: str, *, access_snapshot: Callable[[], dict] | None = None,
                 subagent_allowed=None,
                 readable=None, remember_catalog=lambda _parent, _entries: (),
                 remember_summary=lambda _summary: None):
        self.allowed = allowed
        self.subagent_allowed = subagent_allowed
        self.readable = readable if readable is not None else allowed
        self.remember_catalog = remember_catalog
        self.remember_summary = remember_summary
        self.workspace_root = workspace_root
        self.access_snapshot = access_snapshot or (lambda: scoped_access_baseline([]))
        self.streams: dict[str, str] = {}
        self.follows: dict[str, dict] = {}
        self.event_clients: set[str] = set()
        self.pending: dict[str, str] = {}
        self.event_streams: dict[str, str] = {}
        self.pending_streams: dict[str, str] = {}

    def close_stream(self, stream_id: str) -> bool:
        """Release correlation state when a logical stream is cancelled or ended."""
        endpoint = self.streams.pop(stream_id, None)
        self.follows.pop(stream_id, None)
        client_id = self.event_streams.pop(stream_id, None)
        if client_id is not None:
            self.event_clients.discard(client_id)
        for event_id, owner in tuple(self.pending_streams.items()):
            if owner == stream_id:
                self.pending_streams.pop(event_id, None)
                self.pending.pop(event_id, None)
        return endpoint is not None

    def bypassed_waterfall(self, frame: object) -> dict | None:
        """Delegate Host interactions that this embedded carrier cannot answer."""
        if not isinstance(frame, dict) or frame.get('type') != 'item':
            return None
        stream_id = frame.get('streamId')
        if self.streams.get(stream_id) != '$events':
            return None
        value = frame.get('value')
        if not isinstance(value, dict) or value.get('type') != 'waterfall':
            return None
        if (self.allowed(value.get('agentId'))
            and value.get('event') in {'approval/request', 'user-questions/request'}
            and len(self.pending) < 128):
            return None
        client_id = self.event_streams.get(stream_id)
        event_id = value.get('eventId')
        if client_id is None or not isinstance(event_id, str) or not event_id:
            raise ValueError('DSH interaction arrived without a ready correlation')
        return {'clientId': client_id, 'eventId': event_id, 'outcome': {'kind': 'next'}}

    def admit(self, frame: object) -> bool:
        if not isinstance(frame, dict):
            return False
        stream_id = frame.get('streamId')
        if not isinstance(stream_id, str) or not stream_id or len(stream_id) > 256:
            return False
        if frame.get('type') == 'cancel':
            return self.close_stream(stream_id)
        if frame.get('type') != 'open' or stream_id in self.streams or len(self.streams) >= 128:
            return False
        endpoint = frame.get('endpoint')
        payload = frame.get('payload')
        args = payload.get('args') if isinstance(payload, dict) else None
        if not isinstance(args, dict):
            return False
        request = args.get('request')
        if endpoint in {'session/follow'}:
            valid = (set(args) == {'request'} and isinstance(request, dict)
                and set(request) <= {'address', 'maxMessages', 'turnWindow', 'assistantStream', 'activate'}
                and ('activate' not in request or isinstance(request['activate'], bool))
                and session_address_allowed(request.get('address'), self.allowed, self.subagent_allowed))
        elif endpoint in {'job/list', 'job/follow'}:
            valid = (set(args) == {'request'} and isinstance(request, dict)
                and set(request) <= {'sessionId', 'jobId'} and self.allowed(request.get('sessionId')))
        elif endpoint == 'workspaceFiles/changes':
            valid = (set(args) == {'workspaceFileScopeId', 'path'} and self.readable(args.get('workspaceFileScopeId'))
                and workspace_path_allowed(self.workspace_root, args.get('path')))
        elif endpoint == 'userQuestions/attachWait':
            valid = (set(args) == {'agentId', 'callId'} and self.allowed(args.get('agentId'))
                and isinstance(args.get('callId'), str) and 0 < len(args['callId']) <= 256)
        else:
            valid = endpoint in _GLOBAL_STREAMS | {'$events'} and not args
        if valid:
            self.streams[stream_id] = endpoint
            if endpoint == 'session/follow':
                self.follows[stream_id] = request['address']
        return valid

    def filter(self, frame: object) -> dict | None:
        if not isinstance(frame, dict) or frame.get('streamId') not in self.streams:
            return None
        if frame.get('type') in {'end', 'error'}:
            self.close_stream(frame['streamId'])
            return frame
        if frame.get('type') != 'item' or not isinstance(frame.get('value'), dict):
            return None
        endpoint = self.streams[frame['streamId']]
        value = frame['value']
        if endpoint == 'session/follow':
            address = self.follows[frame['streamId']]
            is_subagent = address['kind'] == 'subagent'
            if value.get('type') == 'snapshot':
                session_id = address['childSessionId'] if is_subagent else address['sessionId']
                values = value.get('projections', {}).get('values', {})
                self.remember_catalog(session_id, values.get('subagentCatalog'))
                if is_subagent:
                    value = {**value, 'records': [subagent_public_record(record) for record in value['records']]}
            elif is_subagent and value.get('type') == 'event':
                value = subagent_public_record(value)
        elif endpoint == 'remoteAccess/follow':
            if value.get('type') != 'baseline':
                return None
            # The authenticated Worker sees its owner; the browser sees WangH's chat policy.
            value = self.access_snapshot()
        elif endpoint == 'session/control':
            if value.get('type') == 'baseline':
                baseline = value.get('value', {})
                # A shared Host baseline can contain thousands of sessions.
                # Filter before copying; downstream model projection mutates
                # only the owned values and must not alter the source frame.
                projections = baseline.get('projections', {})
                owned = {key: item for key, item in projections.items() if self.readable(key)}
                pending = list(owned)
                for parent_id in pending:
                    catalog = owned[parent_id].get('values', {}).get('subagentCatalog')
                    for child_id in self.remember_catalog(parent_id, catalog):
                        if child_id in projections and child_id not in owned:
                            owned[child_id] = projections[child_id]
                            pending.append(child_id)
                value = deepcopy({**value, 'value': {**baseline, 'projections': owned}})
            elif value.get('type') != 'projection' or not self.readable(value.get('sessionId')):
                return None
            else:
                for change in value.get('changes', ()):
                    if change.get('key') == 'subagentCatalog':
                        self.remember_catalog(value['sessionId'], change.get('val'))
        elif endpoint == 'workspace/follow':
            # Embedded WangH owns grouping; publish no shared Host workspace names or paths.
            if value.get('type') == 'baseline':
                value = {**value, 'value': {'items': [], 'archivedSessionIds': [], 'pinnedSessionIds': []}}
            else:
                return None
        elif endpoint == '$events':
            kind = value.get('type')
            if kind == 'ready':
                client_id = value.get('clientId')
                if not isinstance(client_id, str):
                    return None
                self.event_clients.add(client_id)
                self.event_streams[frame['streamId']] = client_id
                value = {**value, 'host': {'home': self.workspace_root}}
            elif kind == 'waterfall':
                if not self.allowed(value.get('agentId')):
                    return None
                if value.get('event') not in {'approval/request', 'user-questions/request'} or len(self.pending) >= 128:
                    return None
                if not isinstance(value.get('eventId'), str) or not value['eventId']:
                    raise ValueError('Invalid DSH interaction correlation')
                self.pending[value['eventId']] = value['agentId']
                self.pending_streams[value['eventId']] = frame['streamId']
            elif kind == 'cancel':
                if self.pending.pop(value.get('eventId'), None) is None:
                    return None
                self.pending_streams.pop(value['eventId'], None)
            elif kind == 'emit':
                args = value.get('args')
                if not isinstance(args, list):
                    return None
                event = value.get('event')
                if event == 'api-session/added':
                    if not args or not isinstance(args[0], dict):
                        return None
                    self.remember_summary(args[0])
                    if not self.readable(args[0].get('sessionId')):
                        return None
                elif event == 'agent-preset/selected':
                    # Native command and capability caches follow this committed
                    # session event; other users' mode changes remain private.
                    if (len(args) != 2 or not isinstance(args[0], str)
                        or not self.allowed(args[0])
                        or not isinstance(args[1], str) or not args[1]):
                        return None
                elif event in {'api-session/activity', 'api-session/error', 'api-session/removed', 'api-session/status'}:
                    if not args or not self.readable(args[0]):
                        return None
                elif event not in {'permission-presets/catalog-changed', 'llm/adapters-updated'}:
                    return None
            else:
                return None
        return {**frame, 'value': value}
