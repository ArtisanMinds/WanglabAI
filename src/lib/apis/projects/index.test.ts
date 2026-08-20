import { afterEach, describe, expect, it, vi } from 'vitest';

import {
	createWanglabProject,
	deleteWanglabProject,
	listWanglabProjectChats,
	listWanglabProjects,
	updateWanglabProject
} from './index';

afterEach(() => {
	vi.unstubAllGlobals();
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
