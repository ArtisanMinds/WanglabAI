import { describe, expect, it } from 'vitest';
import { highlightSearchText, mergeSearchResults } from './chatSearch';

describe('conversation search presentation', () => {
	it('highlights literal Chinese and English terms without interpreting HTML or regex syntax', () => {
		const text = '<img onerror=alert(1)> 模型 C++ price PRICE';
		const parts = highlightSearchText(text, 'FOLDER:project 模型 C++ price');
		expect(parts.map(part => part.text).join('')).toBe(text);
		expect(parts.filter(part => part.highlight).map(part => part.text)).toEqual(['模型', 'C++', 'price', 'PRICE']);
	});
	it('merges overlapping pages without moving rows or duplicating keyed items', () => {
		const merged = mergeSearchResults([{ id: 'a', title: 'Old' }, { id: 'b', title: 'B' }], [
			{ id: 'b', title: 'Updated' }, { id: 'c', title: 'C' }, { id: 'c', title: 'C' }
		]);
		expect(merged).toEqual([{ id: 'a', title: 'Old' }, { id: 'b', title: 'Updated' }, { id: 'c', title: 'C' }]);
	});
});
