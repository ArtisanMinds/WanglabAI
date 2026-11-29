import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { get } from 'svelte/store';

const mocks = vi.hoisted(() => ({ states: vi.fn() }));
vi.mock('$lib/apis/chats', () => ({ getChatStates: mocks.states }));
vi.mock('$lib/stores', async () => {
	const { writable } = await import('svelte/store');
	return {
		user: writable(null),
		chatId: writable(''),
		chatTitle: writable(''),
		chats: writable([]),
		pinnedChats: writable([]),
		chatTitleUpdates: writable({}),
		chatUpdatedAtUpdates: writable({}),
		activeChatIds: writable(new Set()),
		chatAttention: writable({})
	};
});
import {
	activeChatIds,
	chatAttention,
	chatId,
	chats,
	chatTitle,
	chatTitleUpdates,
	chatUpdatedAtUpdates,
	pinnedChats,
	user
} from '$lib/stores';
import {
	applyChatActivity,
	applyChatOutcome,
	applyChatTitle,
	applyChatUpdatedAt,
	chatCompletionOutcome,
	chatIndicator,
	isLocatedPastLoaded,
	markChatSeen,
	reconcileChatStates,
	resetChatState,
	watchChatState,
	withChatRecency,
	withLocatedChat
} from './chatState';
import { getTimeRange } from './chatTime';

beforeEach(() => {
	vi.useFakeTimers();
	vi.setSystemTime(new Date('2026-09-12T09:00:00Z'));
	vi.clearAllMocks();
	vi.stubGlobal('localStorage', { token: 'token' });
	vi.stubGlobal('document', { visibilityState: 'visible' });
	user.set({ id: 'owner' } as never);
	chatId.set('chat');
	chatTitle.set('New Chat');
	chats.set([{ id: 'chat', title: 'New Chat' }] as never);
	pinnedChats.set([{ id: 'pinned', title: 'New Chat' }] as never);
	mocks.states.mockResolvedValue({ chats: [] });
});
afterEach(() => {
	resetChatState();
	vi.useRealTimers();
	vi.unstubAllGlobals();
});

describe('conversation state synchronization', () => {
	it('reveals a missing conversation without changing pagination or duplicating a loaded row', () => {
		const loaded = [{ id: 'recent', updated_at: 30 }, { id: 'older', updated_at: 10 }];
		const located = { id: 'current', updated_at: 20 };
		expect(withLocatedChat(loaded, located).map(chat => chat.id)).toEqual(['recent', 'current', 'older']);
		expect(loaded).toHaveLength(2);
		expect(withLocatedChat(loaded, loaded[0])).toBe(loaded);
		expect(withLocatedChat(loaded, { id: 'oldest', updated_at: 5 }).at(-1)?.id).toBe('oldest');
	});

	it('marks a located row after the loaded pages as a jump until its own page arrives', () => {
		const loaded = [{ id: 'recent', updated_at: 30 }, { id: 'older', updated_at: 10 }];
		const oldest = { id: 'oldest', updated_at: 5 };
		expect(isLocatedPastLoaded(loaded, withLocatedChat(loaded, oldest), 'oldest', false)).toBe(true);
		expect(isLocatedPastLoaded(loaded, withLocatedChat(loaded, oldest), 'oldest', true)).toBe(false);
		expect(isLocatedPastLoaded(loaded, withLocatedChat(loaded, { id: 'current', updated_at: 20 }), 'current', false)).toBe(false);
		const arrived = [...loaded, { id: 'between', updated_at: 8 }, oldest];
		expect(isLocatedPastLoaded(arrived, withLocatedChat(arrived, oldest), 'oldest', false)).toBe(false);
		const active = withChatRecency(withLocatedChat(loaded, oldest), { oldest: 40 });
		expect(isLocatedPastLoaded(loaded, active, 'oldest', false)).toBe(false);
		expect(isLocatedPastLoaded(loaded, loaded, undefined, false)).toBe(false);
	});

	it('repairs millisecond activity and stale bucket labels without requiring a newer response', () => {
		const now = Date.now();
		const list = [{ id: 'chat', updated_at: now, time_range: 'Previous 7 days' }];
		applyChatUpdatedAt('chat', now);
		expect(withChatRecency(list, get(chatUpdatedAtUpdates))[0]).toMatchObject({
			updated_at: now / 1000, time_range: 'Today'
		});
		expect(withChatRecency([{ ...list[0], updated_at: now / 1000 }], {})[0].time_range).toBe('Today');
	});

	it('groups yesterday correctly across month and year boundaries and tolerates clock skew', () => {
		const now = new Date(2027, 0, 1, 0, 30).getTime();
		expect(getTimeRange(new Date(2026, 11, 31, 23, 30).getTime() / 1000, now)).toBe('Yesterday');
		expect(getTimeRange((now + 60_000) / 1000, now)).toBe('Today');
	});

	it('moves an accepted conversation into today without changing its creation time or reloading lists', () => {
		const now = Date.now() / 1000;
		const list = [
			{ id: 'newer', title: 'Today', created_at: now - 100, updated_at: now - 100, time_range: 'Today' },
			{ id: 'chat', title: 'Yesterday', created_at: now - 90000, updated_at: now - 90000, time_range: 'Yesterday' }
		];
		applyChatUpdatedAt('chat', now);
		const visible = withChatRecency(list, get(chatUpdatedAtUpdates));
		expect(visible.map(chat => chat.id)).toEqual(['chat', 'newer']);
		expect(visible[0]).toMatchObject({ created_at: now - 90000, updated_at: now, time_range: 'Today' });
		expect(list[1].updated_at).toBe(now - 90000);
		expect(mocks.states).not.toHaveBeenCalled();
	});

	it('retains folder and pinned membership and ignores older list and polling timestamps', async () => {
		const now = Date.now() / 1000;
		applyChatUpdatedAt('chat', now);
		mocks.states.mockResolvedValue({ chats: [{ id: 'chat', title: 'Saved', active: false, updated_at: now - 90000 }] });
		reconcileChatStates(['chat']);
		await vi.advanceTimersByTimeAsync(0);
		const item = { id: 'chat', folder_id: 'folder-a', pinned: true, updated_at: now - 90000 };
		expect(withChatRecency([item], get(chatUpdatedAtUpdates))[0]).toMatchObject({
			id: 'chat', folder_id: 'folder-a', pinned: true, updated_at: now
		});
		expect(withChatRecency([], get(chatUpdatedAtUpdates))).toEqual([]);
	});

	it('opening an old conversation or receiving its title does not make it recent', async () => {
		const old = Date.now() / 1000 - 90000;
		const list = [{ id: 'chat', updated_at: old, time_range: 'Yesterday' }];
		mocks.states.mockResolvedValue({ chats: [{ id: 'chat', title: 'Saved', active: false, updated_at: old }] });
		watchChatState('chat', 'Saved');
		await vi.advanceTimersByTimeAsync(0);
		applyChatTitle('chat', 'Renamed');
		expect(withChatRecency(list, get(chatUpdatedAtUpdates))).toBe(list);
	});

	it('updates the header and sidebar immediately without a list reload', () => {
		applyChatTitle('chat', 'Generated title');
		applyChatTitle('pinned', 'Pinned title');
		expect(get(chatTitle)).toBe('Generated title');
		expect(get(chats)[0].title).toBe('Generated title');
		expect(get(pinnedChats)[0].title).toBe('Pinned title');
		expect(mocks.states).not.toHaveBeenCalled();
	});

	it('does not let an older request replace a newer title or running event', async () => {
		let resolve;
		mocks.states.mockReturnValue(
			new Promise((done) => {
				resolve = done;
			})
		);
		reconcileChatStates(['chat']);
		await vi.advanceTimersByTimeAsync(0);
		applyChatTitle('chat', 'New title');
		applyChatActivity('chat', true);
		resolve({ chats: [{ id: 'chat', title: 'New Chat', active: false }] });
		await vi.advanceTimersByTimeAsync(0);
		expect(get(chatTitle)).toBe('New title');
		expect(get(activeChatIds).has('chat')).toBe(true);
	});

	it('recovers a missed title event and stops requests after the conversation settles', async () => {
		mocks.states
			.mockResolvedValueOnce({ chats: [{ id: 'chat', title: 'New Chat', active: false }] })
			.mockResolvedValueOnce({ chats: [{ id: 'chat', title: 'Saved title', active: false }] });
		watchChatState('chat', 'New Chat');
		await vi.advanceTimersByTimeAsync(1500);
		expect(get(chatTitle)).toBe('Saved title');
		expect(get(chats)[0].title).toBe('Saved title');
		await vi.advanceTimersByTimeAsync(120000);
		expect(mocks.states).toHaveBeenCalledTimes(2);
	});

	it('discards responses and status tracking from the previous signed-in user', async () => {
		let resolve;
		mocks.states.mockReturnValue(
			new Promise((done) => {
				resolve = done;
			})
		);
		watchChatState('chat', 'New Chat');
		await vi.advanceTimersByTimeAsync(0);
		const signal = mocks.states.mock.calls[0][2];
		user.set({ id: 'another-owner' } as never);
		resetChatState();
		resolve({ chats: [{ id: 'chat', title: 'Private title', active: true }] });
		await vi.advanceTimersByTimeAsync(60000);
		expect(signal.aborted).toBe(true);
		expect(get(chatTitleUpdates)).toEqual({});
		expect(get(chatUpdatedAtUpdates)).toEqual({});
		expect(get(activeChatIds).size).toBe(0);
		expect(mocks.states).toHaveBeenCalledTimes(1);
	});

	it('merges simultaneous refreshes and pauses background requests while hidden', async () => {
		const visibility = { visibilityState: 'hidden' };
		vi.stubGlobal('document', visibility);
		reconcileChatStates(['chat']);
		reconcileChatStates(['chat', 'pinned']);
		await vi.advanceTimersByTimeAsync(30000);
		expect(mocks.states).not.toHaveBeenCalled();
		visibility.visibilityState = 'visible';
		reconcileChatStates(['chat']);
		await vi.advanceTimersByTimeAsync(0);
		expect(mocks.states).toHaveBeenCalledTimes(1);
		expect(mocks.states.mock.calls[0][1]).toEqual(['chat', 'pinned']);
	});

	it('only applies requested IDs and removes an expired running indicator', async () => {
		applyChatActivity('chat', true);
		mocks.states.mockResolvedValue({
			chats: [
				{ id: 'chat', title: 'Saved title', active: false },
				{ id: 'unrequested', title: 'Unrelated title', active: true }
			]
		});
		reconcileChatStates(['chat']);
		await vi.advanceTimersByTimeAsync(0);
		expect(get(activeChatIds).size).toBe(0);
		expect(get(chatTitleUpdates).unrequested).toBeUndefined();
	});
});

describe('sidebar run outcome', () => {
	it('classifies finished completions like the notification toast', () => {
		expect(chatCompletionOutcome({ finish_reason: 'stop' })).toBe('done');
		expect(chatCompletionOutcome({ choices: [{ finish_reason: 'aborted' }] })).toBe('cancelled');
		expect(chatCompletionOutcome({ finish_reason: 'cancelled' })).toBe('cancelled');
		expect(chatCompletionOutcome({ finish_reason: 'error' })).toBe('failed');
		expect(chatCompletionOutcome({ finish_reason: 'blocked' })).toBe('failed');
		expect(chatCompletionOutcome({ error: { content: 'upstream 502' } })).toBe('failed');
		expect(chatCompletionOutcome(null)).toBe('done');
	});

	it('marks background conversations until they are opened, and never the open one', () => {
		applyChatOutcome('background', 'done');
		applyChatOutcome('broken', 'failed');
		applyChatOutcome('chat', 'failed');
		applyChatOutcome('stopped', 'cancelled');
		expect(get(chatAttention)).toEqual({ background: 'unread', broken: 'failed' });
		applyChatOutcome('broken', 'done');
		expect(get(chatAttention).broken).toBe('unread');
		applyChatOutcome('background', 'cancelled');
		markChatSeen('broken');
		expect(get(chatAttention)).toEqual({});
	});

	it('shows one indicator with running over failed over unread', () => {
		expect(chatIndicator(true, 'failed')).toBe('running');
		expect(chatIndicator(false, 'failed')).toBe('failed');
		expect(chatIndicator(false, 'unread')).toBe('unread');
		expect(chatIndicator(false, undefined)).toBeNull();
	});

	it('forgets marks of the previous signed-in user', () => {
		applyChatOutcome('background', 'failed');
		resetChatState();
		expect(get(chatAttention)).toEqual({});
	});
});
