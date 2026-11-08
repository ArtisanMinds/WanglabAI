import { describe, expect, it } from 'vitest';

import type { MemoryItem } from '$lib/apis/memories';
import {
	MAX_MEMORY_CHARS,
	filterMemories,
	formatMemoryTime,
	memoryChatHref,
	nextRating,
	normalizeMemoryInput,
	replaceMemory
} from './userMemory';

const item = (id: string, rating: number, content = id, title: string | null = null): MemoryItem => ({
	id,
	kind: 'auto',
	content,
	rating,
	recall_count: 0,
	source_chat_title: title,
	created_at: 1,
	updated_at: 1
});

describe('user memory settings helpers', () => {
	it('links only real chats', () => {
		expect(memoryChatHref('abc/1')).toBe('/c/abc%2F1');
		expect(memoryChatHref(null)).toBeNull();
		expect(memoryChatHref('')).toBeNull();
	});

	it('toggles ratings and clears the active one', () => {
		expect(nextRating(0, 1)).toBe(1);
		expect(nextRating(1, 1)).toBe(0);
		expect(nextRating(1, -1)).toBe(-1);
		expect(nextRating(-1, -1)).toBe(0);
	});

	it('filters by rating and searches content and source title', () => {
		const items = [item('a', 1, 'Falcon deadline'), item('b', -1, 'greeting'), item('c', 0, 'x', 'Falcon chat')];
		expect(filterMemories(items, 'useful').map((m) => m.id)).toEqual(['a']);
		expect(filterMemories(items, 'not_useful').map((m) => m.id)).toEqual(['b']);
		expect(filterMemories(items, 'unrated').map((m) => m.id)).toEqual(['c']);
		expect(filterMemories(items, 'all', 'falcon').map((m) => m.id)).toEqual(['a', 'c']);
	});

	it('normalizes manual input to the server limit', () => {
		expect(normalizeMemoryInput('  hi  ')).toBe('hi');
		expect(normalizeMemoryInput('x'.repeat(MAX_MEMORY_CHARS + 5))).toHaveLength(MAX_MEMORY_CHARS);
	});

	it('formats seconds and replaces in place', () => {
		expect(formatMemoryTime(null)).toBe('');
		expect(formatMemoryTime(1_700_000_000, 'en-US')).toContain('2023');
		const items = [item('a', 0), item('b', 0)];
		expect(replaceMemory(items, item('b', 1)).map((m) => [m.id, m.rating])).toEqual([
			['a', 0],
			['b', 1]
		]);
	});
});
