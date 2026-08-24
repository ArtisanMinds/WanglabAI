import { describe, expect, it } from 'vitest';

import {
	DSH_READY_MESSAGE,
	isDshReadyMessage
} from './dshSurface';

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
