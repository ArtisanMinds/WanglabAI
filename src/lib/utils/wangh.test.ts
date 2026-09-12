import { describe, expect, it } from 'vitest';

import {
	hasHarnessConversationStarted,
	isDshBoundChat,
	normalizeDshAgentPreset,
	resolveNewChatAgentPreset,
	resolveNewChatModelSelection,
	shouldReuseBlankDshDraft,
	WANGH_PROJECT_FOLDER_KEY,
	wanghFolderIdFromFolder,
	wanghProjectIdFromFolder
} from './wangh';

describe('wanghProjectIdFromFolder', () => {
	it('maps only WangH-marked folders', () => {
		expect(wanghProjectIdFromFolder({ meta: { [WANGH_PROJECT_FOLDER_KEY]: 42 } })).toBe(42);
		expect(
			wanghProjectIdFromFolder({
				meta: { workspace_project_id: 42, workspace_root: '/home/user/workspace/.projects/42/src' }
			})
		).toBe(42);
		expect(wanghProjectIdFromFolder({ meta: { [WANGH_PROJECT_FOLDER_KEY]: '42' } })).toBe(42);
		expect(wanghProjectIdFromFolder({ meta: {} })).toBeNull();
		expect(wanghProjectIdFromFolder({ meta: { [WANGH_PROJECT_FOLDER_KEY]: 0 } })).toBeNull();
	});
});

describe('wanghFolderIdFromFolder', () => {
	it('accepts every native OpenWebUI folder', () => {
		expect(
			wanghFolderIdFromFolder({ id: 'folder-1', meta: { [WANGH_PROJECT_FOLDER_KEY]: 42 } })
		).toBe('folder-1');
		expect(wanghFolderIdFromFolder({ id: 'folder-2', meta: {} })).toBe('folder-2');
		expect(
			wanghFolderIdFromFolder({ id: 42, meta: { [WANGH_PROJECT_FOLDER_KEY]: 42 } })
		).toBeNull();
	});
});

describe('normalizeDshAgentPreset', () => {
	it('uses only the DSH presets shipped by WanglabAI', () => {
		expect(normalizeDshAgentPreset('standard')).toBe('standard');
		expect(normalizeDshAgentPreset(' STANDARD ')).toBe('standard');
		expect(normalizeDshAgentPreset('minimal')).toBe('minimal');
		expect(() => normalizeDshAgentPreset('creator')).toThrow('Unsupported DSH agent preset');
		expect(() => normalizeDshAgentPreset('creation')).toThrow('Unsupported DSH agent preset');
		expect(() => normalizeDshAgentPreset('cordis')).toThrow('Unsupported DSH agent preset');
		expect(() => normalizeDshAgentPreset('legacy-profile')).toThrow('Unsupported DSH agent preset');
	});
});

describe('resolveNewChatAgentPreset', () => {
	it('uses one explicit project default or standard', () => {
		expect(resolveNewChatAgentPreset('standard')).toBe('standard');
		expect(resolveNewChatAgentPreset(undefined)).toBe('standard');
		expect(() => resolveNewChatAgentPreset('unsupported')).toThrow('Unsupported DSH agent preset');
	});
});

describe('hasHarnessConversationStarted', () => {
	it('keeps an empty DSH session switchable', () => {
		expect(hasHarnessConversationStarted({ messages: {}, currentId: null })).toBe(false);
	});

	it('locks the preset once local history depends on its tool composition', () => {
		expect(
			hasHarnessConversationStarted({
				messages: { one: { id: 'one', role: 'user', content: 'hello' } },
				currentId: 'one'
			})
		).toBe(true);
	});
});

describe('shouldReuseBlankDshDraft', () => {
	it('reuses only an unmaterialized empty DSH draft', () => {
		const blank = { messages: {}, currentId: null };
		const started = {
			messages: { one: { id: 'one', role: 'user', content: 'hello' } },
			currentId: 'one'
		};
		const nonConversationMessage = {
			messages: { one: { id: 'one', role: 'tool', content: 'result' } },
			currentId: null
		};

		expect(shouldReuseBlankDshDraft(true, '', 'draft-current', blank)).toBe(true);
		expect(shouldReuseBlankDshDraft(true, 'chat-1', 'draft-current', blank)).toBe(false);
		expect(shouldReuseBlankDshDraft(true, '', '', blank)).toBe(false);
		expect(shouldReuseBlankDshDraft(true, '', 'draft-current', started)).toBe(false);
		expect(shouldReuseBlankDshDraft(true, '', 'draft-current', nonConversationMessage)).toBe(false);
		expect(shouldReuseBlankDshDraft(false, '', 'draft-current', blank)).toBe(false);
	});
});

describe('isDshBoundChat', () => {
	it('does not treat a drawing mode preset alone as a DSH binding', () => {
		expect(isDshBoundChat({ agentPreset: 'creator' })).toBe(false);
		expect(isDshBoundChat({ agentPreset: 'minimal' })).toBe(false);
	});

	it('keeps explicit and durable DSH bindings authoritative', () => {
		expect(isDshBoundChat({ wangh_surface: 'dsh' })).toBe(true);
		expect(isDshBoundChat({ wanghSurface: 'dsh' })).toBe(true);
		expect(isDshBoundChat({ harness_session_id: 'session-1' })).toBe(true);
		expect(isDshBoundChat({ dsh_session_id: 'session-1' })).toBe(true);
	});
});

describe('resolveNewChatModelSelection', () => {
	it('preserves the intended model until detached model discovery completes', () => {
		expect(resolveNewChatModelSelection(['gemini-2.5-pro'], [], ['fallback'])).toEqual([
			'gemini-2.5-pro'
		]);
		expect(
			resolveNewChatModelSelection(
				['gemini-2.5-pro'],
				[
					{ id: 'gemini-2.5-pro', urlIdx: 0, info: { id: 'gemini-2.5-pro' } },
					{ id: 'image-1', urlIdx: 0, info: { id: 'image-1', meta: { hidden: false } } }
				],
				['fallback']
			)
		).toEqual(['gemini-2.5-pro']);
	});

	it('falls back deterministically without selecting hidden or unavailable models', () => {
		expect(
			resolveNewChatModelSelection(
				['removed-model'],
				[
					{ id: 'hidden', urlIdx: 0, info: { id: 'hidden', meta: { hidden: true } } },
					{ id: 'drawing-model', urlIdx: 0, info: { id: 'drawing-model' } },
					{ id: 'chat-model', urlIdx: 0, info: { id: 'chat-model' } }
				],
				['chat-model']
			)
		).toEqual(['chat-model']);

		expect(
			resolveNewChatModelSelection(
				['removed-model'],
				[{ id: 'drawing-model', urlIdx: 0, info: { id: 'drawing-model' } }],
				['also-removed']
			)
		).toEqual(['drawing-model']);
	});

	const providerOnly = {
		id: 'gpt-4o-mini',
		urlIdx: 1,
		catalogModelId: 'gpt-4o-mini',
		info: { meta: { capabilities: { vision: true } } }
	};
	const managedMini = {
		id: 'ChatGPT 4o mini',
		urlIdx: 1,
		catalogModelId: 'gpt-4o-mini',
		info: { id: 'ChatGPT 4o mini', is_active: true }
	};
	const managedDefault = {
		id: 'ChatGPT 5.5',
		urlIdx: 2,
		catalogModelId: 'gpt-5.5',
		info: { id: 'ChatGPT 5.5', is_active: true }
	};

	it.each(['gpt-4o-mini', 'ChatGPT 4o mini'])(
		'resolves the saved preference %s to the managed model id',
		(preferred) => {
			expect(
				resolveNewChatModelSelection(
					[preferred],
					[providerOnly, managedDefault, managedMini],
					['ChatGPT 5.5']
				)
			).toEqual(['ChatGPT 4o mini']);
		}
	);

	it('resolves a native administrator default without selecting the provider-only row', () => {
		expect(
			resolveNewChatModelSelection(
				['retired-model'],
				[providerOnly, managedDefault, managedMini],
				['gpt-4o-mini']
			)
		).toEqual(['ChatGPT 4o mini']);
	});

	it('does not treat an unmanaged, disconnected, disabled, or hidden row as available', () => {
		const catalog = [
			providerOnly,
			{ id: 'unmanaged', urlIdx: 0, info: { id: 'different-model' } },
			{ id: 'retired', info: { id: 'retired', is_active: true } },
			{ id: 'disabled', urlIdx: 0, info: { id: 'disabled', is_active: false } },
			{ id: 'hidden', urlIdx: 0, info: { id: 'hidden', meta: { hidden: true } } },
			managedDefault
		];
		expect(
			resolveNewChatModelSelection(
				['gpt-4o-mini', 'unmanaged', 'retired', 'disabled', 'hidden'],
				catalog
			)
		).toEqual(['ChatGPT 5.5']);
	});

	it('does not preserve an unavailable preference after a nonempty catalog has loaded', () => {
		expect(resolveNewChatModelSelection(['gpt-4o-mini'], [providerOnly])).toEqual(['']);
		expect(
			resolveNewChatModelSelection(
				['ChatGPT 4o mini'],
				[{ ...managedMini, info: { ...managedMini.info, is_active: false } }],
				['ChatGPT 4o mini']
			)
		).toEqual(['']);
	});

	it('deduplicates a saved native id and its managed alias', () => {
		expect(
			resolveNewChatModelSelection(['gpt-4o-mini', 'ChatGPT 4o mini'], [providerOnly, managedMini])
		).toEqual(['ChatGPT 4o mini']);
	});

	it('does not infer a native mapping from a model name prefix', () => {
		expect(resolveNewChatModelSelection(['gpt-4o'], [managedDefault, managedMini])).toEqual([
			'ChatGPT 5.5'
		]);
	});

	it('leaves an ambiguous native mapping to the configured default', () => {
		const otherAlias = {
			...managedMini,
			id: 'Research assistant',
			info: { id: 'Research assistant' }
		};
		expect(
			resolveNewChatModelSelection(
				['gpt-4o-mini'],
				[managedMini, otherAlias, managedDefault],
				['ChatGPT 5.5']
			)
		).toEqual(['ChatGPT 5.5']);
		expect(
			resolveNewChatModelSelection(
				['Research assistant'],
				[managedMini, otherAlias, managedDefault]
			)
		).toEqual(['Research assistant']);
	});

	it('resolves the managed image-generation model identity', () => {
		const catalog = [
			managedDefault,
			{
				id: 'Drawing model',
				urlIdx: 1,
				catalogModelId: 'image-native-id',
				info: { id: 'Drawing model', meta: { capabilities: { is_image_model: true } } }
			}
		];
		const selected = resolveNewChatModelSelection(['image-native-id'], catalog);
		expect(selected).toEqual(['Drawing model']);
	});
});
