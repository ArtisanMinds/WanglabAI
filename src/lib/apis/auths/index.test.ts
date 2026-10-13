import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('$lib/constants', () => ({ WEBUI_API_BASE_URL: '/api/v1' }));

import { getSessionUser, SessionUserRequestError } from './index';

const user = { id: 'fixture-user', role: 'user' };
const response = (status: number, body: unknown) => new Response(JSON.stringify(body), {
	status, headers: { 'Content-Type': 'application/json' }
});

afterEach(() => {
	vi.useRealTimers();
	vi.unstubAllGlobals();
});

describe('session user lookup', () => {
	it('returns a healthy session immediately without recovery timers', async () => {
		vi.useFakeTimers();
		const fetch = vi.fn().mockResolvedValue(response(200, user));
		vi.stubGlobal('fetch', fetch);
		await expect(getSessionUser('fixture-token', { retryUnavailable: true })).resolves.toEqual(user);
		expect(fetch).toHaveBeenCalledOnce();
		expect(fetch).toHaveBeenCalledWith('/api/v1/auths/', expect.objectContaining({
			credentials: 'include', headers: expect.objectContaining({ Authorization: 'Bearer fixture-token' })
		}));
		expect(vi.getTimerCount()).toBe(0);
	});

	it.each([401, 403])('preserves status %s and does not retry rejected credentials', async (status) => {
		vi.useFakeTimers();
		const fetch = vi.fn().mockResolvedValue(response(status, { detail: 'Rejected' }));
		vi.stubGlobal('fetch', fetch);
		await expect(getSessionUser('fixture-token', { retryUnavailable: true }))
			.rejects.toMatchObject({ status, message: 'Rejected' });
		expect(fetch).toHaveBeenCalledOnce();
		expect(vi.getTimerCount()).toBe(0);
	});

	it('recovers an unavailable auth store without changing credentials', async () => {
		vi.useFakeTimers();
		const fetch = vi.fn()
			.mockResolvedValueOnce(response(503, { detail: 'Unavailable' }))
			.mockResolvedValueOnce(response(200, user));
		vi.stubGlobal('fetch', fetch);
		const request = getSessionUser('fixture-token', { retryUnavailable: true });
		await vi.advanceTimersByTimeAsync(199);
		expect(fetch).toHaveBeenCalledOnce();
		await vi.advanceTimersByTimeAsync(1);
		await expect(request).resolves.toEqual(user);
		expect(fetch).toHaveBeenCalledTimes(2);
		expect(fetch.mock.calls[1][1].headers.Authorization).toBe('Bearer fixture-token');
	});

	it('bounds recovery to three attempts for persistent unavailability', async () => {
		vi.useFakeTimers();
		const fetch = vi.fn().mockImplementation(() => Promise.resolve(response(503, { detail: 'Unavailable' })));
		vi.stubGlobal('fetch', fetch);
		const rejected = expect(getSessionUser('fixture-token', { retryUnavailable: true }))
			.rejects.toMatchObject({ status: 503 });
		await vi.runAllTimersAsync();
		await rejected;
		expect(fetch).toHaveBeenCalledTimes(3);
		expect(vi.getTimerCount()).toBe(0);
	});

	it('retains an unavailable HTTP status when the error body is HTML', async () => {
		const fetch = vi.fn().mockResolvedValue(new Response('<html>Unavailable</html>', { status: 503 }));
		vi.stubGlobal('fetch', fetch);
		await expect(getSessionUser('fixture-token')).rejects.toBeInstanceOf(SessionUserRequestError);
		expect(fetch).toHaveBeenCalledOnce();
	});

	it('does not turn transport errors into a missing session', async () => {
		vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Disconnected')));
		await expect(getSessionUser('fixture-token')).rejects.toThrow('Disconnected');
	});

	it('recovers a transport error only when recovery was requested', async () => {
		vi.useFakeTimers();
		const fetch = vi.fn().mockRejectedValueOnce(new TypeError('Disconnected'))
			.mockResolvedValueOnce(response(200, user));
		vi.stubGlobal('fetch', fetch);
		const request = getSessionUser('fixture-token', { retryUnavailable: true });
		await vi.advanceTimersByTimeAsync(200);
		await expect(request).resolves.toEqual(user);
		expect(fetch).toHaveBeenCalledTimes(2);
	});

	it('cancels pending recovery on page disposal', async () => {
		vi.useFakeTimers();
		const controller = new AbortController();
		const fetch = vi.fn().mockImplementation(() => Promise.resolve(response(503, { detail: 'Unavailable' })));
		vi.stubGlobal('fetch', fetch);
		const rejected = expect(getSessionUser('fixture-token', {
			retryUnavailable: true, signal: controller.signal
		})).rejects.toMatchObject({ name: 'AbortError' });
		await vi.advanceTimersByTimeAsync(0);
		controller.abort();
		await rejected;
		await vi.runAllTimersAsync();
		expect(fetch).toHaveBeenCalledOnce();
		expect(vi.getTimerCount()).toBe(0);
	});
});
