import { describe, expect, it } from 'vitest';
import type { LibraryBlock } from '$lib/apis/library';
import { bibliographyText, libraryTranslationFlow, pageTranslationContent, pageTranslationFlow, translatedNoteText, translationFragmentText, translationUsesSource } from './libraryTranslation';
const block = (id: string, kind: string, text: string, bbox: [number, number, number, number], page = 1): LibraryBlock => ({ id, kind, text, bbox, page, page_index: page - 1, paper_id: 'synthetic', source_id: id });

describe('source-preserving translation flow', () => {
	it('uses declared paragraph language before the paper language without guessing from characters', () => {
		const chinese = {...block('zh', 'paragraph', '中文原文 with English terms.', [.1,.2,.5,.3]), meta:{language:'zh'}};
		const english = {...chinese, id:'en', text:'An English abstract.', meta:{language:'en'}};
		expect(translationUsesSource(chinese.meta, 'zh-CN', 'en')).toBe(true);
		expect(translationUsesSource(english.meta, 'zh-CN', 'zh')).toBe(false);
		expect(translationUsesSource({}, 'zh-CN', 'zh')).toBe(true);
		expect(translationUsesSource({}, 'zh-CN')).toBe(false);
		expect(translationUsesSource(chinese.meta, 'en', 'zh')).toBe(false);
		const note = pageTranslationContent(1, [], [{id:'note',page_index:0,kind:'footnote',text:'原文脚注',language:'zh'}]).footnotes[0];
		expect(translationUsesSource(note.meta, 'zh-CN', 'en')).toBe(true);
	});

	it('keeps an existing distinct translation when legacy paragraphs lack their own language', () => {
		const saved = {source:'English abstract.',translation:'英文摘要。'};
		expect(translationUsesSource(undefined, 'zh-CN', 'zh', saved)).toBe(false);
		expect(translationUsesSource({language:'zh'}, 'zh-CN', 'zh', saved)).toBe(true);
		expect(translationUsesSource(undefined, 'zh-CN', 'zh', {source:'中文正文',translation:' 中文正文 '})).toBe(true);
		expect(translationUsesSource(undefined, 'zh-CN', 'zh', {source:'中文正文',translation:' '})).toBe(true);
	});
	it('formats the printed footnote marker and preserves math inside the translation', () => {
		expect(translatedNoteText('$^{12}$C++ 计算 $x^{2}$')).toBe('¹² C++ 计算 $x^{2}$');
		expect(translatedNoteText('$^2$对齐')).toBe('² 对齐');
		expect(translatedNoteText('^4 对齐')).toBe('⁴ 对齐');
		expect(translatedNoteText('', '4')).toBe('');
		expect(translatedNoteText('单核计算', '1')).toBe('¹ 单核计算');
		expect(translatedNoteText('保留 $^{1}$ 形式')).toBe('保留 $^{1}$ 形式');
	});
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
		expect([...flow.continued]).toEqual(['next']);
		const table = block('table', 'table', '| value |', [.07, .05, .49, .3], 2);
		expect(libraryTranslationFlow({ 1: { blocks: [first] }, 2: { blocks: [table, next] } }).groups.size).toBe(0);
	});
	it.each([
		['the staggered rotation', '$\\Omega_i \\equiv (-1)^{i+j}$, where the indices identify the rotor.'],
		['on each edge of the square lattice', '(Fig. 3b). This locking of phase sums is a defining signature.'],
		['• **Stability without digital feedback:** If the magnetic field is', 'sufficiently large, the system is stable.']
	])('retains the continuation of %s at the page break', (tail, start) => {
		const previous = block('tail', 'paragraph', tail, [.51, .90, .94, .95]);
		const next = block('next', 'paragraph', start, [.07, .60, .49, .74], 2);
		const flow = pageTranslationFlow({ 1: { blocks: [previous] }, 2: { blocks: [next] } });
		expect([...flow.continued]).toEqual(['next']);
		expect(flow.groups.get('next')?.map(({ block, page }) => [block.id, page])).toEqual([['next', 2]]);
		expect(flow.hidden.has('next')).toBe(false);
	});
	it('keeps a new list item and an explicitly new paragraph separate at a page break', () => {
		const previous = block('tail', 'paragraph', '• The conditions include', [.51, .90, .94, .95]);
		const listItem = block('list', 'paragraph', '• Another condition.', [.07, .08, .49, .20], 2);
		const paragraph = { ...listItem, id: 'new', text: '$x$, where the state is known.', meta: { paragraph_start: true } };
		for (const next of [listItem, paragraph]) {
			expect(pageTranslationFlow({ 1: { blocks: [previous] }, 2: { blocks: [next] } }).continued.size).toBe(0);
		}
	});
	it('recognizes page and column continuations below Fig. 1 in the saved Nature layout', () => {
		const left = block('left', 'paragraph', 'Internal auxin in response', [.066667, .605809, .498008, .860923]);
		const right = block('right', 'paragraph', 'to changes in solar position.', [.514285, .605728, .943052, .656998]);
		const heading = block('section', 'heading', 'Real-time in situ magnetization reprogramming', [.514285, .619404, .942603, .643383]);
		const tail = block('tail', 'paragraph', 'Magnetic particles along its axis have varying magnetization directions, with each', [.514285, .7009, .943098, .860907]);
		const caption = block('caption', 'caption', 'Fig. 1 | See next page for caption.', [.066619, .870992, .24218, .879863], 2);
		const next = block('next', 'paragraph', 'particle representing a separate magnetic unit. They can take the', [.066667, .904707, .495506, .942479], 2);
		const across = block('across', 'paragraph', 'form of nested tubes. This approach embodies a', [.514285, .904796, .942955, .942427], 2);
		const third = block('third', 'paragraph', 'universal framework that can be adapted.', [.066667, .252384, .497817, .548257], 3);
		const flow = pageTranslationFlow({ 1: { blocks: [left, right, heading, tail] }, 2: { blocks: [caption, next, across] }, 3: { blocks: [third] } });
		expect(flow.groups.get('left')?.map(part => part.block.id)).toEqual(['left', 'right']);
		expect(flow.groups.get('next')?.map(part => [part.block.id, part.page])).toEqual([['next', 2], ['across', 2]]);
		expect([...flow.continued]).toEqual(['next', 'third']);
		expect([...flow.hidden]).toEqual(['right', 'across']);
	});
	it('uses an explicitly known paragraph boundary and renders known continuations without a loaded predecessor', () => {
		const first = block('tail', 'text', 'The expression includes the', [.51, .89, .93, .94]);
		const start = { ...block('start', 'paragraph', 'new paragraph.', [.07, .4, .49, .5], 2), meta: { paragraph_start: true } };
		const next = { ...start, id: 'next', text: 'N. Smith estimator.', meta: { paragraph_start: false } };
		expect(pageTranslationFlow({ 1: { blocks: [first] }, 2: { blocks: [start] } }).continued.size).toBe(0);
		expect([...pageTranslationFlow({ 2: { blocks: [next] } }).continued]).toEqual(['next']);
	});
	it('keeps study notes and saved author information on their original pages', () => {
		const left = block('left', 'paragraph', 'Expressions are evaluated with the', [.1, .5, .45, .86]);
		const note = block('footnote', 'footnote', 'Variable values are rounded.', [.1, .91, .43, .93]);
		const right = block('right', 'paragraph', 'following constraints.', [.52, .2, .94, .7]);
		const header = block('header', 'header', 'Nature | Vol 645', [.62, .965, .94, .98]);
		const affiliation = { id: 'affiliation', kind: 'metadata', page_index: 0, metadata_type: 'affiliations', text: '¹ Physical Intelligence Department' } as const;
		const publisher = { ...affiliation, id: 'footer', metadata_type: 'header', text: 'Nature | Vol 645 | 11 September 2025 | 375' };
		const later = { ...affiliation, id: 'later', page_index: 1 };
		const notes = [{ id: note.id, kind: 'footnote' as const, page_index: 0, text: note.text, marker: '*' }, affiliation, publisher, later];
		const firstPage = pageTranslationContent(1, [left, note, header, right], notes);
		expect(firstPage.body.map(item => item.id)).toEqual(['left', 'right']);
		expect(firstPage.footnotes.map(item => [item.id, item.meta?.label, item.page])).toEqual([['footnote', '*', 1]]);
		expect(firstPage.metadata.map(item => [item.id, item.page])).toEqual([['affiliation', 1]]);
		expect(pageTranslationContent(2, [], notes).footnotes).toEqual([]);
		expect(pageTranslationFlow({ 1: { blocks: firstPage.body } }).groups.get('left')?.map(part => part.block.id)).toEqual(['left', 'right']);
	});
	it('joins visual wraps within a source paragraph while preserving math and lists', () => {
		expect(translationFragmentText('保留完整\n\n段落与 $x_1$\n及结果。', false, true)).toBe('保留完整段落与 $x_1$ 及结果。');
		expect(translationFragmentText('1. First step\n2. Next step', false, true)).toBe('1. First step\n2. Next step');
		expect(translationFragmentText('## 加粗引导句。', true)).toBe('**加粗引导句。**');
	});
});
