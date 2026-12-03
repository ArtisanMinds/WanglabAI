import { describe, expect, it } from 'vitest';

import { readChatErrorMessage, userChatErrorKey } from './chatError';

describe('readChatErrorMessage', () => {
	it('keeps plain and Error messages', () => {
		expect(readChatErrorMessage('provider unavailable', 'fallback')).toBe('provider unavailable');
		expect(readChatErrorMessage(new Error('network failed'), 'fallback')).toBe('network failed');
	});

	it('reads FastAPI and OpenAI error envelopes', () => {
		expect(readChatErrorMessage({ detail: 'invalid request' }, 'fallback')).toBe('invalid request');
		expect(readChatErrorMessage({ detail: { code: 'group_funding_required', message: 'Contact the PI' } }, 'fallback')).toBe('Contact the PI');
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

describe('userChatErrorKey', () => {
	it('maps balance, credential, quota and transient provider failures to safe copy', () => {
		expect(userChatErrorKey('Insufficient balance')).toBe(
			'Insufficient balance. Contact the administrator or use a reset card in Settings → Subscription.'
		);
		expect(userChatErrorKey({ error: { code: 'MISSING_CREDENTIAL', message: 'apiKeyEnv SECRET is not set' } })).toBe(
			'Model credentials are not configured. Please contact the administrator.'
		);
		expect(userChatErrorKey({ error: { code: 'insufficient_quota', message: 'Insufficient balance' } })).toBe(
			'Model service quota is insufficient. Please contact the administrator.'
		);
		expect(userChatErrorKey('HTTP 429: provider rate limit')).toBe(
			'The request rate is limited. Please try again shortly.'
		);
	});

	it('never returns unrecognized provider diagnostics to the UI', () => {
		expect(userChatErrorKey('private stack trace at /srv/provider/token=secret')).toBe(
			'The request could not be completed. Please try again or contact the administrator.'
		);
	});
});
