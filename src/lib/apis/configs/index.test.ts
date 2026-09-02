import { afterEach, describe, expect, it, vi } from 'vitest';

import { getBanners } from './index';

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
});
