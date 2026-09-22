import { describe, expect, it } from 'vitest';
import { getSearchSnippet, highlightSearchText, mergeSearchResults } from './chatSearch';

describe('conversation search presentation', () => {
	it('shows the matching passage even when it follows a long message prefix', () => {
		const snippet = getSearchSnippet('旧内容'.repeat(100) + '高斯牛顿迭代' + '后续内容'.repeat(100), 'folder:项目 高斯牛顿');
		expect(snippet.startsWith('…')).toBe(true);
		expect(snippet.indexOf('高斯牛顿')).toBeLessThan(30);
		expect(snippet.length).toBeLessThanOrEqual(162);
		expect(highlightSearchText(snippet, '高斯牛顿').some(part => part.highlight)).toBe(true);
	});
	it('keeps short excerpts readable and does not highlight filter values', () => {
		expect(getSearchSnippet('  第一行\n\n  第二行\t内容  ', 'folder:第一行')).toBe('第一行 第二行 内容');
		expect(highlightSearchText(getSearchSnippet('项目 '.repeat(100), 'folder:项目'), 'folder:项目'))
			.toEqual([{ text: '项目 '.repeat(100).trim().slice(0, 160) + '…', highlight: false }]);
	});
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
	it('uses the shared Markdown lexer to keep compact results readable', () => {
		const snippet = getSearchSnippet('## 简历\n\n**熟练**使用 [Excel](https://example.com) 和 `SUM`\n\n- 数据分析', 'excel');
		expect(snippet).toBe('简历 熟练使用 Excel 和 SUM 数据分析');
		expect(highlightSearchText(snippet, 'excel').filter(part => part.highlight)).toEqual([{ text: 'Excel', highlight: true }]);
	});
});
