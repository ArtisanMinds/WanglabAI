import { afterEach, describe, expect, it, vi } from 'vitest';
import { updateFolderParentIdById, updateFolderIsExpandedById } from '$lib/apis/folders';

import {
	createWanglabProject,
	deleteWanglabProject,
	getWorkspaceFiles,
	getWorkspaceSourceChats,
	invalidateWorkspacePreparation,
	listWanglabProjectChats,
	listWanglabProjects,
	prepareWorkspaceFolder,
	updateWanglabProject
} from './index';

afterEach(() => {
	invalidateWorkspacePreparation();
	vi.unstubAllGlobals();
});

describe('standalone shared folder preparation', () => {
	const folder = { projectId: null, folderId: 'work' };
	const prepared = { root: '/home/user/workspace/.folders/work', supported: true };
	const response = (payload: unknown) => ({ ok: true, status: 200, json: async () => payload });

	it('prepares before listing and shares the pending request with a folder chooser', async () => {
		let complete!: (value: ReturnType<typeof response>) => void;
		const fetchMock = vi.fn((url: string) => url.includes('/prepare?')
			? new Promise<ReturnType<typeof response>>((resolve) => { complete = resolve; })
			: Promise.resolve(response({ entries: [{ name: 'same (1).md', path: 'same (1).md' }] })));
		vi.stubGlobal('fetch', fetchMock);

		const browser = getWorkspaceFiles('token', folder, '.');
		const chooser = getWorkspaceFiles('token', folder, 'nested');
		expect(fetchMock).toHaveBeenCalledTimes(1);
		expect(fetchMock).toHaveBeenCalledWith(expect.stringMatching(/\/workspace\/prepare\?folder_id=work$/),
			expect.objectContaining({ method: 'POST' }));
		complete(response(prepared));
		await Promise.all([browser, chooser]);
		await getWorkspaceFiles('token', folder, '.');
		expect(fetchMock.mock.calls.filter(([url]) => url.includes('/prepare?'))).toHaveLength(1);
		expect(fetchMock.mock.calls.filter(([url]) => url.includes('/list?'))).toHaveLength(3);
	});

	it('reuses the same completed result so a view invalidates its query cache once', async () => {
		const fetchMock = vi.fn().mockResolvedValue(response(prepared));
		vi.stubGlobal('fetch', fetchMock);
		const first = await prepareWorkspaceFolder('token', folder);
		expect(await prepareWorkspaceFolder('token', folder)).toBe(first);
		expect(fetchMock).toHaveBeenCalledTimes(1);
		invalidateWorkspacePreparation('work');
		await prepareWorkspaceFolder('token', folder);
		expect(fetchMock).toHaveBeenCalledTimes(2);
	});

	it('does not list an empty root or cache a failed preparation', async () => {
		const fetchMock = vi.fn()
			.mockResolvedValueOnce({ ok: false, status: 503, text: async () => JSON.stringify({ detail: 'Please try again.' }) })
			.mockResolvedValueOnce(response(prepared))
			.mockResolvedValueOnce(response({ entries: [{ name: 'old-file.md' }] }));
		vi.stubGlobal('fetch', fetchMock);
		await expect(getWorkspaceFiles('token', folder, '.')).rejects.toThrow('Please try again.');
		expect(fetchMock).toHaveBeenCalledTimes(1);
		await expect(getWorkspaceFiles('token', folder, '.')).resolves.toEqual({ entries: [{ name: 'old-file.md' }] });
		expect(fetchMock.mock.calls.filter(([url]) => String(url).includes('/prepare?'))).toHaveLength(2);
	});

	it('an aborted directory view does not cancel another view preparing the same folder', async () => {
		let complete!: (value: ReturnType<typeof response>) => void;
		const fetchMock = vi.fn((url: string, _init?: RequestInit) => url.includes('/prepare?')
			? new Promise<ReturnType<typeof response>>((resolve) => { complete = resolve; })
			: Promise.resolve(response({ entries: [] })));
		vi.stubGlobal('fetch', fetchMock);
		const controller = new AbortController();
		const stopped = expect(getWorkspaceFiles('token', folder, '.', controller.signal)).rejects.toThrow();
		const active = getWorkspaceFiles('token', folder, 'nested');
		controller.abort();
		complete(response(prepared));
		await stopped;
		await active;
		expect(fetchMock).toHaveBeenCalledTimes(2);
		expect(fetchMock.mock.calls[0][1]).not.toHaveProperty('signal');
	});

	it('isolates preparation between accounts and never prepares a private no-folder chat', async () => {
		const fetchMock = vi.fn().mockResolvedValue(response(prepared));
		vi.stubGlobal('fetch', fetchMock);
		await prepareWorkspaceFolder('owner-token', folder);
		await prepareWorkspaceFolder('other-token', folder);
		await getWorkspaceFiles('other-token', { projectId: null, chatId: 'private' }, '.');
		expect(fetchMock.mock.calls.filter(([url]) => String(url).includes('/prepare?'))).toHaveLength(2);
		expect(fetchMock.mock.calls[2][0]).toContain('chat_id=private');
	});

	it('reprepares after a folder binding changes but keeps readiness when only expansion changes', async () => {
		const fetchMock = vi.fn().mockResolvedValue(response(prepared));
		vi.stubGlobal('fetch', fetchMock);
		await prepareWorkspaceFolder('token', folder);
		await updateFolderIsExpandedById('token', 'work', true);
		await prepareWorkspaceFolder('token', folder);
		expect(fetchMock.mock.calls.filter(([url]) => String(url).includes('/prepare?'))).toHaveLength(1);
		await updateFolderParentIdById('token', 'work', 'parent');
		await prepareWorkspaceFolder('token', folder);
		expect(fetchMock.mock.calls.filter(([url]) => String(url).includes('/prepare?'))).toHaveLength(2);
	});
});

describe('Wanglab project API', () => {
	it('lists projects using the authenticated WangH route', async () => {
		const payload = { items: [], total: 0 };
		const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => payload });
		vi.stubGlobal('fetch', fetchMock);

		await expect(listWanglabProjects('token')).resolves.toEqual(payload);
		expect(fetchMock).toHaveBeenCalledWith(
			expect.stringMatching(/\/wanglab\/agents\/projects$/),
			expect.objectContaining({
				headers: expect.objectContaining({ Authorization: 'Bearer token' })
			})
		);
	});

	it('lists active project chats for the native DSH workspace surface', async () => {
		const payload = [
			{
				id: 'chat-1',
				user_id: 'user-1',
				title: 'Research',
				chat: { wangh_surface: 'dsh' },
				updated_at: 2,
				created_at: 1,
				archived: false
			}
		];
		const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => payload });
		vi.stubGlobal('fetch', fetchMock);

		await expect(
			listWanglabProjectChats('token', 7, { includeArchived: false, limit: 25 })
		).resolves.toEqual(payload);
		expect(fetchMock).toHaveBeenCalledWith(
			expect.stringMatching(
				/\/wanglab\/agents\/projects\/7\/chats\?include_archived=false&limit=25$/
			),
			expect.objectContaining({
				headers: expect.objectContaining({ Authorization: 'Bearer token' })
			})
		);
	});

	it('passes project CRUD payloads without exposing internal DSH identifiers', async () => {
		const project = { id: 7, name: 'Research', slug: 'research' };
		const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => project });
		vi.stubGlobal('fetch', fetchMock);

		await createWanglabProject('token', { name: 'Research' });
		await updateWanglabProject('token', 7, { archived: true });
		await deleteWanglabProject('token', 7);

		expect(fetchMock).toHaveBeenNthCalledWith(
			1,
			expect.stringMatching(/\/wanglab\/agents\/projects$/),
			expect.objectContaining({ method: 'POST', body: JSON.stringify({ name: 'Research' }) })
		);
		expect(fetchMock).toHaveBeenNthCalledWith(
			2,
			expect.stringMatching(/\/wanglab\/agents\/projects\/7$/),
			expect.objectContaining({ method: 'PUT', body: JSON.stringify({ archived: true }) })
		);
		expect(fetchMock).toHaveBeenNthCalledWith(
			3,
			expect.stringMatching(/\/wanglab\/agents\/projects\/7$/),
			expect.objectContaining({ method: 'DELETE' })
		);
	});
});

describe('workspace source conversation lookup', () => {
	it('preserves available conversations while reporting incomplete results', async () => {
		const rows = [{ id: 'healthy', title: 'Source chat', created_at: 1, updated_at: 2 }];
		const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify(rows), {
			headers: { 'X-Search-Partial': 'true' }
		}));
		vi.stubGlobal('fetch', fetch);
		const metadata = vi.fn();
		const controller = new AbortController();
		expect(await getWorkspaceSourceChats(
			'token', { projectId: 7 }, 'report.txt', undefined, controller.signal, metadata
		)).toEqual(rows);
		expect(metadata).toHaveBeenCalledWith({ partial: true });
		expect(fetch.mock.calls[0][1]).toMatchObject({ signal: controller.signal, cache: 'no-store' });
	});

	it('distinguishes a completed empty result from an incomplete empty result', async () => {
		vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('[]', {
			headers: { 'X-Search-Partial': 'false' }
		})));
		const metadata = vi.fn();
		expect(await getWorkspaceSourceChats(
			'token', { projectId: 7 }, 'report.txt', undefined, undefined, metadata
		)).toEqual([]);
		expect(metadata).toHaveBeenCalledWith({ partial: false });
	});

	it('propagates cancellation instead of returning an empty result', async () => {
		const controller = new AbortController();
		vi.stubGlobal('fetch', vi.fn((_url, options) => new Promise((_resolve, reject) => {
			options.signal.addEventListener('abort', () => reject(options.signal.reason), { once: true });
		})));
		const metadata = vi.fn();
		const pending = getWorkspaceSourceChats(
			'token', { projectId: 7 }, 'report.txt', undefined, controller.signal, metadata
		);
		controller.abort();
		await expect(pending).rejects.toMatchObject({ name: 'AbortError' });
		expect(metadata).not.toHaveBeenCalled();
	});

	it('keeps authorization errors visible to the caller', async () => {
		vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('{"detail":"File not found"}', {
			status: 404
		})));
		const metadata = vi.fn();
		await expect(getWorkspaceSourceChats(
			'token', { projectId: 7 }, 'report.txt', 'missing', undefined, metadata
		)).rejects.toThrow('File not found');
		expect(metadata).not.toHaveBeenCalled();
	});
});
