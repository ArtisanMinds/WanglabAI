import { afterEach, describe, expect, it, vi } from 'vitest';

import { getUserSettings, updateUserSettings } from './index';

const settingsResponse = (ui: object) =>
	new Response(JSON.stringify({ ui }), { status: 200, headers: { 'Content-Type': 'application/json' } });

describe('user settings startup reads', () => {
	afterEach(() => {
		vi.useRealTimers();
		vi.unstubAllGlobals();
	});

	it('reuses a just-settled read for the same token only', async () => {
		vi.useFakeTimers();
		const fetch = vi.fn(async () => settingsResponse({ textScale: 1 }));
		vi.stubGlobal('fetch', fetch);

		await getUserSettings('token-a');
		await getUserSettings('token-a');
		expect(fetch).toHaveBeenCalledTimes(1);

		// A different account never receives another account's settings.
		await getUserSettings('token-b');
		expect(fetch).toHaveBeenCalledTimes(2);

		await vi.advanceTimersByTimeAsync(5_000);
		await getUserSettings('token-a');
		expect(fetch).toHaveBeenCalledTimes(3);
	});

	it('does not reuse a read after the settings are updated', async () => {
		const fetch = vi.fn(async (_url: string) => settingsResponse({ textScale: 1 }));
		vi.stubGlobal('fetch', fetch);

		await getUserSettings('token-c');
		await updateUserSettings('token-c', { ui: { textScale: 2 } });
		await getUserSettings('token-c');
		expect(fetch.mock.calls.filter(([url]) => String(url).endsWith('/users/user/settings'))).toHaveLength(2);
	});

	it('retries immediately after a failed read', async () => {
		const fetch = vi.fn()
			.mockResolvedValueOnce(new Response(JSON.stringify({ detail: 'down' }), { status: 503 }))
			.mockResolvedValueOnce(settingsResponse({ textScale: 1 }));
		vi.stubGlobal('fetch', fetch);

		await expect(getUserSettings('token-d')).rejects.toBe('down');
		await expect(getUserSettings('token-d')).resolves.toEqual({ ui: { textScale: 1 } });
		expect(fetch).toHaveBeenCalledTimes(2);
	});
});
