import { afterEach, describe, expect, it, vi } from 'vitest';

import { CHAT_FOLDER_MOVED_EVENT, deleteAllChats, openNativeChat, updateChatFolderIdById } from './index';

afterEach(() => {
	vi.restoreAllMocks();
	vi.unstubAllGlobals();
});

it('requests the IDs removed by the bulk delete transaction', async () => {
	const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify(['old-chat'])));
	vi.stubGlobal('fetch', fetchMock);
	await expect(deleteAllChats('token')).resolves.toEqual(['old-chat']);
	expect(fetchMock).toHaveBeenCalledWith(expect.stringMatching(/\/chats\/\?include_deleted_ids=true$/), {
		method: 'DELETE',
		headers: { Accept: 'application/json', authorization: 'Bearer token' }
	});
});

describe('moving conversations between folders', () => {
	it.each(['folder-ral', null])('publishes the confirmed move to %s without reopening history', async folderId => {
		const workspace = { chatId: 'chat-1', sessionId: 'native-existing', root: '/existing', folderId };
		const chat = { id: 'chat-1', folder_id: folderId, workspace };
		const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify(chat)));
		const dispatchEvent = vi.fn();
		vi.stubGlobal('fetch', fetchMock);
		vi.stubGlobal('window', { dispatchEvent });
		vi.stubGlobal('CustomEvent', class {
			constructor(readonly type: string, readonly options: CustomEventInit) {}
		});
		await expect(updateChatFolderIdById('token', 'chat-1', folderId)).resolves.toEqual(chat);
		expect(fetchMock).toHaveBeenCalledTimes(1);
		expect(fetchMock.mock.calls[0][0]).toMatch(/\/chats\/chat-1\/folder$/);
		expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ folder_id: folderId });
		expect(dispatchEvent).toHaveBeenCalledTimes(1);
		expect(dispatchEvent.mock.calls[0][0]).toMatchObject({ type: CHAT_FOLDER_MOVED_EVENT, options: { detail: { chat } } });
	});

	it.each([
		{ body: JSON.stringify({ detail: 'Rejected' }), status: 409, expected: 'Rejected' },
		{ body: JSON.stringify({ error: { message: 'Workspace is temporarily unavailable' } }), status: 503,
			expected: 'Workspace is temporarily unavailable' },
		{ body: 'Internal Server Error', status: 500, expected: 'Failed to move chat' }
	])('shows a readable failure without notifying the host for status $status', async ({ body, status, expected }) => {
		vi.spyOn(console, 'error').mockImplementation(() => {});
		const fetchMock = vi.fn().mockResolvedValue(new Response(body, { status }));
		vi.stubGlobal('fetch', fetchMock);
		const dispatchEvent = vi.fn();
		vi.stubGlobal('window', { dispatchEvent });
		await expect(updateChatFolderIdById('token', 'chat-1', 'folder-ral')).rejects.toBe(expected);
		expect(fetchMock).toHaveBeenCalledTimes(1);
		expect(dispatchEvent).not.toHaveBeenCalled();
	});
});

describe('opening historical conversations', () => {
	it.each([
		{ status: 404, body: '{"detail":"WanglabAI chat not found"}', chatMissing: true },
		{ status: 404, body: '{"detail":"WanglabAI chat model not found"}', chatMissing: false },
		{ status: 404, body: 'Not Found', chatMissing: false },
		{ status: 503, body: '{"detail":"WanglabAI chat not found"}', chatMissing: false },
	])('distinguishes a missing conversation from other errors ($status, $body)', async ({ status, body, chatMissing }) => {
		vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(body, { status })));
		await expect(openNativeChat('token', 'chat-1', new AbortController().signal))
			.rejects.toMatchObject({ status, chatMissing });
	});

	it.each(['deadline', 'navigation'])('rejects a pending opening request after %s cancellation', async (source) => {
		const deadline = new AbortController();
		const navigation = new AbortController();
		vi.spyOn(AbortSignal, 'timeout').mockReturnValue(deadline.signal);
		vi.stubGlobal('fetch', vi.fn((_url, options: RequestInit) => new Promise<Response>((_resolve, reject) => {
			options.signal?.addEventListener('abort', () => reject(options.signal?.reason), { once: true });
		})));
		const request = openNativeChat('token', 'chat-1', navigation.signal);
		const error = source === 'deadline'
			? new DOMException('Conversation loading timed out', 'TimeoutError')
			: new DOMException('Conversation changed', 'AbortError');
		const rejection = expect(request).rejects.toBe(error);
		(source === 'deadline' ? deadline : navigation).abort(error);
		await rejection;
		expect(AbortSignal.timeout).toHaveBeenCalledWith(30_000);
	});

	it('returns the saved conversation and its workspace without fetching history again', async () => {
		const chat = { id: 'chat-1', title: 'Saved conversation', workspace: { chatId: 'chat-1' } };
		const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify(chat)));
		vi.stubGlobal('fetch', fetchMock);
		await expect(openNativeChat('token', 'chat-1', new AbortController().signal)).resolves.toEqual(chat);
		expect(fetchMock).toHaveBeenCalledTimes(1);
	});
});
