import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import ts from 'typescript';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { getBanners, hasLoadedBanners, markBannersLoaded, resetBannersLoaded } from './index';

const chat = readFileSync(new URL('../../components/chat/Chat.svelte', import.meta.url), 'utf8');
const layout = readFileSync(new URL('../../../routes/(app)/+layout.svelte', import.meta.url), 'utf8');
// Execute the actual owners without mounting the unrelated chat UI or backend.
const owners = ts.transpileModule(`
	let navigationId;
	let startingSkillDraft = false, destroyed = false;
	let target = null, loading = false, loadError = '';
	const initNewChat = async () => {};
	const loadChat = async () => {};
	${chat.slice(chat.indexOf('async function navigate('), chat.indexOf('async function initNewChat('))}
	${layout.slice(layout.indexOf('const setBanners = async'), layout.indexOf('const openSettingsFromUrl = async'))}
	({ navigate, setBanners, destroy: () => { destroyed = true; } });
`, { compilerOptions: { target: ts.ScriptTarget.ES2022 } }).outputText;

let sequence = 0;
const response = (value: unknown) => ({ ok: true, json: async () => value });
const deferred = () => {
	let resolve!: (value: ReturnType<typeof response>) => void;
	const promise = new Promise<ReturnType<typeof response>>((accept) => { resolve = accept; });
	return { promise, resolve };
};

function page(token = `banner-owner-${++sequence}`) {
	const storage = { token };
	const banners = { set: vi.fn() };
	const actions = runInNewContext(owners, {
		localStorage: storage, banners, getBanners, hasLoadedBanners, markBannersLoaded, resetBannersLoaded,
		console: { error: vi.fn() }
	}) as { navigate(id: string, search: string): Promise<void>; setBanners(): Promise<void>; destroy(): void };
	return { ...actions, storage, banners };
}

afterEach(() => { vi.unstubAllGlobals(); });

describe('banner startup ownership', () => {
	it('reuses a successfully published empty layout collection on initial Chat navigation', async () => {
		const fetch = vi.fn().mockResolvedValue(response([]));
		vi.stubGlobal('fetch', fetch);
		const p = page();
		await p.setBanners();
		await p.navigate('', '');
		expect(fetch).toHaveBeenCalledOnce();
		expect(p.banners.set).toHaveBeenCalledOnce();
		expect(p.banners.set).toHaveBeenCalledWith([]);
		expect(hasLoadedBanners(p.storage.token)).toBe(true);
	});

	it('shares the layout read if it is still pending when Chat mounts', async () => {
		const reply = deferred();
		const fetch = vi.fn(() => reply.promise);
		vi.stubGlobal('fetch', fetch);
		const p = page();
		const loaded = p.setBanners();
		await p.navigate('', '');
		expect(fetch).toHaveBeenCalledOnce();
		reply.resolve(response([]));
		await loaded;
		await vi.waitFor(() => { expect(hasLoadedBanners(p.storage.token)).toBe(true); });
		expect(fetch).toHaveBeenCalledOnce();
	});

	it('lets Chat retry after the layout read failed', async () => {
		const failure = new Error('offline');
		const notices = [{ id: 'recovered', content: 'Ready' }];
		const fetch = vi.fn().mockRejectedValueOnce(failure).mockResolvedValueOnce(response(notices));
		vi.stubGlobal('fetch', fetch);
		const p = page();
		await expect(p.setBanners()).rejects.toBe(failure);
		expect(hasLoadedBanners(p.storage.token)).toBe(false);
		await p.navigate('', '');
		await vi.waitFor(() => {
			expect(p.banners.set).toHaveBeenCalledOnce();
			expect(p.banners.set).toHaveBeenCalledWith(notices);
		});
		expect(fetch).toHaveBeenCalledTimes(2);
	});

	it('retries a failed layout remount even when the same token previously published banners', async () => {
		const failure = new Error('new layout offline');
		const fetch = vi.fn().mockResolvedValueOnce(response([])).mockRejectedValueOnce(failure)
			.mockResolvedValueOnce(response([{ id: 'fresh-remount' }]));
		vi.stubGlobal('fetch', fetch);
		const previous = page();
		await previous.setBanners();
		const current = page(previous.storage.token);
		await expect(current.setBanners()).rejects.toBe(failure);
		await current.navigate('', '');
		await vi.waitFor(() => { expect(current.banners.set).toHaveBeenCalledWith([{ id: 'fresh-remount' }]); });
		expect(fetch).toHaveBeenCalledTimes(3);
	});

	it('does not publish or mark the old account after a token switch', async () => {
		const reply = deferred();
		const fetch = vi.fn().mockReturnValueOnce(reply.promise).mockResolvedValueOnce(response([]));
		vi.stubGlobal('fetch', fetch);
		const p = page(), previous = p.storage.token;
		const loaded = p.setBanners();
		p.storage.token = `banner-new-account-${++sequence}`;
		reply.resolve(response([{ id: 'old-account' }]));
		await loaded;
		expect(p.banners.set).not.toHaveBeenCalled();
		expect(hasLoadedBanners(previous)).toBe(false);
		await p.navigate('', '');
		await vi.waitFor(() => { expect(hasLoadedBanners(p.storage.token)).toBe(true); });
		expect(fetch).toHaveBeenCalledTimes(2);
		expect(p.banners.set).toHaveBeenCalledOnce();
		expect(p.banners.set).toHaveBeenCalledWith([]);
	});

	it.each(['token-change', 'destroy'] as const)('drops a pending Chat publication after %s', async (change) => {
		const reply = deferred();
		vi.stubGlobal('fetch', vi.fn(() => reply.promise));
		const p = page(), previous = p.storage.token;
		await p.navigate('', '');
		if (change === 'token-change') p.storage.token = `banner-replaced-${++sequence}`;
		else p.destroy();
		reply.resolve(response([]));
		await getBanners(previous);
		await Promise.resolve();
		expect(p.banners.set).not.toHaveBeenCalled();
		expect(hasLoadedBanners(previous)).toBe(false);
	});

	it('keeps the later New Chat refresh without caching the response', async () => {
		const notices = [{ id: 'fresh', content: 'Updated' }];
		const fetch = vi.fn().mockResolvedValueOnce(response([])).mockResolvedValueOnce(response(notices));
		vi.stubGlobal('fetch', fetch);
		const p = page();
		await p.setBanners();
		await p.navigate('', '');
		await p.navigate('history', '');
		await p.navigate('', '');
		await vi.waitFor(() => { expect(p.banners.set).toHaveBeenLastCalledWith(notices); });
		expect(fetch).toHaveBeenCalledTimes(2);
	});
});
