import { describe, expect, it } from 'vitest';
import type { LibraryBlock } from '$lib/apis/library';
import { bibliographyText, libraryTranslationFlow, pageTranslationFlow, translationFragmentText } from './libraryTranslation';
const block = (id: string, kind: string, text: string, bbox: [number, number, number, number], page = 1): LibraryBlock => ({ id, kind, text, bbox, page, page_index: page - 1, paper_id: 'synthetic', source_id: id });

describe('source-preserving translation flow', () => {
	it('shows verbatim reference entries and prints a separate source label only once', () => {
		const ref = { ...block('ref', 'reference', 'Cross et al.', [.1,.2,.5,.3]), meta: {label: '2.'} };
		expect(bibliographyText(ref)).toBe('2. Cross et al.');
		expect(bibliographyText({...ref, text: '[2] Cross et al.'})).toBe('[2] Cross et al.');
		expect(bibliographyText({...ref, meta: {}})).toBe('Cross et al.');
	});
	it('keeps a bold run-in sentence inside its paragraph with both source IDs', () => {
		const heading = block('lead', 'heading', 'Deep learning to identify eigenfunctions.', [.07, .55, .42, .563]);
		const prose = block('body', 'paragraph', 'The overarching goal is to discover eigenfunctions.', [.07, .5501, .49, .66]);
		const flow = libraryTranslationFlow({ 1: { blocks: [heading, prose] } });
		expect(flow.groups.get('lead')?.map(part => part.block.id)).toEqual(['lead', 'body']);
		expect(flow.groups.get('lead')?.[0].runIn).toBe(true);
		expect(flow.hidden.has('body')).toBe(true);
	});
	it('removes only an already duplicated lead-in and leaves standalone section headings', () => {
		const heading = block('lead', 'heading', 'Operator theory.', [.07, .55, .25, .563]);
		const prose = block('body', 'paragraph', 'Operator theory. The model follows.', [.07, .5501, .49, .66]);
		const section = block('section', 'heading', 'Results', [.07, .70, .2, .72]);
		const flow = libraryTranslationFlow({ 1: { blocks: [prose, heading, section] } });
		expect([...flow.hidden]).toEqual(['lead']);
	});
	it('joins unfinished cross-column and cross-page prose past captions with accurate pages', () => {
		const first = block('left', 'paragraph', 'The network is designed', [.07, .7, .49, .94]);
		const caption = block('caption', 'caption', 'Fig. 2 Original caption', [.07, .95, .49, .98]);
		const right = block('right', 'paragraph', 'to handle continuous spectra and', [.51, .06, .93, .94]);
		const following = block('next', 'paragraph', 'retain compact representations.', [.07, .4, .49, .5], 2);
		const flow = libraryTranslationFlow({ 1: { blocks: [first, caption, right] }, 2: { blocks: [caption, following] } });
		expect(flow.groups.get('left')?.map(part => [part.block.id, part.page])).toEqual([['left', 1], ['right', 1], ['next', 2]]);
		expect(flow.hidden.has('caption')).toBe(false);
	});
	it('keeps complete paragraphs, numbered lists and equations separate', () => {
		const first = block('a', 'paragraph', 'The result is complete.', [.07, .7, .49, .94]);
		const second = block('b', 'paragraph', 'another independent paragraph.', [.51, .06, .93, .3]);
		expect(libraryTranslationFlow({ 1: { blocks: [first, second] } }).groups.size).toBe(0);
		const unfinished = block('unfinished', 'paragraph', 'The state evolves as', [.07, .3, .49, .4]);
		const formula = block('formula', 'formula', 'x = A y', [.07, .405, .49, .42]);
		const explanation = block('explanation', 'paragraph', 'where the operator is linear.', [.07, .425, .49, .5]);
		expect(libraryTranslationFlow({ 1: { blocks: [unfinished, formula, explanation] } }).groups.size).toBe(0);
	});
	it('keeps continuous-page source fragments on their own pages, without swallowing intervening materials', () => {
		const first = block('tail', 'paragraph', 'The experiments include the', [.51, .89, .93, .94]);
		const next = block('next', 'paragraph', 'pendulum and fluid system.', [.07, .4, .49, .5], 2);
		const flow = pageTranslationFlow({ 1: { blocks: [first] }, 2: { blocks: [next] } });
		expect(flow.groups.get('tail')?.map(item => item.page)).toEqual([1]);
		expect(flow.groups.get('next')?.map(item => item.page)).toEqual([2]);
		expect(flow.hidden.has('next')).toBe(false);
		const table = block('table', 'table', '| value |', [.07, .05, .49, .3], 2);
		expect(libraryTranslationFlow({ 1: { blocks: [first] }, 2: { blocks: [table, next] } }).groups.size).toBe(0);
	});
	it('joins visual wraps within a source paragraph while preserving math and lists', () => {
		expect(translationFragmentText('保留完整\n\n段落与 $x_1$\n及结果。', false, true)).toBe('保留完整段落与 $x_1$ 及结果。');
		expect(translationFragmentText('1. First step\n2. Next step', false, true)).toBe('1. First step\n2. Next step');
		expect(translationFragmentText('## 加粗引导句。', true)).toBe('**加粗引导句。**');
	});
});
