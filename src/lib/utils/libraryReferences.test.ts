import { describe, expect, it } from 'vitest';
import { libraryCitationNumbers, linkLibraryCitations } from './libraryReferences';

describe('library reference markers', () => {
	it('expands bounded ranges and removes duplicate reference numbers', () => {
		expect(libraryCitationNumbers('2, 4–6, 5，9')).toEqual([2, 4, 5, 6, 9]);
		expect(libraryCitationNumbers('0, 2-999')).toEqual([2]);
	});
	it('links known citations while preserving formula indexes, code and Markdown links', () => {
		const input = 'Results [2, 4–6]. $x[2]$ `a[2]` [2](https://example.com) and [99].';
		expect(linkLibraryCitations(input, new Set([2, 4]))).toBe('Results [\\[2, 4–6\\]](#ref-2,4–6). $x[2]$ `a[2]` [2](https://example.com) and [99].');
	});
	it('links Unicode and standalone LaTeX citation superscripts while preserving variable powers', () => {
		const known = new Set([2, 28, 29, 30, 31]);
		const input = 'Previous work²⁸–³¹ and 方法^{28–31}；另见$^{2}$。 $x^{2}$, x² and x$^{2}$ remain math.';
		const linked = linkLibraryCitations(input, known);
		expect(linked).toContain('work[<sup>28–31</sup>](#ref-28–31)');
		expect(linked).toContain('[<sup>28–31</sup>](#ref-28–31)');
		expect(linked).toContain('[<sup>2</sup>](#ref-2)');
		expect(linked).toContain('$x^{2}$, x² and x$^{2}$ remain math.');
		expect(linkLibraryCitations('No bibliography match⁹⁹', known)).toBe('No bibliography match⁹⁹');
		expect(linkLibraryCitations(linked, known)).toBe(linked);
	});
	it('keeps every digit and separator in one raised citation across HTML and escaped scripts', () => {
		const known = new Set([28, 29, 30, 31, 54]);
		for (const marker of ['<sup>28</sup>–<sup>31</sup>', '<sup>28–</sup><sup>31</sup>', '<sup>28</sup>–31', '²⁸–³¹', '²⁸–31', '&lt;sup&gt;28–31&lt;/sup&gt;']) {
			expect(linkLibraryCitations(`Prior work${marker}.`, known)).toBe('Prior work[<sup>28–31</sup>](#ref-28–31).');
		}
		expect(linkLibraryCitations('Work<sup>54</sup>.', known)).toBe('Work[<sup>54</sup>](#ref-54).');
		expect(linkLibraryCitations('Work<sup>28 29</sup>.', known)).toBe('Work[<sup>28,29</sup>](#ref-28,29).');
		expect(linkLibraryCitations('Work<sup>28</sup> <sup>29</sup>.', known)).toBe('Work[<sup>28,29</sup>](#ref-28,29).');
		expect(linkLibraryCitations('Work²⁸ ²⁹.', known)).toBe('Work[<sup>28,29</sup>](#ref-28,29).');
		expect(libraryCitationNumbers('28 29')).toEqual([28, 29]);
	});
	it('leaves formulas, powers, code and existing links outside citation rewriting', () => {
		const input = 'x<sup>2</sup>, x[2], \\(x^{2}+[2]\\), \\[x^{2}+[2]\\], $x^{2}$, `$^{2}$ <sup>2</sup>` and [<sup>2</sup>](https://example.com).';
		expect(linkLibraryCitations(input, new Set([2]))).toBe(input);
		expect(linkLibraryCitations('未知<sup>54</sup>.', new Set())).toBe('未知<sup>54</sup>.');
	});
	it('never promotes arbitrary or attributed HTML to a citation', () => {
		for (const marker of ['<sup onclick="alert(1)">54</sup>', '<sup><img src=x onerror=alert(1)>54</sup>', '<sup>54<script>alert(1)</script></sup>']) {
			expect(linkLibraryCitations(`Prior work${marker}.`, new Set([54]))).toBe(`Prior work${marker}.`);
		}
	});
});

import type { LibraryReference } from '$lib/apis/library';
import { isPdfSuperscriptCitation, libraryAuthorYearCitations, pdfCitationAtPoint, pdfCitationTextLayer } from './libraryReferences';
const reference = (authors: string, year: string, number: number | null = null): LibraryReference => ({ label: `${authors} ${year}`, number, text: '', page_index: 0, authors, year, title: 'A supported paper' });
const box = (left: number, top: number, width: number, height: number) => ({ left, top, right: left + width, bottom: top + height, width, height, x: left, y: top, toJSON: () => ({}) }) as DOMRect;
function textLayer(parts: { text: string; rect: DOMRect }[]): HTMLElement {
	const nodes = parts.map(part => ({ data: part.text, length: part.text.length, rect: part.rect, parentElement: { closest: () => null } }));
	return { ownerDocument: {
		createTreeWalker: () => { let index = 0; return { nextNode: () => nodes[index++] ?? null }; },
		createRange: () => {
			let start: (typeof nodes)[number], end: (typeof nodes)[number], offset = 0, limit = 0;
			return {
				setStart: (node: typeof start, value: number) => { start = node; offset = value; },
				setEnd: (node: typeof end, value: number) => { end = node; limit = value; },
				getClientRects: () => nodes.slice(nodes.indexOf(start), nodes.indexOf(end) + 1).map(node => {
					const from = node === start ? offset : 0, to = node === end ? limit : node.length;
					return box(node.rect.left + node.rect.width * from / node.length, node.rect.top, node.rect.width * (to - from) / node.length, node.rect.height);
				})
			};
		}
	} } as unknown as HTMLElement;
}

describe('PDF citation hit geometry', () => {
	it('resolves PDF annotation links through their own page text layer without touching the link', () => {
		const layer = {} as HTMLElement;
		const target = { closest: (selector: string) => selector === '.annotationLayer' ? {} : selector === '.page' ? { querySelector: () => layer } : null } as unknown as Element;
		expect(pdfCitationTextLayer(target)).toBe(layer);
		expect(pdfCitationTextLayer({ closest: () => layer } as unknown as Element)).toBe(layer);
		expect(pdfCitationTextLayer(null)).toBeNull();
	});
	it('finds Nature-style superscript ranges split across spans', () => {
		const root = textLayer([{ text: 'Previous work', rect: box(0, 10, 90, 14) }, { text: '28', rect: box(91, 8, 9, 8) }, { text: '–31', rect: box(100, 8, 14, 8) }, { text: ' demonstrates it.', rect: box(115, 10, 100, 14) }]);
		expect(pdfCitationAtPoint(root, { x: 104, y: 12 }, new Set([28, 29, 30, 31]))?.numbers).toEqual([28, 29, 30, 31]);
		expect(pdfCitationAtPoint(root, { x: 40, y: 14 }, new Set([28, 29, 30, 31]))).toBeNull();
	});
	it('keeps separated raised citations distinct rather than interpreting them as one reference number', () => {
		const root = textLayer([{text:'Prior work',rect:box(0,10,80,14)},{text:'28',rect:box(81,8,9,8)},{text:' ',rect:box(90,10,3,14)},{text:'29',rect:box(93,8,9,8)}]);
		expect(pdfCitationAtPoint(root,{x:98,y:12},new Set([28,29]))?.numbers).toEqual([28,29]);
	});
	it('retains bracket markers across spans and rejects unraised prose numbers', () => {
		const root = textLayer([{ text: 'Results [', rect: box(0, 10, 60, 14) }, { text: '2, 4', rect: box(60, 10, 30, 14) }, { text: '] in 2020', rect: box(90, 10, 70, 14) }]);
		expect(pdfCitationAtPoint(root, { x: 70, y: 16 }, new Set([2, 4]))?.numbers).toEqual([2, 4]);
		expect(pdfCitationAtPoint(textLayer([{ text: 'A group of 28', rect: box(0, 10, 100, 14) }]), { x: 95, y: 16 }, new Set([28]))).toBeNull();
		expect(isPdfSuperscriptCitation(box(10, 10, 8, 14), [box(0, 10, 10, 14)])).toBe(false);
	});
	it('does not turn equation labels into parenthesized citations', () => {
		const root = textLayer([{ text: 'Eq. (2)', rect: box(0, 10, 60, 14) }]);
		expect(pdfCitationAtPoint(root, { x: 48, y: 16 }, new Set([2]))).toBeNull();
		const inverse = textLayer([{ text: 'The encoder ', rect: box(0, 10, 70, 14) }, { text: 'φ−', rect: box(70, 10, 10, 14) }, { text: '1', rect: box(80, 8, 5, 8) }]);
		expect(pdfCitationAtPoint(inverse, { x: 82, y: 12 }, new Set([1]))).toBeNull();
		const power = textLayer([{text:'The function x',rect:box(0,10,80,14)},{text:'2',rect:box(80,8,5,8)}]);
		expect(pdfCitationAtPoint(power,{x:82,y:12},new Set([2]))).toBeNull();
	});
	it('resolves Unicode superscript citations at their own glyph positions, excluding powers', () => {
		const root = textLayer([{ text: 'Prior results²⁸–³¹', rect: box(0, 10, 180, 14) }]);
		expect(pdfCitationAtPoint(root, { x: 158, y: 16 }, new Set([28, 29, 30, 31]))?.numbers).toEqual([28, 29, 30, 31]);
		expect(pdfCitationAtPoint(textLayer([{ text: 'x²', rect: box(0, 10, 20, 14) }]), { x: 16, y: 16 }, new Set([2]))).toBeNull();
	});
	it('matches author/year citations to references without inventing a reference number', () => {
		const refs = [reference('Smith, J.; Jones, A.', '2020'), reference('Brown, K.', '2021', 4)];
		const text = 'Smith et al. (2020) and Brown, 2021; unrelated Brown (1999).';
		const matches = libraryAuthorYearCitations(text, refs);
		expect(matches.map(match => match.items?.[0])).toEqual(refs);
		expect(matches[0].numbers).toEqual([]);
		expect(linkLibraryCitations(text, new Set([4]), refs)).toContain('[Smith et al. (2020)](#cite-0)');
		const root = textLayer([{ text: 'Smith et al. (2020)', rect: box(0, 10, 150, 14) }]);
		expect(pdfCitationAtPoint(root, { x: 50, y: 16 }, new Set(), refs)?.items).toEqual([refs[0]]);
	});
});
