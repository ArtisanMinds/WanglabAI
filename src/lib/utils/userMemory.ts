import type { MemoryItem } from '$lib/apis/memories';

export type MemoryFilter = 'all' | 'useful' | 'not_useful' | 'unrated';

export const MAX_MEMORY_CHARS = 2000;

/** Chat route for a memory's source or last-recall conversation, or null. */
export const memoryChatHref = (chatId?: string | null): string | null =>
	chatId ? `/c/${encodeURIComponent(chatId)}` : null;

/** Toggle semantics of the two rating buttons: pressing the active one clears it. */
export const nextRating = (current: number, pressed: 1 | -1): -1 | 0 | 1 =>
	current === pressed ? 0 : pressed;

export const normalizeMemoryInput = (value: string): string => value.trim().slice(0, MAX_MEMORY_CHARS);

export const filterMemories = (items: MemoryItem[], filter: MemoryFilter, query = ''): MemoryItem[] => {
	const needle = query.trim().toLocaleLowerCase();
	return items.filter((item) => {
		if (filter === 'useful' && item.rating <= 0) return false;
		if (filter === 'not_useful' && item.rating >= 0) return false;
		if (filter === 'unrated' && item.rating !== 0) return false;
		if (!needle) return true;
		return [item.content, item.source_chat_title ?? '', item.source_question ?? '']
			.some((text) => text.toLocaleLowerCase().includes(needle));
	});
};

/** Seconds since epoch -> locale date/time; empty for missing values. */
export const formatMemoryTime = (seconds?: number | null, locale?: string): string => {
	if (!seconds) return '';
	return new Date(seconds * 1000).toLocaleString(locale, {
		year: 'numeric',
		month: '2-digit',
		day: '2-digit',
		hour: '2-digit',
		minute: '2-digit'
	});
};

/** Replace one item by id (after edit/rate) without reordering the list. */
export const replaceMemory = (items: MemoryItem[], updated: MemoryItem): MemoryItem[] =>
	items.map((item) => (item.id === updated.id ? updated : item));
