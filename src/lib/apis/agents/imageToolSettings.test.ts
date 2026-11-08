import { afterEach, describe, expect, it, vi } from 'vitest';

import { getImageToolSettings, updateImageToolSettings } from './index';
import { clampImageResolution } from '$lib/utils/imageToolSettings';

afterEach(() => {
	vi.unstubAllGlobals();
});

describe('image tool settings client', () => {
	const settings = {
		model: 'gpt-image-2.5-sunburst',
		resolution: '2K',
		available: true,
		default_model: 'gpt-image-2.6-flare',
		options: [{ id: 'gpt-image-2.5-sunburst', name: 'Sunburst', resolutions: ['1K', '2K'] }]
	};

	it('reads and saves the account preference through the agent API', async () => {
		const fetch = vi.fn(async () => new Response(JSON.stringify(settings), { status: 200 }));
		vi.stubGlobal('fetch', fetch);
		await expect(getImageToolSettings('token')).resolves.toEqual(settings);
		await updateImageToolSettings('token', { model: null, resolution: '4K' });
		const [readUrl, read] = fetch.mock.calls[0] as unknown as [string, RequestInit];
		const [saveUrl, save] = fetch.mock.calls[1] as unknown as [string, RequestInit];
		expect(readUrl).toMatch(/\/wanglab\/agents\/image-tool-settings$/);
		expect(read.method).toBe('GET');
		expect(saveUrl).toBe(readUrl);
		expect(save.method).toBe('PUT');
		expect(JSON.parse(String(save.body))).toEqual({ model: null, resolution: '4K' });
		expect((save.headers as Record<string, string>).Authorization).toBe('Bearer token');
	});

	it('surfaces a rejected model as an error', async () => {
		vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ detail: 'Image model is not available' }), { status: 400 })));
		await expect(updateImageToolSettings('token', { model: 'gpt-6.1-sol', resolution: '1K' }))
			.rejects.toMatchObject({ status: 400 });
	});

	it('keeps only a resolution the chosen model offers', () => {
		expect(clampImageResolution('4K', ['1K', '2K'])).toBe('2K');
		expect(clampImageResolution('2K', ['1K', '2K', '4K'])).toBe('2K');
		expect(clampImageResolution('1K', ['2K', '4K'])).toBe('2K');
		expect(clampImageResolution('4K', [])).toBe('1K');
	});
});
