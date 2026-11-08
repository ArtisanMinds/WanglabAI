import { afterEach, describe, expect, it, vi } from 'vitest';

import { getSubagentModelSettings, updateSubagentModelSettings } from './index';

afterEach(() => {
	vi.unstubAllGlobals();
});

describe('subagent model settings client', () => {
	const settings = {
		model: 'claude-sonnet-5-5',
		reasoning_effort: 'high',
		available: true,
		options: [{ id: 'claude-sonnet-5-5', name: 'Claude', reasoning_efforts: ['low', 'high'] }]
	};

	it('reads and saves the account preference through the agent API', async () => {
		const fetch = vi.fn(async () => new Response(JSON.stringify(settings), { status: 200 }));
		vi.stubGlobal('fetch', fetch);
		await expect(getSubagentModelSettings('token')).resolves.toEqual(settings);
		await updateSubagentModelSettings('token', { model: 'claude-sonnet-5-5', reasoning_effort: null });
		const [readUrl, read] = fetch.mock.calls[0] as unknown as [string, RequestInit];
		const [saveUrl, save] = fetch.mock.calls[1] as unknown as [string, RequestInit];
		expect(readUrl).toMatch(/\/wanglab\/agents\/subagent-model$/);
		expect(read.method).toBe('GET');
		expect(saveUrl).toBe(readUrl);
		expect(save.method).toBe('PUT');
		expect(JSON.parse(String(save.body))).toEqual({ model: 'claude-sonnet-5-5', reasoning_effort: null });
		expect((save.headers as Record<string, string>).Authorization).toBe('Bearer token');
	});

	it('surfaces a rejected level as an error', async () => {
		vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ detail: 'Unsupported thinking level for this model' }), { status: 400 })));
		await expect(updateSubagentModelSettings('token', { model: 'deepseek-flash', reasoning_effort: 'medium' }))
			.rejects.toMatchObject({ status: 400 });
	});
});
