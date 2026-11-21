import { get, writable } from 'svelte/store';
import { toast } from 'svelte-sonner';
import { goto } from '$app/navigation';
import { archiveChatById, deleteAllChats, deleteChatById, getAllTags } from '$lib/apis/chats';
import { chatId, chats, currentChatPage, pinnedChats, scrollPaginationEnabled, tags, user } from '$lib/stores';
import ChatActionToast from '$lib/components/ChatActionToast.svelte';

type Action = 'archive' | 'delete';
type Translate = (key: string, values?: Record<string, unknown>) => string;
type NoticeOptions = {
	all?: boolean;
	title?: string;
	onUndo?: () => void;
	onView?: () => void;
	onClose?: () => void;
};

export const pendingChatActions = writable<ReadonlySet<string>>(new Set());
export const confirmedChatDeletions = writable<ReadonlySet<string>>(new Set());
export type ChatRemoval = { chatIds: string[]; action: Action; all?: boolean };
type ChatDeletion = Omit<ChatRemoval, 'action'> & { owner: string };

const DELETION_CHANNEL = 'wangh:chat-deletions';
let deletionChannel: BroadcastChannel | null = null;
let authenticatedTab: { owner: string; token: string } | null = null;
let tagRefreshRevision = 0;

export function chatListRequest() {
	const owner = get(user)?.id;
	const token = authenticatedTab?.token ?? localStorage.token;
	const tagsRevision = tagRefreshRevision;
	const isCurrent = () => accountIsCurrent(owner, token);
	return {
		token,
		isCurrent,
		areTagsCurrent: () => isCurrent() && tagsRevision === tagRefreshRevision,
		filter<T extends { id: string }>(list: T[]) {
			const removed = get(confirmedChatDeletions);
			return list.filter(chat => !removed.has(chat.id));
		}
	};
}

function accountIsCurrent(owner: string | undefined, token: string) {
	return Boolean(owner && token && owner === get(user)?.id && token === localStorage.token &&
		(!deletionChannel || (authenticatedTab?.owner === owner && authenticatedTab.token === token)));
}

export function listenForChatDeletions(t: Translate) {
	const channel = new BroadcastChannel(DELETION_CHANNEL);
	deletionChannel = channel;
	let previousOwner: string | undefined;
	const unsubscribe = user.subscribe(session => {
		if (previousOwner === session?.id) return;
		previousOwner = session?.id;
		authenticatedTab = session ? { owner: session.id, token: localStorage.token } : null;
		pendingChatActions.set(new Set());
		confirmedChatDeletions.set(new Set());
		if (session) resumeChatDeletions(session.id, t);
	});
	channel.onmessage = ({ data }: MessageEvent<ChatDeletion>) => {
		const token = authenticatedTab?.token;
		if (!token || !data || !accountIsCurrent(data.owner, token)) return;
		applyRemoval({ chatIds: data.chatIds, action: 'delete', all: data.all });
		void refreshChatTags(data.owner, token, t);
	};
	return () => {
		unsubscribe();
		channel.close();
		deletionChannel = null;
		authenticatedTab = null;
	};
}

function publishDeletion(deletion: ChatDeletion) {
	const channel = deletionChannel ?? new BroadcastChannel(DELETION_CHANNEL);
	channel.postMessage(deletion);
	if (!deletionChannel) channel.close();
}

function applyRemoval(detail: ChatRemoval) {
	const ids = new Set(detail.chatIds);
	if (ids.size === 0) return;
	if (detail.action === 'delete') confirmedChatDeletions.update(current => new Set([...current, ...ids]));
	chats.update(list => list?.filter(chat => !ids.has(chat.id)));
	pinnedChats.update(list => list.filter(chat => !ids.has(chat.id)));
	if (detail.all) {
		if (!get(chats)?.length) currentChatPage.set(1);
		scrollPaginationEnabled.set(true);
	}
	window.dispatchEvent(new CustomEvent<ChatRemoval>('wangh:chat-removed', { detail }));
	const active = get(chatId);
	if (detail.action === 'delete' && ids.has(active)) leaveCurrentChat(active);
}

async function refreshChatTags(owner: string, token: string, t: Translate) {
	const revision = ++tagRefreshRevision;
	try {
		const allTags = await getAllTags(token);
		if (revision === tagRefreshRevision && accountIsCurrent(owner, token)) tags.set(allTags);
	} catch {
		if (revision === tagRefreshRevision && accountIsCurrent(owner, token)) toast.error(t('Failed to refresh chats.'));
	}
}

function leaveCurrentChat(id: string) {
	if (window.dispatchEvent(new CustomEvent('wangh:new-chat', {
		cancelable: true, detail: { deletedChatId: id }
	}))) void goto('/');
}

export async function deleteAllChatHistory(t: Translate) {
	const owner = get(user)?.id;
	const token = localStorage.token;
	if (!owner || !accountIsCurrent(owner, token)) return;
	let chatIds: string[];
	try {
		const deleted = await deleteAllChats(token);
		if (!Array.isArray(deleted)) throw new Error('Chat action was not applied');
		chatIds = deleted;
	} catch {
		if (accountIsCurrent(owner, token)) toast.error(t('Failed to delete chat.'));
		return;
	}
	publishDeletion({ owner, chatIds, all: true });
	if (!accountIsCurrent(owner, token)) return;
	applyRemoval({ chatIds, action: 'delete', all: true });
	showChatActionToast('delete', t, { all: true });
	void refreshChatTags(owner, token, t);
}

// The tab stores ids only. An interrupted deletion is replayed only for its owner.
const deletionKey = (owner: string, id = '') => `wangh:delete:${encodeURIComponent(owner)}:${id}`;

export function resumeChatDeletions(owner: string, t: Translate) {
	if (owner !== get(user)?.id) return;
	const prefix = deletionKey(owner);
	for (const key of Object.keys(sessionStorage)) {
		if (key.startsWith(prefix)) scheduleChatAction(key.slice(prefix.length), 'delete', t, {}, true);
	}
}

function release(id: string) {
	pendingChatActions.update((current) => {
		const next = new Set(current);
		next.delete(id);
		return next;
	});
}

export function showChatActionToast(action: Action, t: Translate, options: NoticeOptions = {}) {
	const message = options.all
		? (action === 'delete' ? t('All chats deleted') : t('All chats archived'))
		: (action === 'delete' ? t('Deleted chat') : t('Archived chat'));
	const toastId = toast.custom(ChatActionToast, {
		class: 'chat-action-toast',
		position: 'top-center',
		duration: 5000,
		componentProps: {
			action,
			message,
			title: options.title,
			onView: options.onView,
			onUndo: options.onUndo ? () => {
				options.onUndo!();
				toast.dismiss(toastId);
			} : undefined,
			onClose: () => {
				options.onClose?.();
				toast.dismiss(toastId);
			}
		},
		onAutoClose: options.onClose,
		onDismiss: options.onClose
	});
	return toastId;
}

/** The undo window survives navigation; only committed actions reach the API. */
export function queueChatAction(
	id: string,
	action: Action,
	t: Translate,
	options: { title?: string; onCommitted?: () => void | Promise<void> } = {}
) {
	scheduleChatAction(id, action, t, options, false);
}

function scheduleChatAction(
	id: string, action: Action, t: Translate,
	options: { title?: string; onCommitted?: () => void | Promise<void> }, resume: boolean
) {
	const owner = get(user)?.id;
	const token = localStorage.token;
	if (!owner || !accountIsCurrent(owner, token) || get(pendingChatActions).has(id)) return;
	const key = action === 'delete' ? deletionKey(owner, id) : null;
	if (key) sessionStorage.setItem(key, '1');
	pendingChatActions.update((current) => new Set([...current, id]));
	if (get(chatId) === id) {
		if (action === 'delete') leaveCurrentChat(id);
		else void goto('/');
	}
	let pending = true;
	const commit = () => {
		if (!pending) return;
		pending = false;
		window.removeEventListener('pagehide', commit);
		if (!accountIsCurrent(owner, token)) return;
		void (async () => {
			try {
				const result = await (action === 'delete' ? deleteChatById : archiveChatById)(token, id);
				if (!result) throw new Error('Chat action was not applied');
			} catch {
				if (!accountIsCurrent(owner, token)) return;
				if (key) sessionStorage.removeItem(key);
				release(id);
				toast.error(t(action === 'delete' ? 'Failed to delete chat.' : 'Failed to archive chat.'));
				return;
			}
			if (key) sessionStorage.removeItem(key);
			if (action === 'delete') publishDeletion({ owner, chatIds: [id] });
			if (!accountIsCurrent(owner, token)) return;
			applyRemoval({ chatIds: [id], action });
			try {
				await Promise.all([
					refreshChatTags(owner, token, t),
					options.onCommitted?.()
				]);
			} catch {
				if (accountIsCurrent(owner, token)) toast.error(t('Failed to refresh chats.'));
			} finally {
				if (accountIsCurrent(owner, token)) release(id);
			}
		})();
	};
	if (resume) { commit(); return; }
	if (action === 'delete') window.addEventListener('pagehide', commit, { once: true });
	showChatActionToast(action, t, {
		title: options.title,
		onClose: commit,
		onView: action === 'archive' ? () => { void goto(`/c/${encodeURIComponent(id)}`); } : undefined,
		onUndo: () => {
			if (!pending) return;
			pending = false;
			window.removeEventListener('pagehide', commit);
			if (key) sessionStorage.removeItem(key);
			if (accountIsCurrent(owner, token)) release(id);
		}
	});
}
