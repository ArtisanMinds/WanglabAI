import { afterEach, describe, expect, it, vi } from 'vitest';

import { getBanners, hasLoadedBanners } from './index';

afterEach(() => {
	vi.unstubAllGlobals();
});

describe('configuration API', () => {
	it('returns the banner collection from the authenticated endpoint', async () => {
		const payload = [{ id: 'notice', type: 'info', title: 'Notice', content: 'Ready' }];
		const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => payload });
		vi.stubGlobal('fetch', fetchMock);

		await expect(getBanners('token')).resolves.toEqual(payload);
		expect(fetchMock).toHaveBeenCalledWith(
			expect.stringMatching(/\/configs\/banners$/),
			expect.objectContaining({
				headers: expect.objectContaining({ Authorization: 'Bearer token' })
			})
		);
	});

	it('preserves transport failures instead of returning a null collection', async () => {
		const failure = new DOMException('navigation interrupted', 'AbortError');
		vi.stubGlobal('fetch', vi.fn().mockRejectedValue(failure));

		await expect(getBanners('token')).rejects.toBe(failure);
	});

	it('shares only pending reads for the same token and never marks an unpublished response', async () => {
		let resolve!: (value: object) => void;
		const pending = new Promise<object>((accept) => { resolve = accept; });
		const fetchMock = vi.fn().mockReturnValue(pending);
		vi.stubGlobal('fetch', fetchMock);
		const first = getBanners('pending-a');
		expect(getBanners('pending-a')).toBe(first);
		const other = getBanners('pending-b');
		expect(fetchMock).toHaveBeenCalledTimes(2);
		resolve({ ok: true, json: async () => [] });
		await Promise.all([first, other]);
		expect(hasLoadedBanners('pending-a')).toBe(false);
		await getBanners('pending-a');
		expect(fetchMock).toHaveBeenCalledTimes(3);
	});

	it('drops a failed authenticated read so the same token can retry', async () => {
		const refusal = { detail: 'Unauthorized' };
		const fetchMock = vi.fn().mockResolvedValueOnce({ ok: false, json: async () => refusal })
			.mockResolvedValueOnce({ ok: true, json: async () => [] });
		vi.stubGlobal('fetch', fetchMock);
		const failed = getBanners('retry-token');
		expect(getBanners('retry-token')).toBe(failed);
		await expect(failed).rejects.toBe(refusal);
		expect(hasLoadedBanners('retry-token')).toBe(false);
		await expect(getBanners('retry-token')).resolves.toEqual([]);
		expect(fetchMock).toHaveBeenCalledTimes(2);
	});
});
