import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { get } from 'svelte/store';

const mocks = vi.hoisted(() => ({
	custom: vi.fn(),
	dismiss: vi.fn(),
	error: vi.fn(),
	goto: vi.fn(),
	deleteChat: vi.fn(),
	archiveChat: vi.fn(),
	list: vi.fn(),
	pinned: vi.fn(),
	tags: vi.fn()
}));

vi.mock('svelte-sonner', () => ({ toast: {
	custom: mocks.custom, dismiss: mocks.dismiss, error: mocks.error
} }));
vi.mock('$app/navigation', () => ({ goto: mocks.goto }));
vi.mock('$lib/components/ChatActionToast.svelte', () => ({ default: {} }));
vi.mock('$lib/apis/chats', () => ({
	deleteChatById: mocks.deleteChat,
	archiveChatById: mocks.archiveChat,
	getChatList: mocks.list,
	getPinnedChatList: mocks.pinned,
	getAllTags: mocks.tags
}));
vi.mock('$lib/stores', async () => {
	const { writable } = await import('svelte/store');
	return {
		user: writable({ id: 'owner-a' }), chatId: writable(''), chats: writable([]), currentChatPage: writable(1),
		pinnedChats: writable([]), tags: writable([])
	};
});

import { chatId, chats, pinnedChats, currentChatPage } from '$lib/stores';
import { pendingChatActions, queueChatAction, resumeChatDeletions, showChatActionToast } from './chatActions';

const t = (key: string) => key;
const notice = (index: number) => mocks.custom.mock.calls[index][1];

beforeEach(() => {
	vi.clearAllMocks();
	vi.stubGlobal('localStorage', { token: 'test-token' });
	vi.stubGlobal('sessionStorage', {
		setItem(key: string, value: string) { this[key] = value; },
		removeItem(key: string) { delete this[key]; }
	});
	vi.stubGlobal('window', new EventTarget());
	let id = 0;
	mocks.custom.mockImplementation(() => ++id);
	mocks.deleteChat.mockResolvedValue(true);
	mocks.archiveChat.mockResolvedValue({ archived: true });
	mocks.list.mockResolvedValue([]);
	mocks.pinned.mockResolvedValue([]);
	mocks.tags.mockResolvedValue([]);
	chatId.set('');
	currentChatPage.set(1);
	chats.set([]);
	pinnedChats.set([]);
	pendingChatActions.set(new Set());
});
afterEach(() => vi.unstubAllGlobals());

describe('chat action notifications', () => {
	it('keeps each operation independently undoable and ignores repeated clicks', async () => {
		queueChatAction('first', 'delete', t);
		queueChatAction('second', 'archive', t);
		queueChatAction('first', 'delete', t);
		expect(mocks.custom).toHaveBeenCalledTimes(2);
		expect(notice(0).componentProps.message).toBe('Deleted chat');
		expect(notice(1).componentProps.message).toBe('Archived chat');
		expect(notice(0).position).toBe('top-center');
		notice(0).componentProps.onUndo();
		notice(0).onAutoClose();
		expect(get(pendingChatActions)).toEqual(new Set(['second']));
		notice(1).onAutoClose();
		await vi.waitFor(() => expect(get(pendingChatActions).size).toBe(0));
		expect(mocks.deleteChat).not.toHaveBeenCalled();
		expect(mocks.archiveChat).toHaveBeenCalledTimes(1);
		expect(mocks.archiveChat).toHaveBeenCalledWith('test-token', 'second');
	});

	it('finishes a deletion during refresh and does not delete an undone chat', async () => {
		queueChatAction('keep', 'delete', t);
		notice(0).componentProps.onUndo();
		queueChatAction('remove', 'delete', t);
		window.dispatchEvent(new Event('pagehide'));
		expect(mocks.deleteChat).toHaveBeenCalledWith('test-token', 'remove');
		await vi.waitFor(() => expect(get(pendingChatActions).size).toBe(0));
		expect(mocks.deleteChat).toHaveBeenCalledTimes(1);
		expect(Object.keys(sessionStorage).filter(k => k.startsWith('wangh:delete:'))).toEqual([]);
	});

	it('finishes only the current user’s interrupted deletion after reloading', async () => {
		sessionStorage.setItem('wangh:delete:owner-a:mine', '1');
		sessionStorage.setItem('wangh:delete:owner-b:theirs', '1');
		resumeChatDeletions('owner-a', t);
		await vi.waitFor(() => expect(get(pendingChatActions).size).toBe(0));
		expect(mocks.deleteChat.mock.calls).toEqual([['test-token', 'mine']]);
		expect(sessionStorage['wangh:delete:owner-b:theirs']).toBe('1');
	});

	it('commits a dismissed notification once and refreshes its originating list', async () => {
		const onCommitted = vi.fn();
		queueChatAction('modal-chat', 'delete', t, { onCommitted });
		expect(mocks.deleteChat).not.toHaveBeenCalled();
		notice(0).componentProps.onClose();
		notice(0).onDismiss();
		notice(0).onAutoClose();
		await vi.waitFor(() => expect(get(pendingChatActions).size).toBe(0));
		expect(mocks.deleteChat).toHaveBeenCalledTimes(1);
		expect(mocks.deleteChat).toHaveBeenCalledWith('test-token', 'modal-chat');
		expect(onCommitted).toHaveBeenCalledOnce();
	});

	it('restores a failed deletion and continues the next queued action', async () => {
		mocks.deleteChat.mockRejectedValueOnce(new Error('offline'));
		queueChatAction('failed', 'delete', t);
		queueChatAction('next', 'delete', t);
		notice(0).onAutoClose();
		notice(1).onAutoClose();
		await vi.waitFor(() => expect(get(pendingChatActions).size).toBe(0));
		expect(mocks.error).toHaveBeenCalledWith('Failed to delete chat.');
		expect(mocks.deleteChat.mock.calls.map((call) => call[1])).toEqual(['failed', 'next']);
	});

	it('leaves the current chat immediately and can view an archived chat', () => {
		chatId.set('current');
		queueChatAction('current', 'archive', t);
		expect(mocks.goto).toHaveBeenCalledWith('/');
		notice(0).componentProps.onView();
		expect(mocks.goto).toHaveBeenCalledWith('/c/current');
		notice(0).componentProps.onUndo();
		expect(mocks.archiveChat).not.toHaveBeenCalled();
	});

	it('lets the resident conversation clear the active deletion before committing', () => {
		chatId.set('current');
		window.addEventListener('wangh:new-chat', event => {
			expect((event as CustomEvent).detail).toEqual({ deletedChatId: 'current' });
			event.preventDefault();
			chatId.set('');
		});
		queueChatAction('current', 'delete', t);
		expect(get(chatId)).toBe('');
		expect(mocks.goto).not.toHaveBeenCalled();
		expect(mocks.deleteChat).not.toHaveBeenCalled();
	});

	it('goes home when the active deletion has no resident conversation listener', () => {
		chatId.set('current');
		queueChatAction('current', 'delete', t);
		expect(mocks.goto).toHaveBeenCalledWith('/');
	});

	it('keeps a committed deletion out of the list when tag refresh fails', async () => {
		const chat = { id: 'deleted', title: 'Chat', updated_at: 0, created_at: 0 };
		chats.set([chat]);
		pinnedChats.set([chat]);
		mocks.tags.mockRejectedValueOnce(new Error('offline'));
		queueChatAction(chat.id, 'delete', t);
		notice(0).onAutoClose();
		await vi.waitFor(() => expect(get(pendingChatActions).size).toBe(0));
		expect(get(chats)).toEqual([]);
		expect(get(pinnedChats)).toEqual([]);
		expect(mocks.error).toHaveBeenCalledWith('Failed to refresh chats.');
	});

	it('removes only the committed rows without resetting history, pagination or folder lists', async () => {
		const history = Array.from({ length: 120 }, (_, index) => ({
			id: `chat-${index}`, title: `Chat ${index}`, updated_at: index, created_at: index
		}));
		chats.set(history);
		pinnedChats.set([history[70], history[80]]);
		currentChatPage.set(2);
		const removed = vi.fn();
		const refresh = vi.fn();
		window.addEventListener('wangh:chat-removed', removed);
		window.addEventListener('wangh:sidebar-refresh', refresh);
		queueChatAction('chat-70', 'delete', t);
		queueChatAction('chat-80', 'archive', t);
		expect(get(chats)).toEqual(history);
		notice(0).onAutoClose();
		notice(1).onAutoClose();
		await vi.waitFor(() => expect(get(pendingChatActions).size).toBe(0));
		expect(get(chats)).toEqual(history.filter(chat => !['chat-70', 'chat-80'].includes(chat.id)));
		expect(get(pinnedChats)).toEqual([]);
		expect(get(currentChatPage)).toBe(2);
		expect(mocks.list).not.toHaveBeenCalled();
		expect(mocks.pinned).not.toHaveBeenCalled();
		expect(refresh).not.toHaveBeenCalled();
		expect(removed.mock.calls.map(([event]) => event.detail.chatId)).toEqual(['chat-70', 'chat-80']);
	});

	it('shows completed bulk operations without claiming a permanent deletion is undoable', () => {
		showChatActionToast('delete', t, { all: true });
		expect(notice(0).componentProps.message).toBe('All chats deleted');
		expect(notice(0).componentProps.onUndo).toBeUndefined();
		notice(0).componentProps.onClose();
		expect(mocks.dismiss).toHaveBeenCalledWith(1);
		expect(mocks.deleteChat).not.toHaveBeenCalled();
	});
});
