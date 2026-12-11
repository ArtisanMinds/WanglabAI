import { get } from 'svelte/store';
import { getChatStates } from '$lib/apis/chats';
import { chatTimestampSeconds, getTimeRange } from './chatTime';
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

const placeholderTitles = new Set(['', 'New Chat', 'New Conversation', '\u65b0\u5bf9\u8bdd']);

/** Show an unnamed chat in the user's language; named chats keep their own title. */
export function displayChatTitle(title: string | null | undefined, newChat: string): string {
	return title == null || placeholderTitles.has(title.trim()) ? newChat : title;
}
const titleRetryDelays = [1500, 3000, 6000, 10000, 15000, 30000];
const titleRevisions = new Map<string, number>();
const activityRevisions = new Map<string, number>();
const watched = new Map<string, { titleUntil: number; checks: number }>();
const due = new Map<string, number>();
let revision = 0;
let timer: ReturnType<typeof setTimeout> | null = null;
let request: AbortController | null = null;

export function applyChatUpdatedAt(id: string, updatedAt: number) {
	updatedAt = chatTimestampSeconds(updatedAt);
	if (!id || !Number.isFinite(updatedAt) || updatedAt <= 0) return;
	if ((get(chatUpdatedAtUpdates)[id] ?? 0) >= updatedAt) return;
	chatUpdatedAtUpdates.update((times) => ({ ...times, [id]: updatedAt }));
}

/** Merge accepted activity into a list without letting older requests undo it. */
export function withChatRecency<T extends { id: string; updated_at?: number; time_range?: string }>(
	list: T[],
	times: Record<string, number>,
	now = Date.now()
): (T & { updated_at: number; time_range: string })[] {
	let changed = false;
	let recencyChanged = false;
	const updated = list.map((chat) => {
		const updatedAt = Math.max(chatTimestampSeconds(times[chat.id]), chatTimestampSeconds(chat.updated_at));
		const timeRange = getTimeRange(updatedAt, now);
		if (updatedAt === chat.updated_at && timeRange === chat.time_range) {
			return chat as T & { updated_at: number; time_range: string };
		}
		changed = true;
		if (updatedAt !== chat.updated_at) recencyChanged = true;
		return { ...chat, updated_at: updatedAt, time_range: timeRange };
	});
	if (recencyChanged) return updated.sort((a, b) => b.updated_at - a.updated_at);
	// The original rows already have both computed fields when no row changed.
	return changed ? updated : (list as typeof updated);
}

/** Include the located entry without changing loaded-page counts or duplicating rows. */
export function withLocatedChat<T extends { id: string; updated_at?: number }>(list: T[], located: T | null): T[] {
	if (!located || list.some(chat => chat.id === located.id)) return list;
	const index = list.findIndex(chat => (chat.updated_at ?? 0) < (located.updated_at ?? 0));
	const merged = [...list];
	merged.splice(index < 0 ? list.length : index, 0, located);
	return merged;
}

/** The located row trails the loaded pages while the pages before it are still unloaded. */
export function isLocatedPastLoaded(loaded: { id: string }[], visible: { id: string }[], locatedId: string | undefined, complete: boolean): boolean {
	return !complete && !!locatedId && visible.at(-1)?.id === locatedId && !loaded.some(chat => chat.id === locatedId);
}

export function applyChatTitle(id: string, title: string) {
	if (!id || typeof title !== 'string') return;
	titleRevisions.set(id, ++revision);
	if (!placeholderTitles.has(title.trim())) {
		const watch = watched.get(id);
		if (watch) watch.titleUntil = 0;
	}
	if (get(chatTitleUpdates)[id] !== title) {
		chatTitleUpdates.update((titles) => ({ ...titles, [id]: title }));
		chats.update((list) =>
			list?.some((chat) => chat.id === id && chat.title !== title)
				? list.map((chat) => (chat.id === id ? { ...chat, title } : chat))
				: list
		);
		pinnedChats.update((list) =>
			list.some((chat) => chat.id === id && chat.title !== title)
				? list.map((chat) => (chat.id === id ? { ...chat, title } : chat))
				: list
		);
	}
	if (get(chatId) === id && get(chatTitle) !== title) chatTitle.set(title);
}

export function applyChatActivity(id: string, active: boolean) {
	if (!id || typeof active !== 'boolean') return;
	activityRevisions.set(id, ++revision);
	if (get(activeChatIds).has(id) !== active) {
		activeChatIds.update((ids) => {
			const next = new Set(ids);
			if (active) next.add(id);
			else next.delete(id);
			return next;
		});
	}
	if (active && !watched.has(id)) watched.set(id, { titleUntil: 0, checks: 0 });
	if (active) enqueue([id], 15000);
}

export type ChatRunOutcome = 'done' | 'failed' | 'cancelled';
export type ChatIndicator = 'running' | 'failed' | 'unread';

/** Classify a finished `chat:completion` payload. */
export function chatCompletionOutcome(data: {
	error?: unknown;
	finish_reason?: string;
	choices?: { finish_reason?: string }[];
} | null | undefined): ChatRunOutcome {
	const reason = data?.finish_reason ?? data?.choices?.[0]?.finish_reason;
	if (reason === 'aborted' || reason === 'cancelled') return 'cancelled';
	return Boolean(data?.error) || reason === 'error' || reason === 'blocked' ? 'failed' : 'done';
}

function setChatAttention(id: string, mark: 'failed' | 'unread' | undefined) {
	if (get(chatAttention)[id] === mark) return;
	chatAttention.update((marks) => {
		const next = { ...marks };
		if (mark) next[id] = mark;
		else delete next[id];
		return next;
	});
}

/** Remember a finished run for the sidebar. The open conversation and cancelled runs need no reminder. */
export function applyChatOutcome(id: string, outcome: ChatRunOutcome) {
	if (!id) return;
	if (outcome === 'cancelled' || id === get(chatId)) setChatAttention(id, undefined);
	else setChatAttention(id, outcome === 'failed' ? 'failed' : 'unread');
}

/** Clear the finished-run reminder once the conversation is opened. */
export function markChatSeen(id: string) {
	if (id && get(chatAttention)[id] !== undefined) setChatAttention(id, undefined);
}

/** One sidebar indicator per conversation: running > failed > unread. */
export function chatIndicator(running: boolean, mark: 'failed' | 'unread' | undefined): ChatIndicator | null {
	return running ? 'running' : mark ?? null;
}

export function watchChatState(id: string, title: string) {
	if (!id) return;
	const previous = watched.get(id);
	watched.set(id, {
		titleUntil: placeholderTitles.has(title.trim())
			? previous?.titleUntil || Date.now() + 125000
			: 0,
		checks: previous?.checks ?? 0
	});
	enqueue([id]);
}

export function reconcileChatStates(ids?: string[]) {
	enqueue(
		ids ?? [
			get(chatId),
			...watched.keys(),
			...get(activeChatIds),
			...(get(chats) ?? []).map((chat) => chat.id),
			...get(pinnedChats).map((chat) => chat.id)
		]
	);
}

function enqueue(ids: string[], delay = 0) {
	if (!get(user)?.id) return;
	for (const id of ids) {
		if (id) due.set(id, Math.min(due.get(id) ?? Infinity, Date.now() + delay));
	}
	arm();
}

function arm() {
	if (timer !== null) clearTimeout(timer);
	timer = null;
	if (
		request ||
		!due.size ||
		typeof document === 'undefined' ||
		document.visibilityState === 'hidden'
	)
		return;
	const nextAt = Math.min(...due.values());
	timer = setTimeout(
		() => {
			timer = null;
			void sync();
		},
		Math.max(0, nextAt - Date.now())
	);
}

async function sync() {
	const owner = get(user)?.id;
	if (!owner || request) return;
	const ids = [...due]
		.filter(([, at]) => at <= Date.now())
		.slice(0, 256)
		.map(([id]) => id);
	if (!ids.length) {
		arm();
		return;
	}
	ids.forEach((id) => due.delete(id));
	const startedAtRevision = revision;
	const controller = new AbortController();
	request = controller;
	const timeout = setTimeout(() => controller.abort(), 15000);
	try {
		const result = await getChatStates(localStorage.token, ids, controller.signal);
		if (controller.signal.aborted || owner !== get(user)?.id) return;
		const requested = new Set(ids);
		const received = new Set<string>();
		for (const state of result.chats) {
			if (!requested.has(state.id)) continue;
			received.add(state.id);
			applyChatUpdatedAt(state.id, state.updated_at);
			if ((titleRevisions.get(state.id) ?? 0) <= startedAtRevision)
				applyChatTitle(state.id, state.title);
			if ((activityRevisions.get(state.id) ?? 0) <= startedAtRevision)
				applyChatActivity(state.id, state.active);
		}
		for (const id of ids) {
			if (
				!received.has(id) &&
				Math.max(titleRevisions.get(id) ?? 0, activityRevisions.get(id) ?? 0) <= startedAtRevision
			) {
				watched.delete(id);
				applyChatActivity(id, false);
			}
		}
	} catch (error) {
		if (!controller.signal.aborted)
			console.debug('Could not synchronize conversation state', error);
	} finally {
		clearTimeout(timeout);
		if (request === controller) {
			request = null;
			for (const id of ids) {
				const watch = watched.get(id);
				if (!watch) continue;
				if (watch.titleUntil > Date.now()) {
					const delay = titleRetryDelays[Math.min(watch.checks++, titleRetryDelays.length - 1)];
					enqueue([id], delay);
				} else if (get(activeChatIds).has(id)) enqueue([id], 15000);
				else {
					watched.delete(id);
					due.delete(id);
				}
			}
			arm();
		}
	}
}

export function resetChatState() {
	request?.abort();
	request = null;
	if (timer !== null) clearTimeout(timer);
	timer = null;
	due.clear();
	watched.clear();
	titleRevisions.clear();
	activityRevisions.clear();
	chatTitleUpdates.set({});
	chatUpdatedAtUpdates.set({});
	activeChatIds.set(new Set());
	chatAttention.set({});
}
