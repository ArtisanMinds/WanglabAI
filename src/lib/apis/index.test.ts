import { afterEach, describe, expect, it, vi } from 'vitest';

import { getModels, invalidateModelsCache } from './index';

afterEach(() => {
	invalidateModelsCache();
	vi.restoreAllMocks();
});

describe('getModels', () => {
	it('coalesces concurrent catalog requests', async () => {
		let resolveResponse: ((value: Response) => void) | undefined;
		const response = new Promise<Response>((resolve) => {
			resolveResponse = resolve;
		});
		const fetchMock = vi.fn(() => response);
		vi.stubGlobal('fetch', fetchMock);

		const first = getModels('token');
		const second = getModels('token');
		expect(fetchMock).toHaveBeenCalledTimes(1);

		resolveResponse?.({
			ok: true,
			json: async () => ({ data: [{ id: 'model-a' }] })
		} as Response);
		expect(await first).toEqual([{ id: 'model-a' }]);
		expect(await second).toEqual([{ id: 'model-a' }]);
	});
});
