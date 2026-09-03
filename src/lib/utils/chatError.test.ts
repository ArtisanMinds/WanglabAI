import { describe, expect, it } from 'vitest';

import { readChatErrorMessage } from './chatError';

describe('readChatErrorMessage', () => {
	it('keeps plain and Error messages', () => {
		expect(readChatErrorMessage('provider unavailable', 'fallback')).toBe('provider unavailable');
		expect(readChatErrorMessage(new Error('network failed'), 'fallback')).toBe('network failed');
	});

	it('reads FastAPI and OpenAI error envelopes', () => {
		expect(readChatErrorMessage({ detail: 'invalid request' }, 'fallback')).toBe('invalid request');
		expect(readChatErrorMessage({ error: { message: 'rate limited' } }, 'fallback')).toBe(
			'rate limited'
		);
		expect(readChatErrorMessage({ error: 'upstream failed' }, 'fallback')).toBe('upstream failed');
	});

	it('returns the fallback for empty or unsupported values', () => {
		expect(readChatErrorMessage(null, 'fallback')).toBe('fallback');
		expect(readChatErrorMessage({ detail: { code: 'bad' } }, 'fallback')).toBe(
			'{"detail":{"code":"bad"}}'
		);
	});
});
