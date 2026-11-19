import { describe, expect, it } from 'vitest';
import { libraryGuideText } from './libraryGuide';

describe('Library reading guide display', () => {
	it('formats saved circled list numbers and keeps parenthesized equations as text', () => {
		expect(libraryGuideText('① Method uses equation (2).\n② Check the result.\n(3) Review.'))
			.toEqual([{ text: '(1) Method uses equation (2).\n(2) Check the result.\n(3) Review.' }]);
	});
	it('recognizes the source PDF page and the endpoints of a cited range', () => {
		expect(libraryGuideText('原文（第 3 页）及 (pp. 4–6)', 8)).toEqual([
			{ text: '原文' }, { text: '（第 3 页）', pages: [3] }, { text: '及 ' }, { text: '(pp. 4–6)', pages: [4, 6] }
		]);
	});
	it('leaves invalid and out-of-bounds page references as text', () => {
		expect(libraryGuideText('Text (p. 0), (p. 12), (pp. 4-2).', 8))
			.toEqual([{ text: 'Text (p. 0), (p. 12), (pp. 4-2).' }]);
	});
});
