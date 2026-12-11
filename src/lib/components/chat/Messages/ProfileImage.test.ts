import { readFileSync } from 'node:fs';
import ts from 'typescript';
import { afterEach, describe, expect, it, vi } from 'vitest';

// Exercise the shared avatar request bookkeeping without a browser or API.
const source = readFileSync(new URL('./ProfileImage.svelte', import.meta.url), 'utf8');
const script = source.match(/<script context="module" lang="ts">([\s\S]*?)<\/script>/)![1];
const body = ts.transpileModule(script.replace(/^\s*import .*$/m, ''), {
	compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext }
}).outputText.replace(/export\s*\{\s*\};?\s*$/, '');

function createModule() {
	const fetch = vi.fn(async (_url: string, _init: { signal: AbortSignal }) => ({
		ok: true, blob: async () => ({ type: 'image/png' })
	}));
	const createObjectURL = vi.fn(() => `blob:${createObjectURL.mock.calls.length}`);
	const revokeObjectURL = vi.fn();
	const api = new Function('fetch', 'URL', 'localStorage', 'WEBUI_API_BASE_URL', 'WEBUI_BASE_URL',
		`${body}; return { acquireUserImage, releaseUserImage };`)(
		fetch, { createObjectURL, revokeObjectURL }, { token: 'token' }, '/api/v1', '') as {
		acquireUserImage: (id: string) => Promise<string>; releaseUserImage: (id: string) => void;
	};
	return { ...api, fetch, revokeObjectURL };
}

describe('ProfileImage shared user images', () => {
	afterEach(() => { vi.restoreAllMocks(); });

	it('uses one request and one object URL for every mounted avatar of a user', async () => {
		const { acquireUserImage, fetch } = createModule();
		const sources = await Promise.all([acquireUserImage('a'), acquireUserImage('a'), acquireUserImage('a'), acquireUserImage('b')]);
		expect(fetch).toHaveBeenCalledTimes(2);
		expect(fetch.mock.calls[0][0]).toBe('/api/v1/users/a/profile/image');
		expect(new Set(sources.slice(0, 3)).size).toBe(1);
		expect(sources[3]).not.toBe(sources[0]);
	});

	it('keeps the image until its last avatar unmounts, then requests it afresh', async () => {
		const { acquireUserImage, releaseUserImage, fetch, revokeObjectURL } = createModule();
		const first = await acquireUserImage('a');
		await acquireUserImage('a');
		releaseUserImage('a');
		expect(revokeObjectURL).not.toHaveBeenCalled();
		releaseUserImage('a');
		await Promise.resolve();
		expect(revokeObjectURL).toHaveBeenCalledWith(first);
		await acquireUserImage('a');
		expect(fetch).toHaveBeenCalledTimes(2);
	});

	it('aborts a request nobody is waiting for', async () => {
		const { acquireUserImage, releaseUserImage, fetch } = createModule();
		void acquireUserImage('a');
		releaseUserImage('a');
		expect(fetch.mock.calls[0][1].signal.aborted).toBe(true);
	});
});
