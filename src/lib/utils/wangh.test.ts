import { describe, expect, it } from 'vitest';

import {
	hasHarnessConversationStarted,
	isDshBoundChat,
	normalizeDshAgentPreset,
	resolveBlankChatSurface,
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
		expect(wanghProjectIdFromFolder({ meta: { [WANGH_PROJECT_FOLDER_KEY]: '42' } })).toBe(42);
		expect(wanghProjectIdFromFolder({ meta: {} })).toBeNull();
		expect(wanghProjectIdFromFolder({ meta: { [WANGH_PROJECT_FOLDER_KEY]: 0 } })).toBeNull();
	});
});

describe('wanghFolderIdFromFolder', () => {
	it('keeps ordinary OpenWebUI folders outside the WangH workspace bridge', () => {
		expect(wanghFolderIdFromFolder({ id: 'folder-1', meta: { [WANGH_PROJECT_FOLDER_KEY]: 42 } })).toBe('folder-1');
		expect(wanghFolderIdFromFolder({ id: 'folder-2', meta: {} })).toBeNull();
		expect(wanghFolderIdFromFolder({ id: 42, meta: { [WANGH_PROJECT_FOLDER_KEY]: 42 } })).toBeNull();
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

describe('resolveBlankChatSurface', () => {
	it('boots DSH before administrator model discovery has completed', () => {
		expect(resolveBlankChatSurface(['claude-sonnet'], [])).toBe('dsh');
		expect(resolveBlankChatSurface([''], [])).toBe('dsh');
	});

	it('uses drawing only after the complete selection is positively identified as image-only', () => {
		const catalog = [
			{ id: 'image-capability', info: { meta: { capabilities: { is_image_model: true } } } },
			{ id: 'image-type', type: 'image_generation' },
			{ id: 'chat-model', type: 'chat' }
		];
		expect(resolveBlankChatSurface(['image-capability', 'image-type'], catalog)).toBe('drawing');
		expect(resolveBlankChatSurface(['image-capability', 'chat-model'], catalog)).toBe('dsh');
		expect(resolveBlankChatSurface(['image-capability', 'still-loading'], catalog)).toBe('dsh');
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
				[{ id: 'gemini-2.5-pro' }, { id: 'image-1', info: { meta: { hidden: false } } }],
				['fallback']
			)
		).toEqual(['gemini-2.5-pro']);
	});

	it('falls back deterministically without selecting hidden or unavailable models', () => {
		expect(
			resolveNewChatModelSelection(
				['removed-model'],
				[
					{ id: 'hidden', info: { meta: { hidden: true } } },
					{ id: 'drawing-model' },
					{ id: 'chat-model' }
				],
				['chat-model']
			)
		).toEqual(['chat-model']);

		expect(
			resolveNewChatModelSelection(['removed-model'], [{ id: 'drawing-model' }], ['also-removed'])
		).toEqual(['drawing-model']);
	});
});
