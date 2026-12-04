import { describe, expect, it, vi } from 'vitest';

import {
	DSH_DOCX_PREVIEW_REQUEST_MESSAGE,
	DSH_DOCX_PREVIEW_RESULT_MESSAGE,
	DSH_PPTX_PREVIEW_REQUEST_MESSAGE,
	DSH_PPTX_PREVIEW_RESULT_MESSAGE,
	DSH_READY_MESSAGE,
	DSH_RUNTIME_STATE_MESSAGE,
	DSH_MODEL_SELECTED_MESSAGE,
	DSH_CHAT_FORKED_MESSAGE,
	DSH_CREATE_FOLDER_MESSAGE,
	DshDraftWorkspaceSelection,
	type DshDraftWorkspaceTarget,
	type DshWorkspaceBinding,
	dshChatForkedMessage,
	dshContextPreferencesMessage,
	dshCompletionNotification,
	DSH_NOTIFICATION_MESSAGE,
	dshDocxPreviewRequest,
	dshModelSelectedMessage,
	dshPptxPreviewRequest,
	dshWorkspaceBindingMessage,
	dshRuntimeStateMessage,
	isDshReadyMessage,
	isDshCreateFolderMessage,
	parseDshWorkspaceBinding,
	renderDshDocxPreview,
	renderDshPptxPreview,
	resolveDshSurfaceLocation,
	dshSurfaceView,
	type DshSurfaceViewState,
	createDshPreferencesMessage,
	normalizeTranscriptView
} from './dshSurface';
import { recoverDshRuntimeConnection } from './dshSurface';

const contextDefaults = {
	defaultPlacement: 'all', defaultGranularity: 'step', defaultTimelineMode: 'total',
	defaultDeltaBase: 'step', defaultToolSort: 'count', defaultFileSort: 'lines', sessionPanelCard: 'show'
};

describe('embedded Context account preferences', () => {
	const frame = {} as Window;
	const preferences = {
		defaultPlacement: 'sidebar', defaultGranularity: 'turn', defaultTimelineMode: 'delta',
		defaultDeltaBase: 'turn', defaultToolSort: 'size', defaultFileSort: 'path', sessionPanelCard: 'hide'
	} as const;
	const event = { origin: 'https://app.test', source: frame,
		data: { type: 'wangh:dsh:preferences', 'dsh-context': preferences } };
	const parse = (message: Pick<MessageEvent, 'origin' | 'source' | 'data'>) =>
		dshContextPreferencesMessage(message, event.origin, frame);
	it('publishes and accepts all seven settings through the existing account bridge', () => {
		expect(createDshPreferencesMessage('light', { 'dsh-context': preferences }, '', 'en')['dsh-context']).toEqual(preferences);
		expect(parse(event)).toEqual(preferences);
	});
	it('rejects foreign frames and origins, and only accepts known enum fields', () => {
		expect(parse({ ...event, origin: 'https://elsewhere.test' })).toBeNull();
		expect(parse({ ...event, source: {} as Window })).toBeNull();
		expect(dshContextPreferencesMessage({ ...event, source: null }, event.origin, null)).toBeNull();
		expect(parse({ ...event, data: { type: 'other', 'dsh-context': preferences } })).toBeNull();
		for (const value of [null, [], 'all', {}, { defaultPlacement: 'invalid', promptPrefix: 'removed' }]) {
			expect(parse({ ...event, data: { type: event.data.type, 'dsh-context': value } })).toBeNull();
		}
		expect(parse({ ...event, data: { type: event.data.type, theme: 'dark', 'dsh-context': {
			defaultGranularity: 'turn', defaultToolSort: 'invalid', promptSuffix: 'removed'
		} } })).toEqual({ defaultGranularity: 'turn' });
	});
	it('defaults missing or invalid stored values without exposing removed settings', () => {
		const stored = { defaultGranularity: 'turn', defaultToolSort: 'invalid', promptPrefix: 'removed' };
		const payload = createDshPreferencesMessage('light', { 'dsh-context': stored } as never, '', 'en');
		expect(payload['dsh-context']).toEqual({ ...contextDefaults, defaultGranularity: 'turn' });
	});
});

describe('embedded completion notifications', () => {
	const frame = {} as Window;
	const payload = { type: DSH_NOTIFICATION_MESSAGE, sessionId: 'native-a', turn: 2,
		title: 'Response complete', body: 'Finished', reason: 'completed' };
	const event = (data = payload) => ({ origin: 'https://app.test', source: frame, data });
	it('routes the current session to the existing host completion handler', () => {
		expect(dshCompletionNotification(event(), 'https://app.test', frame, 'chat-a', 'native-a'))
			.toEqual({ chat_id: 'chat-a', data: { type: 'chat:completion', data: {
				done: true, notification_id: 'dsh:native-a:2', content: 'Finished', finish_reason: 'completed'
			} } });
	});
	it('ignores other frames, origins, sessions and malformed completions', () => {
		const parse = (message: Parameters<typeof dshCompletionNotification>[0]) =>
			dshCompletionNotification(message, 'https://app.test', frame, 'chat-a', 'native-a');
		expect(parse({ ...event(), origin: 'https://elsewhere.test' })).toBeNull();
		expect(parse({ ...event(), source: {} as Window })).toBeNull();
		for (const patch of [{ sessionId: 'native-b' }, { turn: 0 }, { turn: 1.5 }, { reason: 'unknown' }, { body: null }]) {
			expect(parse({ ...event(), data: { ...payload, ...patch } })).toBeNull();
		}
		expect(dshCompletionNotification(event(), 'https://app.test', frame, 'chat-a', null)).toBeNull();
	});
});

describe('resident runtime recovery', () => {
	it('restores immediately while release metadata is delayed', async () => {
		const restore = vi.fn();
		let resolve!: (value: { dsh_wire_version: string }) => void;
		const check = new Promise<{ dsh_wire_version: string }>((done) => { resolve = done; });
		const pending = recoverDshRuntimeConnection(true, restore, () => check);
		expect(restore).toHaveBeenCalledOnce();
		resolve({ dsh_wire_version: 'rc1' });
		await expect(pending).resolves.toEqual({ dsh_wire_version: 'rc1' });
		expect(restore).toHaveBeenCalledOnce();
	});
	it('keeps recovery available when version lookup fails', async () => {
		const restore = vi.fn();
		await expect(recoverDshRuntimeConnection(true, restore, async () => { throw new Error('offline'); }))
			.resolves.toBeNull();
		expect(restore).toHaveBeenCalledOnce();
	});
	it('does not resume a wire already proven incompatible', async () => {
		const restore = vi.fn();
		await recoverDshRuntimeConnection(false, restore, async () => ({ dsh_wire_version: 'future' }));
		expect(restore).not.toHaveBeenCalled();
	});
});

describe('draft workspace selection', () => {
  it('retains the existing model directory scope only when both metadata fields are present', () => {
    const workspace = { projectId: null, root: '/workspace', locked: false, chatId: 'chat-a', sessionId: 'session-a', chatPath: '/', folders: [] };
    expect(parseDshWorkspaceBinding({ ...workspace, modelDirectoryCacheKey: 'owner-a', modelDirectoryRevision: 'revision-a' }))
      .toMatchObject({ modelDirectoryCacheKey: 'owner-a', modelDirectoryRevision: 'revision-a' });
    expect(parseDshWorkspaceBinding({ ...workspace, modelDirectoryCacheKey: 'owner-a' })).toEqual(workspace);
    expect(parseDshWorkspaceBinding({ ...workspace, modelDirectoryCacheKey: 'owner-a', modelDirectoryRevision: 42 })).toEqual(workspace);
  });
	const binding = (folderId: string | null): DshWorkspaceBinding => ({
		chatId: 'draft-a', sessionId: `native-${folderId ?? 'default'}`, root: `/${folderId ?? 'default'}`,
		chatPath: '/', locked: false, projectId: null, folderId, folders: []
	});
	function bench() {
		let current: DshDraftWorkspaceTarget | null = { chatId: 'draft-a', modelId: 'chosen-model', folderId: null, projectId: null };
		const requests: Array<{ folderId: string | null; signal: AbortSignal; resolve: (binding: DshWorkspaceBinding) => void; reject: (error: Error) => void }> = [];
		const bind = vi.fn((target: DshDraftWorkspaceTarget, selection: { folderId: string | null }, signal: AbortSignal) => {
			expect(target.chatId).toBe('draft-a');
			expect(target.modelId).toBe('chosen-model');
			return new Promise<DshWorkspaceBinding>((resolve, reject) => requests.push({ ...selection, signal, resolve, reject }));
		});
		const bound = vi.fn((next: DshWorkspaceBinding) => { current = { ...current!, folderId: next.folderId ?? null, projectId: next.projectId }; });
		const failed = vi.fn();
		const selection = new DshDraftWorkspaceSelection({ current: () => current, bind, bound, failed });
		return { selection, requests, bind, bound, failed, admit: () => { current = null; selection.reset(); } };
	}
	it('does not request the active folder or repeat the same in-flight selection', async () => {
		const b = bench();
		await b.selection.select({ folderId: null, projectId: null });
		expect(b.bind).not.toHaveBeenCalled();
		const settled = b.selection.select({ folderId: 'folder-a', projectId: null });
		await vi.waitFor(() => { expect(b.requests).toHaveLength(1); });
		void b.selection.select({ folderId: 'folder-a', projectId: null });
		b.requests[0].resolve(binding('folder-a'));
		await settled;
		await b.selection.select({ folderId: 'folder-a', projectId: null });
		expect(b.bind).toHaveBeenCalledOnce();
		expect(b.bound).toHaveBeenCalledOnce();
		expect(b.bound).toHaveBeenCalledWith(binding('folder-a'));
	});
	it('serializes rapid selections and applies only the latest, including a return to the original folder', async () => {
		const b = bench();
		const settled = b.selection.select({ folderId: 'folder-a', projectId: null });
		await vi.waitFor(() => { expect(b.requests).toHaveLength(1); });
		void b.selection.select({ folderId: 'folder-b', projectId: null });
		void b.selection.select({ folderId: null, projectId: null });
		expect(b.requests).toHaveLength(1);
		b.requests[0].resolve(binding('folder-a'));
		await vi.waitFor(() => { expect(b.requests).toHaveLength(2); });
		expect(b.requests.map(request => request.folderId)).toEqual(['folder-a', null]);
		expect(b.requests[0].signal.aborted).toBe(false);
		expect(b.bound).not.toHaveBeenCalled();
		b.requests[1].resolve(binding(null));
		await settled;
		expect(b.bound).toHaveBeenCalledOnce();
		expect(b.bound).toHaveBeenCalledWith(binding(null));
	});
	it('retires late workspace responses after the first prompt and ignores history selection', async () => {
		const b = bench();
		const settled = b.selection.select({ folderId: 'folder-a', projectId: null });
		await vi.waitFor(() => { expect(b.requests).toHaveLength(1); });
		b.admit();
		expect(b.requests[0].signal.aborted).toBe(true);
		b.requests[0].resolve(binding('folder-a'));
		await settled;
		await b.selection.select({ folderId: 'folder-b', projectId: null });
		expect(b.bind).toHaveBeenCalledOnce();
		expect(b.bound).not.toHaveBeenCalled();
		expect(b.failed).not.toHaveBeenCalled();
	});
	it('keeps the draft after a failed bind and allows a retry', async () => {
		const b = bench();
		const first = b.selection.select({ folderId: 'folder-a', projectId: null });
		await vi.waitFor(() => { expect(b.requests).toHaveLength(1); });
		b.requests[0].reject(new Error('Unavailable'));
		await first;
		expect(b.failed).toHaveBeenCalledOnce();
		const retry = b.selection.select({ folderId: 'folder-a', projectId: null });
		await vi.waitFor(() => { expect(b.requests).toHaveLength(2); });
		b.requests[1].resolve(binding('folder-a'));
		await retry;
		expect(b.bound).toHaveBeenCalledOnce();
		expect(b.bound).toHaveBeenCalledWith(binding('folder-a'));
	});
	it('does not lose a different folder queued immediately after the current folder', async () => {
		const b = bench();
		void b.selection.select({ folderId: null, projectId: null });
		const settled = b.selection.select({ folderId: 'folder-a', projectId: null });
		await vi.waitFor(() => { expect(b.requests).toHaveLength(1); });
		expect(b.requests[0].folderId).toBe('folder-a');
		b.requests[0].resolve(binding('folder-a'));
		await settled;
		expect(b.bind).toHaveBeenCalledOnce();
		expect(b.bound).toHaveBeenCalledWith(binding('folder-a'));
	});
});

it('builds one complete preference payload for live and inspection frames', () => {
	const payload = createDshPreferencesMessage('dark', {
		textScale: 1.3, highContrastMode: true, widescreenMode: false, chatWidth: 'wide',
		ctrlEnterToSend: true, largeTextAsFile: true, pastedTextCharacterLimit: 1500,
		busyEnterBehavior: 'steer', transcriptView: 'compact', wrapCodeBlocks: true,
		collapseCodeBlocks: true, renderCodeBlocks: true, expandDetails: true,
		renderMarkdownInPreviews: false,
		pinnedModels: ['a'], modelOrder: ['b']
	}, '/bg.png', 'zh-CN');
	expect(payload).toEqual({
		type: 'wangh:dsh:preferences', locale: 'zh', theme: 'dark', textScale: 1.25,
		'dsh-context': contextDefaults,
		highContrastMode: true, widescreenMode: false, chatWidth: 'wide',
		ctrlEnterToSend: true, largeTextAsFile: true, pastedTextCharacterLimit: 1024,
		busyEnterBehavior: 'steer', transcriptView: 'compact', wrapCodeBlocks: true,
		collapseCodeBlocks: true, renderCodeBlocks: true, expandDetails: true,
		renderMarkdownInPreviews: false,
		pinnedModels: ['a'], modelOrder: ['b'], backgroundImageUrl: '/bg.png'
	});
});

it('defaults work details to compact and reads the legacy normal mode as standard', () => {
	expect(normalizeTranscriptView(undefined)).toBe('compact');
	expect(normalizeTranscriptView('normal')).toBe('standard');
	expect(normalizeTranscriptView('detailed')).toBe('detailed');
	expect(normalizeTranscriptView('verbose')).toBe('compact');
});

it('uses the same defaults and legacy width fallback for every frame', () => {
	expect(createDshPreferencesMessage('system', {}, '', 'en-GB')).toEqual({
		type: 'wangh:dsh:preferences', locale: 'en', theme: 'system', textScale: 1,
		'dsh-context': contextDefaults,
		highContrastMode: false, widescreenMode: false, chatWidth: 'standard',
		ctrlEnterToSend: false, largeTextAsFile: true, pastedTextCharacterLimit: 512,
		busyEnterBehavior: 'queue', transcriptView: 'compact', wrapCodeBlocks: false,
		collapseCodeBlocks: false, renderCodeBlocks: false, expandDetails: false,
		renderMarkdownInPreviews: true,
		pinnedModels: [], modelOrder: [], backgroundImageUrl: ''
	});
	expect(createDshPreferencesMessage('light', { widescreenMode: true }, '', 'en').chatWidth).toBe('full');
	expect(createDshPreferencesMessage('light', { widescreenMode: true, chatWidth: 'wide' }, '', 'en').chatWidth).toBe('wide');
});

it('opens folder creation only from the currently bound same-origin frame', () => {
	const frame = {} as Window;
	const event = {
		origin: 'https://example.test', source: frame,
		data: { type: DSH_CREATE_FOLDER_MESSAGE, chatId: 'draft-a', sessionId: 'session-a' }
	};
	const accepts = (message: typeof event) => isDshCreateFolderMessage(
		message, event.origin, frame, 'draft-a', 'session-a'
	);
	expect(accepts(event)).toBe(true);
	expect(accepts({ ...event, origin: 'https://other.test' })).toBe(false);
	expect(accepts({ ...event, source: {} as Window })).toBe(false);
	expect(accepts({ ...event, data: { ...event.data, chatId: 'other-draft' } })).toBe(false);
	expect(accepts({ ...event, data: { ...event.data, sessionId: 'previous-session' } })).toBe(false);
	expect(isDshCreateFolderMessage(event, event.origin, null, 'draft-a', 'session-a')).toBe(false);
	expect(isDshCreateFolderMessage(event, event.origin, frame, 'draft-a', null)).toBe(false);
});

it('accepts initialization failures only from the same-origin conversation frame', () => {
	const frame = {} as Window;
	const event = {
		origin: 'https://example.test', source: frame,
		data: { type: DSH_RUNTIME_STATE_MESSAGE, sessionId: 'session-a', ready: false, error: 'Workspace unavailable' }
	};
	expect(dshRuntimeStateMessage(event, event.origin, frame)).toEqual({
		sessionId: 'session-a', ready: false, error: 'Workspace unavailable'
	});
	expect(dshRuntimeStateMessage({ ...event, origin: 'https://other.test' }, event.origin, frame)).toBeNull();
	expect(dshRuntimeStateMessage({ ...event, source: {} as Window }, event.origin, frame)).toBeNull();
	expect(dshRuntimeStateMessage({ ...event, data: { ...event.data, sessionId: '' } }, event.origin, frame)).toBeNull();
	expect(dshRuntimeStateMessage({ ...event, data: { ...event.data, error: undefined } }, event.origin, frame)).toBeNull();
	expect(dshRuntimeStateMessage({ ...event, data: { ...event.data, ready: true } }, event.origin, frame)).toEqual({
		sessionId: 'session-a', ready: true
	});
});

it('accepts resident carrier failure only with its current chat/root and a bounded mode value', () => {
	const frame = {} as Window;
	const event = { origin: 'https://example.test', source: frame, data: {
		type: DSH_RUNTIME_STATE_MESSAGE, sessionId: 'session-a', ready: false,
		error: 'connection-connecting', recoverable: true, chatId: 'draft-a',
		workspaceRoot: '/workspace/native', agentPreset: 'research-mode'
	} };
	expect(dshRuntimeStateMessage(event, event.origin, frame)).toEqual({
		sessionId: 'session-a', ready: false, error: 'connection-connecting', recoverable: true,
		chatId: 'draft-a', workspaceRoot: '/workspace/native', agentPreset: 'research-mode'
	});
	for (const invalid of [{ chatId: '' }, { workspaceRoot: '' }, { agentPreset: {} }, { ready: true }]) {
		expect(dshRuntimeStateMessage({ ...event, data: { ...event.data, ...invalid } }, event.origin, frame)).toBeNull();
	}
});

it('retains validated native image quality and ratio in runtime state', () => {
	const frame = {} as Window;
	const event = { origin: 'https://example.test', source: frame, data: {
		type: DSH_RUNTIME_STATE_MESSAGE, sessionId: 'session-a', ready: true,
		imageGeneration: { resolution: '4K', aspectRatio: '16:9' }
	} };
	expect(dshRuntimeStateMessage(event, event.origin, frame)?.imageGeneration).toEqual(event.data.imageGeneration);
	for (const imageGeneration of [null, { resolution: '8K', aspectRatio: 'auto' },
		{ resolution: '2K', aspectRatio: {} }]) {
		expect(dshRuntimeStateMessage({ ...event, data: { ...event.data, imageGeneration } }, event.origin, frame)).toBeNull();
	}
});

it('accepts branch navigation only from the active same-origin conversation', () => {
	const frame = {} as Window;
	const event = {
		origin: 'http://candidate.test', source: frame,
		data: { type: DSH_CHAT_FORKED_MESSAGE, sessionId: 'source', chatId: 'session-child' }
	};
	expect(dshChatForkedMessage(event, event.origin, frame, 'source')).toBe('session-child');
	expect(dshChatForkedMessage(event, event.origin, frame, 'other')).toBeNull();
	expect(dshChatForkedMessage({ ...event, source: {} as Window }, event.origin, frame, 'source')).toBeNull();
	expect(dshChatForkedMessage({ ...event, origin: 'http://other.test' }, event.origin, frame, 'source')).toBeNull();
	expect(dshChatForkedMessage({ ...event, data: { ...event.data, chatId: '../outside' } }, event.origin, frame, 'source')).toBeNull();
});

describe('dshSurfaceView', () => {
	const ready: DshSurfaceViewState = {
		navigationPending: false,
		phase: 'ready',
		errorAction: 'retry',
		workspaceRebinding: false,
		chatId: 'chat-a',
		boundChatId: 'chat-a',
		frameSessionId: 'session-a',
		rebindSessionId: ''
	};
	const shown = { hidden: false, inert: false, error: false };

	it('keeps the bound conversation visible and usable while the host reconnects it', () => {
		expect(dshSurfaceView(ready)).toEqual(shown);
		// Idle wake-up: workspace refetch, then the same Session's rebind ACK.
		expect(dshSurfaceView({ ...ready, phase: 'loading' })).toEqual(shown);
		expect(dshSurfaceView({ ...ready, phase: 'loading', rebindSessionId: 'session-a' })).toEqual(shown);
		// A retryable failure stays behind the frame while recovery retries it.
		expect(dshSurfaceView({ ...ready, phase: 'error' })).toEqual(shown);
	});

	it('covers the frame when it shows no usable conversation', () => {
		const covered = { hidden: true, inert: true, error: false };
		expect(dshSurfaceView({ ...ready, phase: 'starting', boundChatId: '', frameSessionId: null })).toEqual(covered);
		expect(dshSurfaceView({ ...ready, phase: 'loading', boundChatId: '', frameSessionId: null })).toEqual(covered);
		expect(dshSurfaceView({ ...ready, phase: 'loading', chatId: 'chat-b' })).toEqual(covered);
		expect(dshSurfaceView({ ...ready, chatId: 'chat-b' })).toEqual(covered);
		expect(dshSurfaceView({ ...ready, phase: 'loading', navigationPending: true })).toEqual(covered);
		expect(dshSurfaceView({ ...ready, phase: 'loading', rebindSessionId: 'fork' })).toEqual(covered);
	});

	it('keeps an edit replacement on screen without input until it renders', () => {
		expect(dshSurfaceView({ ...ready, phase: 'loading', workspaceRebinding: true, rebindSessionId: 'edited' }))
			.toEqual({ hidden: false, inert: true, error: false });
	});

	it('shows the error panel only for fatal errors or a frame without the bound chat', () => {
		const failed = { hidden: false, inert: false, error: true };
		expect(dshSurfaceView({ ...ready, phase: 'error', errorAction: 'signin' })).toEqual(failed);
		expect(dshSurfaceView({ ...ready, phase: 'error', errorAction: 'refresh' })).toEqual(failed);
		expect(dshSurfaceView({ ...ready, phase: 'error', boundChatId: '', frameSessionId: null })).toEqual(failed);
		expect(dshSurfaceView({ ...ready, phase: 'error', chatId: 'chat-b' })).toEqual(failed);
	});
});

describe('resolveDshSurfaceLocation', () => {
	it('seeds the first chat document with the host model and locale', () => {
		expect(
			resolveDshSurfaceLocation(null, {
				apiBaseUrl: '/api/v1',
				chatId: 'draft/a?',
				modelId: 'openai/gpt 5',
				projectId: 42,
				locale: 'zh-CN'
			})
		).toEqual({
			chatId: 'draft/a?',
			locale: 'zh',
			url: '/api/v1/wanglab/dsh/chats/draft%2Fa%3F/?locale=zh&model=openai%2Fgpt%205&projectId=42'
		});
	});

	it('keeps one runtime document when DSH echoes a model selection to the host', () => {
		const initial = resolveDshSurfaceLocation(null, {
			apiBaseUrl: '/api/v1',
			chatId: 'chat-a',
			modelId: 'gpt-5',
			locale: 'en'
		});
		const unchanged = resolveDshSurfaceLocation(initial, {
			apiBaseUrl: '/api/v1',
			chatId: 'chat-a',
			modelId: 'claude-sonnet-4',
			locale: 'en-US'
		});

		expect(unchanged).toBe(initial);
		expect(unchanged.url).toContain('model=gpt-5');
		expect(unchanged.url).toContain('locale=en');
	});

	it('retargets chats without replacing the resident iframe document', () => {
		const initial = resolveDshSurfaceLocation(null, {
			apiBaseUrl: '/api/v1',
			chatId: 'chat-a',
			modelId: 'gpt-5',
			projectId: 1,
			locale: 'en'
		});
		const rebound = resolveDshSurfaceLocation(initial, {
			apiBaseUrl: '/api/v1',
			chatId: 'chat-b',
			modelId: 'claude-sonnet-4',
			projectId: 2,
			locale: 'en-US'
		});

		expect(rebound).toEqual({ ...initial, chatId: 'chat-b' });
		expect(rebound.url).toBe(initial.url);
	});

	it('preserves the resident document when the embedding language changes', () => {
		const initial = resolveDshSurfaceLocation(null, {
			apiBaseUrl: '/api/v1',
			chatId: 'chat-a',
			modelId: 'gpt-5',
			locale: 'en'
		});
		const localized = resolveDshSurfaceLocation(initial, {
			apiBaseUrl: '/api/v1',
			chatId: 'chat-a',
			modelId: 'claude-sonnet-4',
			locale: 'zh-CN'
		});

		expect(localized).not.toBe(initial);
		expect(localized).toEqual({
			chatId: 'chat-a',
			locale: 'zh',
			url: initial.url
		});
	});

	it('updates the target and locale without reloading the resident document', () => {
		const initial = resolveDshSurfaceLocation(null, {
			apiBaseUrl: '/api/v1',
			chatId: 'chat-a',
			modelId: 'gpt-5',
			locale: 'en'
		});
		const next = resolveDshSurfaceLocation(initial, {
			apiBaseUrl: '/api/v1',
			chatId: 'chat-b',
			modelId: 'claude-sonnet-4',
			locale: 'zh'
		});

		expect(next).not.toBe(initial);
		expect(next).toEqual({
			chatId: 'chat-b',
			locale: 'zh',
			url: initial.url
		});
	});
	it('bootstraps a forced replacement with the current target and language', () => {
		const fresh = resolveDshSurfaceLocation(null, {
			apiBaseUrl: '/api/v1',
			chatId: 'chat-b',
			modelId: 'claude-sonnet-4',
			locale: 'zh-CN'
		});
		expect(fresh.url).toBe('/api/v1/wanglab/dsh/chats/chat-b/?locale=zh&model=claude-sonnet-4');
		expect(fresh.locale).toBe('zh');
	});

});

describe('isDshReadyMessage', () => {
	it('accepts only the native same-origin ready signal from the active frame', () => {
		const frameWindow = {} as Window;
		expect(
			isDshReadyMessage(
				{ origin: 'http://candidate.test', source: frameWindow, data: { type: DSH_READY_MESSAGE } },
				'http://candidate.test',
				frameWindow
			)
		).toBe(true);
	});

	it('rejects load-like, cross-origin, and stale-frame messages', () => {
		const activeFrame = {} as Window;
		const staleFrame = {} as Window;
		const base = { origin: 'http://candidate.test', data: { type: DSH_READY_MESSAGE } };
		expect(
			isDshReadyMessage({ ...base, source: activeFrame }, 'http://other.test', activeFrame)
		).toBe(false);
		expect(
			isDshReadyMessage({ ...base, source: staleFrame }, 'http://candidate.test', activeFrame)
		).toBe(false);
		expect(
			isDshReadyMessage(
				{ origin: 'http://candidate.test', source: activeFrame, data: { type: 'load' } },
				'http://candidate.test',
				activeFrame
			)
		).toBe(false);
	});
});

describe('embedded chat metadata', () => {
	it('accepts a selected model only from the active frame', () => {
		const frame = {} as Window;
		const event = {
			origin: 'http://candidate.test',
			source: frame,
			data: { type: DSH_MODEL_SELECTED_MESSAGE, sessionId: 'current', modelId: 'claude-sonnet-4' }
		};
		expect(dshModelSelectedMessage(event, event.origin, frame, 'current')).toBe('claude-sonnet-4');
		expect(dshModelSelectedMessage(event, event.origin, {} as Window, 'current')).toBeNull();
		expect(dshModelSelectedMessage(event, event.origin, frame, 'previous')).toBeNull();
		expect(dshModelSelectedMessage(event, event.origin, frame, null)).toBeNull();
	});

	it('validates the workspace binding used for a hot chat rebind', () => {
		const binding = {
			projectId: null,
			folderId: 'folder-a',
			root: '/workspace/user-a',
			locked: false,
			chatId: 'draft-1234567890abcdef1234567890abcdef',
			sessionId: 'session-a',
			chatPath: '/',
			folders: [{ id: 'folder-a', name: 'Project', parentId: null, projectId: null }]
		};
		expect(parseDshWorkspaceBinding(binding)).toEqual(binding);
		expect(parseDshWorkspaceBinding({ ...binding, root: '../outside' })).toBeNull();
		expect(parseDshWorkspaceBinding({ ...binding, folderId: 42 })).toBeNull();
		expect(parseDshWorkspaceBinding({ ...binding, folders: [] })).not.toBeNull();
		expect(
			parseDshWorkspaceBinding({
				...binding,
				folders: [{ id: 'foreign', name: 'Bad', parentId: 3, projectId: 1 }]
			})
		).toBeNull();
	});
});

describe('PPTX preview bridge', () => {
	const origin = 'http://candidate.test';
	const frameWindow = {} as Window;
	const validData = () => ({
		type: DSH_PPTX_PREVIEW_REQUEST_MESSAGE,
		requestId: 'pptx:request-1',
		sessionId: 'session-a',
		workspaceRoot: '/workspace/project-a',
		path: '/workspace/project-a/slides/demo.pptx',
		buffer: new Uint8Array([1, 2, 3]).buffer
	});

	it('accepts a bounded workspace-scoped request from the active same-origin frame', () => {
		const request = dshPptxPreviewRequest(
			{ origin, source: frameWindow, data: validData() },
			origin,
			frameWindow
		);

		expect(request).toMatchObject({
			requestId: 'pptx:request-1',
			sessionId: 'session-a',
			path: '/workspace/project-a/slides/demo.pptx'
		});
		expect(request?.buffer.byteLength).toBe(3);
		expect(
			dshPptxPreviewRequest(
				{ origin, source: frameWindow, data: validData() },
				origin,
				frameWindow,
				{ sessionId: 'session-a', workspaceRoot: '/workspace/project-a' }
			)
		).not.toBeNull();
	});

	it('binds the request to the ready session and workspace identity', () => {
		const data = validData();
		expect(
			dshPptxPreviewRequest({ origin, source: frameWindow, data }, origin, frameWindow, {
				sessionId: 'session-b',
				workspaceRoot: '/workspace/project-a'
			})
		).toBeNull();
		expect(
			dshPptxPreviewRequest({ origin, source: frameWindow, data }, origin, frameWindow, {
				sessionId: 'session-a',
				workspaceRoot: '/workspace/project-b'
			})
		).toBeNull();
	});

	it('accepts only a valid same-frame Workspace identity update', () => {
		const data = {
			type: 'wangh:dsh:workspace-bound',
			sessionId: 'session-b',
			workspaceRoot: '/workspace/project-b',
			folderId: 'folder-b'
		};
		expect(
			dshWorkspaceBindingMessage({ origin, source: frameWindow, data }, origin, frameWindow)
		).toEqual({
			sessionId: 'session-b',
			workspaceRoot: '/workspace/project-b',
			folderId: 'folder-b'
		});
		expect(
			dshWorkspaceBindingMessage({ origin, source: {} as Window, data }, origin, frameWindow)
		).toBeNull();
		expect(
			dshWorkspaceBindingMessage(
				{ origin, source: frameWindow, data: { ...data, workspaceRoot: '../outside' } },
				origin,
				frameWindow
			)
		).toBeNull();
	});

	it('rejects forged sources, invalid sessions, and paths outside the declared workspace', () => {
		const request = validData();
		expect(
			dshPptxPreviewRequest(
				{ origin: 'http://other.test', source: frameWindow, data: request },
				origin,
				frameWindow
			)
		).toBeNull();
		expect(
			dshPptxPreviewRequest({ origin, source: {} as Window, data: request }, origin, frameWindow)
		).toBeNull();
		expect(
			dshPptxPreviewRequest(
				{ origin, source: frameWindow, data: { ...request, sessionId: '../session' } },
				origin,
				frameWindow
			)
		).toBeNull();
		expect(
			dshPptxPreviewRequest(
				{
					origin,
					source: frameWindow,
					data: { ...request, path: '/workspace/project-b/demo.pptx' }
				},
				origin,
				frameWindow
			)
		).toBeNull();
		expect(
			dshPptxPreviewRequest(
				{
					origin,
					source: frameWindow,
					data: { ...request, path: '/workspace/project-a/../secret.pptx' }
				},
				origin,
				frameWindow
			)
		).toBeNull();
	});

	it('rejects non-PPTX and oversized payloads before importing the renderer', () => {
		const request = validData();
		expect(
			dshPptxPreviewRequest(
				{
					origin,
					source: frameWindow,
					data: { ...request, path: '/workspace/project-a/demo.pdf' }
				},
				origin,
				frameWindow
			)
		).toBeNull();
		expect(
			dshPptxPreviewRequest(
				{
					origin,
					source: frameWindow,
					data: { ...request, buffer: new ArrayBuffer(50 * 1024 * 1024 + 1) }
				},
				origin,
				frameWindow
			)
		).toBeNull();
	});

	it('returns only validated PNG slide results and contains renderer failures', async () => {
		const request = dshPptxPreviewRequest(
			{ origin, source: frameWindow, data: validData() },
			origin,
			frameWindow
		)!;
		const success = await renderDshPptxPreview(request, async () => ({
			images: ['data:image/png;base64,c2xpZGU='],
			width: 960,
			height: 540
		}));
		expect(success).toEqual({
			type: DSH_PPTX_PREVIEW_RESULT_MESSAGE,
			requestId: request.requestId,
			sessionId: request.sessionId,
			path: request.path,
			ok: true,
			slides: ['data:image/png;base64,c2xpZGU='],
			width: 960,
			height: 540
		});

		await expect(
			renderDshPptxPreview(request, async () => {
				throw new Error('zip parse detail must not cross the frame boundary');
			})
		).resolves.toEqual({
			type: DSH_PPTX_PREVIEW_RESULT_MESSAGE,
			requestId: request.requestId,
			sessionId: request.sessionId,
			path: request.path,
			ok: false,
			code: 'render-failed'
		});
	});
});

describe('cached Office preview bridge', () => {
	it.each([
		{ extension: 'pptx', type: DSH_PPTX_PREVIEW_REQUEST_MESSAGE, parse: dshPptxPreviewRequest },
		{ extension: 'docx', type: DSH_DOCX_PREVIEW_REQUEST_MESSAGE, parse: dshDocxPreviewRequest }
	])('previews cached $extension bytes while retaining session and filename checks', ({ extension, type, parse }) => {
		const origin = 'http://wanglab.test';
		const frame = {} as Window;
		const expected = { sessionId: 'session-a', workspaceRoot: '/workspace/project-a' };
		const data = {
			type, requestId: 'preview-1', ...expected,
			attachmentId: 'attachment-1', path: `draft.${extension}`,
			buffer: new Uint8Array([1, 2, 3]).buffer
		};
		expect(parse({ origin, source: frame, data }, origin, frame, expected))
			.toMatchObject({ attachmentId: 'attachment-1', path: `draft.${extension}` });
		for (const change of [
			{ sessionId: 'session-b' }, { workspaceRoot: '/workspace/project-b' },
			{ path: `../draft.${extension}` }, { attachmentId: undefined }
		]) {
			expect(parse({ origin, source: frame, data: { ...data, ...change } }, origin, frame, expected))
				.toBeNull();
		}
	});
});

describe('DOCX preview bridge', () => {
	const origin = 'http://candidate.test';
	const frameWindow = {} as Window;
	const validData = () => ({
		type: DSH_DOCX_PREVIEW_REQUEST_MESSAGE,
		requestId: 'docx:request-1',
		sessionId: 'session-a',
		workspaceRoot: '/workspace/project-a',
		path: '/workspace/project-a/docs/brief.docx',
		buffer: new Uint8Array([1, 2, 3]).buffer
	});

	it('accepts only the active workspace-scoped DOCX request', () => {
		const request = dshDocxPreviewRequest(
			{ origin, source: frameWindow, data: validData() },
			origin,
			frameWindow,
			{ sessionId: 'session-a', workspaceRoot: '/workspace/project-a' }
		);
		expect(request).toMatchObject({
			requestId: 'docx:request-1',
			sessionId: 'session-a',
			path: '/workspace/project-a/docs/brief.docx'
		});
		expect(request?.buffer.byteLength).toBe(3);
		expect(
			dshDocxPreviewRequest(
				{ origin, source: frameWindow, data: validData() },
				origin,
				frameWindow,
				{ sessionId: 'session-b', workspaceRoot: '/workspace/project-a' }
			)
		).toBeNull();
		expect(
			dshDocxPreviewRequest(
				{
					origin,
					source: frameWindow,
					data: { ...validData(), path: '/workspace/project-b/brief.docx' }
				},
				origin,
				frameWindow
			)
		).toBeNull();
	});

	it('returns rendered HTML and contains converter failures', async () => {
		const request = dshDocxPreviewRequest(
			{ origin, source: frameWindow, data: validData() },
			origin,
			frameWindow
		)!;
		await expect(renderDshDocxPreview(request, async () => ({ html: '<h1>Brief</h1>', images: [] }))).resolves.toEqual({
			type: DSH_DOCX_PREVIEW_RESULT_MESSAGE,
			requestId: request.requestId,
			sessionId: request.sessionId,
			path: request.path,
			ok: true,
			html: '<h1>Brief</h1>',
			images: []
		});
		await expect(
			renderDshDocxPreview(request, async () => {
				throw new Error('broken archive');
			})
		).resolves.toEqual({
			type: DSH_DOCX_PREVIEW_RESULT_MESSAGE,
			requestId: request.requestId,
			sessionId: request.sessionId,
			path: request.path,
			ok: false,
			code: 'render-failed'
		});
	});
});
