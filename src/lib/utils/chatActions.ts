import { get, writable } from 'svelte/store';
import { toast } from 'svelte-sonner';
import { goto } from '$app/navigation';
import { archiveChatById, deleteChatById, getAllTags } from '$lib/apis/chats';
import { chatId, chats, pinnedChats, tags, user } from '$lib/stores';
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
// The tab stores ids only. An interrupted deletion is replayed only for its owner.
const deletionKey = (owner: string, id = '') => `wangh:delete:${encodeURIComponent(owner)}:${id}`;

export function resumeChatDeletions(owner: string, t: Translate) {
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
	if (get(pendingChatActions).has(id)) return;
	const owner = get(user)?.id;
	const key = action === 'delete' && owner ? deletionKey(owner, id) : null;
	if (key) sessionStorage.setItem(key, '1');
	pendingChatActions.update((current) => new Set([...current, id]));
	if (get(chatId) === id) {
		const handled = action === 'delete' && !window.dispatchEvent(new CustomEvent('wangh:new-chat', {
			cancelable: true, detail: { deletedChatId: id }
		}));
		if (!handled) void goto('/');
	}
	const token = localStorage.token;
	let pending = true;
	const commit = () => {
		if (!pending) return;
		pending = false;
		window.removeEventListener('pagehide', commit);
		void (async () => {
			try {
				const result = await (action === 'delete' ? deleteChatById : archiveChatById)(token, id);
				if (!result) throw new Error('Chat action was not applied');
			} catch {
				if (key) sessionStorage.removeItem(key);
				release(id);
				if (owner !== get(user)?.id) return;
				toast.error(t(action === 'delete' ? 'Failed to delete chat.' : 'Failed to archive chat.'));
				return;
			}
			if (key) sessionStorage.removeItem(key);
			if (owner !== get(user)?.id) { release(id); return; }
			chats.update((list) => list?.filter((chat) => chat.id !== id));
			pinnedChats.update((list) => list?.filter((chat) => chat.id !== id));
			window.dispatchEvent(new CustomEvent('wangh:chat-removed', { detail: { chatId: id, action } }));
			try {
				const [allTags] = await Promise.all([
					getAllTags(token),
					options.onCommitted?.()
				]);
				tags.set(allTags);
			} catch {
				toast.error(t('Failed to refresh chats.'));
			} finally {
				release(id);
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
			release(id);
		}
	});
}
