import { afterEach, describe, expect, it, vi } from 'vitest';

import { getSummary, getUserAnalytics, getDailyStats, getTokenUsage } from './analytics';
import { getCreditStats } from './credit';
import { getSubscriptionStats } from './subscriptions';

const requests: [string, (signal: AbortSignal) => Promise<unknown>][] = [
	['summary', (signal) => getSummary('token', 10, 20, 'group', signal)],
	['users', (signal) => getUserAnalytics('token', 10, 20, 50, 'group', signal)],
	['daily', (signal) => getDailyStats('token', 10, 20, 'daily', 'group', signal)],
	['tokens', (signal) => getTokenUsage('token', 10, 20, 'group', signal)],
	['billing', (signal) => getCreditStats('token', { start_time: 10, end_time: 20 }, signal)],
	[
		'subscriptions',
		(signal) => getSubscriptionStats('token', { start_time: 10, end_time: 20 }, signal)
	]
];

afterEach(() => vi.unstubAllGlobals());

describe('admin data loading', () => {
	it.each(requests)(
		'cancels obsolete %s requests without returning empty statistics',
		async (_, load) => {
			const fetchMock = vi.fn(
				(_url, options: RequestInit) =>
					new Promise<Response>((_resolve, reject) => {
						options.signal?.addEventListener('abort', () => reject(options.signal?.reason), {
							once: true
						});
					})
			);
			vi.stubGlobal('fetch', fetchMock);
			const controller = new AbortController();
			const request = load(controller.signal);
			const rejection = expect(request).rejects.toMatchObject({ name: 'AbortError' });
			controller.abort();
			await rejection;
			expect(fetchMock).toHaveBeenCalledTimes(1);
		}
	);

	it.each(requests)('preserves %s transport errors for the page to display', async (_, load) => {
		const error = new TypeError('Connection failed');
		vi.stubGlobal('fetch', vi.fn().mockRejectedValue(error));
		await expect(load(new AbortController().signal)).rejects.toBe(error);
	});
});
