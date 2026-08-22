import { describe, expect, it } from 'vitest';

import {
	consumeDshWorkspaceRequest,
	DSH_MATERIALIZED_MESSAGE,
	DSH_READY_MESSAGE,
	DSH_WORKSPACE_INTENT_KEY,
	isDshFrameMessage,
	isDshReadyMessage,
	requestDshWorkspace
} from './dshSurface';

describe('DSH workspace intent', () => {
	it('shares a one-shot workspace request between the project and chat surfaces', () => {
		const values = new Map<string, string>();
		const storage = {
			getItem: (key: string) => values.get(key) ?? null,
			setItem: (key: string, value: string) => values.set(key, value),
			removeItem: (key: string) => values.delete(key)
		};

		requestDshWorkspace(storage);
		expect(values.get(DSH_WORKSPACE_INTENT_KEY)).toBe('1');
		expect(consumeDshWorkspaceRequest(storage)).toBe(true);
		expect(consumeDshWorkspaceRequest(storage)).toBe(false);
	});

	it('does not consume unrelated storage values', () => {
		const storage = {
			getItem: () => 'workspace',
			removeItem: () => {
				throw new Error('unexpected removal');
			}
		};

		expect(consumeDshWorkspaceRequest(storage)).toBe(false);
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

	it('applies the same active-frame check to materialization messages', () => {
		const activeFrame = {} as Window;
		const staleFrame = {} as Window;
		const event = {
			origin: 'http://candidate.test',
			source: activeFrame,
			data: { type: DSH_MATERIALIZED_MESSAGE }
		};

		expect(
			isDshFrameMessage(event, 'http://candidate.test', activeFrame, DSH_MATERIALIZED_MESSAGE)
		).toBe(true);
		expect(
			isDshFrameMessage(
				{ ...event, source: staleFrame },
				'http://candidate.test',
				activeFrame,
				DSH_MATERIALIZED_MESSAGE
			)
		).toBe(false);
		expect(
			isDshFrameMessage(event, 'http://other.test', activeFrame, DSH_MATERIALIZED_MESSAGE)
		).toBe(false);
	});
});
