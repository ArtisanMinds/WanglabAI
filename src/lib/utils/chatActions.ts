import { get, writable } from 'svelte/store';
import { toast } from 'svelte-sonner';
import { goto } from '$app/navigation';
import { archiveChatById, deleteChatById, getAllTags, getChatList, getPinnedChatList } from '$lib/apis/chats';
import { chatId, chats, currentChatPage, pinnedChats, tags } from '$lib/stores';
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
let writes = Promise.resolve();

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
	if (get(pendingChatActions).has(id)) return;
	pendingChatActions.update((current) => new Set([...current, id]));
	if (get(chatId) === id) void goto('/');
	const token = localStorage.token;
	let pending = true;
	const commit = () => {
		if (!pending) return;
		pending = false;
		writes = writes.then(async () => {
			try {
				const result = await (action === 'delete' ? deleteChatById : archiveChatById)(token, id);
				if (!result) throw new Error('Chat action was not applied');
			} catch {
				release(id);
				toast.error(t(action === 'delete' ? 'Failed to delete chat.' : 'Failed to archive chat.'));
				return;
			}
			chats.update((list) => list?.filter((chat) => chat.id !== id));
			pinnedChats.update((list) => list?.filter((chat) => chat.id !== id));
			try {
				const [list, pinned, allTags] = await Promise.all([
					getChatList(token, 1), getPinnedChatList(token), getAllTags(token),
					options.onCommitted?.()
				]);
				currentChatPage.set(1);
				chats.set(list);
				pinnedChats.set(pinned);
				tags.set(allTags);
				window.dispatchEvent(new CustomEvent('wangh:sidebar-refresh'));
			} catch {
				toast.error(t('Failed to refresh chats.'));
			} finally {
				release(id);
			}
		});
	};
	showChatActionToast(action, t, {
		title: options.title,
		onClose: commit,
		onView: action === 'archive' ? () => { void goto(`/c/${encodeURIComponent(id)}`); } : undefined,
		onUndo: () => {
			if (!pending) return;
			pending = false;
			release(id);
		}
	});
}
