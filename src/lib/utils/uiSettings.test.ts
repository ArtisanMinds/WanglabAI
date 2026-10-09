import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import { get, writable } from 'svelte/store';
import ts from 'typescript';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('$lib/utils', () => ({ getUserPosition: vi.fn() }));
import { updateUserSettings } from '$lib/apis/users';

// Run the complete real helper with separate module state/store/storage for each tab.
const helper = ts.transpileModule(
	readFileSync(new URL('./uiSettings.ts', import.meta.url), 'utf8'),
	{ compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS } }
).outputText;
const version = '0.7.0-model-defaults-1';
const initial = () => ({
	modelPreferencesVersion: version,
	models: ['old-default'], pinnedModels: ['old-pin'], modelOrder: ['old-pin', 'other'],
	theme: 'dark', imageCompression: true, imageCompressionSize: { width: 480, height: 480 }
});
type UI = Record<string, unknown>;
const response = (value: unknown = {}) => ({ ok: true, json: async () => value });
const deferred = () => {
	let resolve!: (value: ReturnType<typeof response>) => void;
	const promise = new Promise<ReturnType<typeof response>>((accept) => { resolve = accept; });
	return { promise, resolve };
};

function tab(ui: UI = initial(), token = 'synthetic-member') {
	const settings = writable(ui);
	const storage = { token };
	const exports: { saveUISettings?: (delta?: UI) => Promise<boolean> } = {};
	runInNewContext(helper, {
		exports, localStorage: storage,
		require: (name: string) => {
			if (name === 'svelte/store') return { get };
			if (name === '$lib/stores') return { settings };
			if (name === '$lib/apis/users') return { updateUserSettings };
			throw new Error(`Unexpected helper dependency ${name}`);
		}
	});
	return { settings, storage, save: exports.saveUISettings! };
}

const payload = (call: unknown[]) => JSON.parse((call[1] as RequestInit).body as string);

afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });

describe('UI settings delta ownership', () => {
	it.each([
		['models', true], ['models', false], ['pinnedModels', true], ['pinnedModels', false]
	] as const)('preserves two tabs changing %s and personal settings, model completes first=%s', async (modelKey, modelFirst) => {
		const server = initial();
		const replies = [deferred(), deferred()];
		let requestIndex = 0;
		const fetch = vi.fn(async (_url: string, options: RequestInit) => {
			const index = requestIndex++;
			await replies[index].promise;
			Object.assign(server, JSON.parse(options.body as string).ui);
			return response({ ui: server });
		});
		vi.stubGlobal('fetch', fetch);
		const modelTab = tab(), personalTab = tab();
		const modelWrite = modelTab.save({ [modelKey]: ['new-choice'] });
		const personalDelta = { imageCompression: false, imageCompressionSize: { width: 640, height: 640 }, theme: 'light' };
		const personalWrite = personalTab.save(personalDelta);
		await vi.waitFor(() => expect(fetch).toHaveBeenCalledTimes(2));
		expect(payload(fetch.mock.calls[0])).toEqual({ ui: { [modelKey]: ['new-choice'], modelPreferencesVersion: version } });
		expect(payload(fetch.mock.calls[1])).toEqual({ ui: personalDelta });
		const first = modelFirst ? 0 : 1;
		replies[first].resolve(response());
		await (modelFirst ? modelWrite : personalWrite);
		replies[1 - first].resolve(response());
		expect(await (modelFirst ? personalWrite : modelWrite)).toBe(true);
		expect(server).toEqual({ ...initial(), [modelKey]: ['new-choice'], ...personalDelta });
		expect(get(modelTab.settings).theme).toBe('dark');
		expect(get(personalTab.settings)[modelKey]).toEqual(initial()[modelKey]);
	});

	it.each(['models', 'pinnedModels', 'modelOrder'])('carries the current preference version when changing %s', async (key) => {
		const fetch = vi.fn().mockResolvedValue(response());
		vi.stubGlobal('fetch', fetch);
		const page = tab();
		expect(await page.save({ [key]: [] })).toBe(true);
		expect(payload(fetch.mock.calls[0])).toEqual({ ui: { [key]: [], modelPreferencesVersion: version } });
		expect(get(page.settings)).toEqual({ ...initial(), [key]: [] });
	});

	it('sends an empty delta without publishing the whole local store', async () => {
		const fetch = vi.fn().mockResolvedValue(response());
		vi.stubGlobal('fetch', fetch);
		const page = tab();
		expect(await page.save()).toBe(true);
		expect(payload(fetch.mock.calls[0])).toEqual({ ui: {} });
		expect(get(page.settings)).toEqual(initial());
	});

	it('serializes one tab and rolls a failed latest write back to the last successful state', async () => {
		const first = deferred(), second = deferred();
		const fetch = vi.fn().mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);
		vi.stubGlobal('fetch', fetch);
		const page = tab();
		const one = page.save({ theme: 'light' });
		const two = page.save({ imageCompression: false });
		expect(get(page.settings)).toEqual({ ...initial(), theme: 'light', imageCompression: false });
		await vi.waitFor(() => expect(fetch).toHaveBeenCalledOnce());
		first.resolve(response());
		expect(await one).toBe(true);
		await vi.waitFor(() => expect(fetch).toHaveBeenCalledTimes(2));
		expect(payload(fetch.mock.calls[0])).toEqual({ ui: { theme: 'light' } });
		expect(payload(fetch.mock.calls[1])).toEqual({ ui: { imageCompression: false } });
		second.resolve(response(null));
		expect(await two).toBe(false);
		expect(get(page.settings)).toEqual({ ...initial(), theme: 'light' });
	});

	it('rolls back a single failed optimistic write and allows a later retry', async () => {
		const fetch = vi.fn().mockResolvedValueOnce(response(null)).mockResolvedValueOnce(response());
		vi.stubGlobal('fetch', fetch);
		const baseline = initial(), page = tab(baseline);
		expect(await page.save({ imageCompression: false })).toBe(false);
		expect(get(page.settings)).toBe(baseline);
		expect(await page.save({ imageCompression: false })).toBe(true);
		expect(get(page.settings).imageCompression).toBe(false);
	});

	it('does not roll back a newer external store change when an older write fails', async () => {
		const reply = deferred();
		vi.stubGlobal('fetch', vi.fn().mockReturnValue(reply.promise));
		const page = tab();
		const writing = page.save({ theme: 'light' });
		const newer = { ...get(page.settings), pinnedModels: ['newer-pin'] };
		page.settings.set(newer);
		reply.resolve(response(null));
		expect(await writing).toBe(false);
		expect(get(page.settings)).toBe(newer);
	});

	it.each([true, false])('keeps a new account rollback baseline after old account success=%s', async (oldSuccess) => {
		const first = deferred(), second = deferred();
		const fetch = vi.fn().mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);
		vi.stubGlobal('fetch', fetch);
		const page = tab();
		const oldWrite = page.save({ theme: 'light' });
		await vi.waitFor(() => expect(fetch).toHaveBeenCalledOnce());
		const newBaseline = { ...initial(), models: ['other-default'], pinnedModels: ['other-pin'], theme: 'system' };
		page.storage.token = 'synthetic-other';
		page.settings.set(newBaseline);
		const newWrite = page.save({ imageCompression: false });
		first.resolve(response(oldSuccess ? {} : null));
		expect(await oldWrite).toBe(oldSuccess);
		expect(get(page.settings)).toEqual({ ...newBaseline, imageCompression: false });
		await vi.waitFor(() => expect(fetch).toHaveBeenCalledTimes(2));
		expect((fetch.mock.calls[0][1].headers as Record<string, string>).Authorization).toBe('Bearer synthetic-member');
		expect((fetch.mock.calls[1][1].headers as Record<string, string>).Authorization).toBe('Bearer synthetic-other');
		second.resolve(response(null));
		expect(await newWrite).toBe(false);
		expect(get(page.settings)).toBe(newBaseline);
	});

	it('does not roll back the current account after a token switch without a new save', async () => {
		const reply = deferred();
		vi.stubGlobal('fetch', vi.fn().mockReturnValue(reply.promise));
		const page = tab();
		const oldWrite = page.save({ theme: 'light' });
		page.storage.token = 'synthetic-other';
		const newBaseline = { ...initial(), theme: 'system' };
		page.settings.set(newBaseline);
		reply.resolve(response(null));
		expect(await oldWrite).toBe(false);
		expect(get(page.settings)).toBe(newBaseline);
	});
});
