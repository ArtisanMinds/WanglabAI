import { describe, expect, it } from 'vitest';
import { citationExclusionRects, libraryCitationNumbers, linkLibraryCitations, restoreFlattenedCitations } from './libraryReferences';

describe('library reference markers', () => {
	it('leaves body citations reachable when a bibliography item has a page-wide fallback box', () => {
		const unlocated = { kind: 'reference', page_index: 3, bbox: [0, 0, 1, 1], meta: { source_lines: [] } };
		expect(citationExclusionRects(unlocated)).toEqual([]);
		const localBox = [.66, .15, .92, .18];
		const exclusion = { page: 4, x: .66, y: .15, width: expect.closeTo(.26), height: expect.closeTo(.03), coordinateSpace: 'pdf' };
		expect(citationExclusionRects({ ...unlocated, bbox: localBox })).toEqual([exclusion]);
		expect(citationExclusionRects({ ...unlocated, meta: { source_lines: [{ text: '27. R. Vaughan', bbox: localBox }] } }))
			.toEqual([exclusion]);
		expect(citationExclusionRects({ ...unlocated, kind: 'formula', bbox: localBox })).toEqual([exclusion]);
	});
	it('expands bounded ranges and removes duplicate reference numbers', () => {
		expect(libraryCitationNumbers('2, 4–6, 5，9')).toEqual([2, 4, 5, 6, 9]);
		expect(libraryCitationNumbers('[1]–[3]')).toEqual([1, 2, 3]);
		expect(libraryCitationNumbers('0, 2-999')).toEqual([2]);
	});
	it('links Chinese enumeration commas when the source citation agrees', () => {
		const known = new Set([4, 5, 9, 10, 16, 17]);
		const source = 'Arthropods (4, 5) exhibit cooperation (9, 10). Other results (16, 17).';
		const translated = '节肢动物（4、5）协作（9、10）。其他结果（16、17）。';
		expect(linkLibraryCitations(translated, known, [], source, ['parenthesized'])).toBe(
			'节肢动物[（4、5）](#ref-4,5)协作[（9、10）](#ref-9,10)。其他结果[（16、17）](#ref-16,17)。'
		);
		expect(linkLibraryCitations('局部公式（4、5）。', known, [], 'Local equation (4, 5).', ['parenthesized']))
			.toBe('局部公式（4、5）。');
	});
	it('keeps the range from the paper introduction in one translated citation', () => {
		const source = 'Enabling breakthroughs from precision drug delivery to sophisticated endoscopic procedures [1]–[3].';
		const known = new Set([1, 2, 3]);
		expect(linkLibraryCitations('复杂内镜手术 [1]–[3]。', known, [], source, ['bracketed'])).toBe('复杂内镜手术 [\\[1\\]–\\[3\\]](#ref-1–3)。');
		expect(linkLibraryCitations('复杂内镜手术 1–3。', known, [], source, ['bracketed'])).toBe('复杂内镜手术 [1–3](#ref-1–3)。');
		expect(linkLibraryCitations('Ref. 1–3.', known)).toBe('Ref. [1–3](#ref-1–3).');
		expect(linkLibraryCitations('操作范围 1–3 mm。图 1–3。', known, [], source, ['bracketed'])).toBe('操作范围 1–3 mm。图 1–3。');
		expect(linkLibraryCitations('操作范围 1–3。', known)).toBe('操作范围 1–3。');
	});
	it('links Advanced Materials square brackets with regular and nonbreaking spaces', () => {
		const known = new Set([1, 2, 3, 4, 5, 7, 8]);
		const input = '标准 [ 1 ]。挑战 [\u00a02–5\u00a0]。已有系统 [\u00a07,\u00a08\u00a0]。';
		expect(linkLibraryCitations(input, known, [], '', ['bracketed'])).toBe(
			'标准 [\\[ 1 \\]](#ref-1)。挑战 [\\[\u00a02–5\u00a0\\]](#ref-2–5)。已有系统 [\\[\u00a07,\u00a08\u00a0\\]](#ref-7,8)。'
		);
		const technical = '数组：[ 1, 2 ]，$f(x)=[ 1, 2 ]$，x [ 1, 2 ]，图 [ 1 ]。';
		expect(linkLibraryCitations(technical, known, [], '', ['bracketed'])).toBe(technical);
	});
	it('keeps a magnet diameter and bore together as dimensions', () => {
		const source = 'Permanent magnets (NdFeB N45, ⌀8 (3) × 4 mm). Prior work (3).';
		const translated = '永磁体（NdFeB N45，Ø8 (3) × 4 mm），参见文献 (3)。';
		expect(linkLibraryCitations(translated, new Set([3]), [], source, ['parenthesized'])).toBe('永磁体（NdFeB N45，Ø8 (3) × 4 mm），参见文献 [(3)](#ref-3)。');
		expect(linkLibraryCitations('尺寸（3）。', new Set([3]), [], source, ['parenthesized'])).toBe('尺寸（3）。');
	});
	it('links known citations while preserving formula indexes, code and Markdown links', () => {
		const input = 'Results [2, 4–6]. $x[2]$ `a[2]` [2](https://example.com) and [99].';
		expect(linkLibraryCitations(input, new Set([2, 4]), [], '', ['bracketed'])).toBe('Results [\\[2, 4–6\\]](#ref-2,4–6). $x[2]$ `a[2]` [2](https://example.com) and [99].');
	});
	it('links Unicode and standalone LaTeX citation superscripts while preserving variable powers', () => {
		const known = new Set([2, 28, 29, 30, 31]);
		const input = 'Previous work²⁸–³¹ and 方法^{28–31}；另见$^{2}$。 $x^{2}$, x² and x$^{2}$ remain math.';
		const linked = linkLibraryCitations(input, known, [], '', ['superscript']);
		expect(linked).toContain('work[<sup>28–31</sup>](#ref-28–31)');
		expect(linked).toContain('[<sup>28–31</sup>](#ref-28–31)');
		expect(linked).toContain('[<sup>2</sup>](#ref-2)');
		expect(linked).toContain('$x^{2}$, x² and x$^{2}$ remain math.');
		expect(linkLibraryCitations('No bibliography match⁹⁹', known, [], '', ['superscript'])).toBe('No bibliography match⁹⁹');
		expect(linkLibraryCitations(linked, known, [], '', ['superscript'])).toBe(linked);
	});
	it('keeps every digit and separator in one raised citation across HTML and escaped scripts', () => {
		const known = new Set([28, 29, 30, 31, 54]);
		for (const marker of ['<sup>28</sup>–<sup>31</sup>', '<sup>28–</sup><sup>31</sup>', '<sup>28</sup>–31', '²⁸–³¹', '²⁸–31', '&lt;sup&gt;28–31&lt;/sup&gt;']) {
			expect(linkLibraryCitations(`Prior work${marker}.`, known, [], '', ['superscript'])).toBe('Prior work[<sup>28–31</sup>](#ref-28–31).');
		}
		expect(linkLibraryCitations('Work<sup>54</sup>.', known, [], '', ['superscript'])).toBe('Work[<sup>54</sup>](#ref-54).');
		expect(linkLibraryCitations('Work<sup>28 29</sup>.', known, [], '', ['superscript'])).toBe('Work[<sup>28,29</sup>](#ref-28,29).');
		expect(linkLibraryCitations('Work<sup>28</sup> <sup>29</sup>.', known, [], '', ['superscript'])).toBe('Work[<sup>28,29</sup>](#ref-28,29).');
		expect(linkLibraryCitations('Work²⁸ ²⁹.', known, [], '', ['superscript'])).toBe('Work[<sup>28,29</sup>](#ref-28,29).');
		expect(libraryCitationNumbers('28 29')).toEqual([28, 29]);
	});
	it('leaves formulas, powers, code and existing links outside citation rewriting', () => {
		const input = 'x<sup>2</sup>, x[2], \\(x^{2}+[2]\\), \\[x^{2}+[2]\\], $x^{2}$, `$^{2}$ <sup>2</sup>` and [<sup>2</sup>](https://example.com).';
		expect(linkLibraryCitations(input, new Set([2]))).toBe(input);
		expect(linkLibraryCitations('未知<sup>54</sup>.', new Set())).toBe('未知<sup>54</sup>.');
	});
	it('links ranges containing a superscript minus while preserving inverse units', () => {
		const input = '此前的研究⁷⁻¹⁴。速度为 5 mm s⁻¹。';
		const known = new Set([1, 7, 8, 9, 10, 11, 12, 13, 14]);
		expect(linkLibraryCitations(input, known, [], '', ['superscript'])).toBe('此前的研究[<sup>7-14</sup>](#ref-7-14)。速度为 5 mm s⁻¹。');
	});
	it('links retained parenthetical citations in the same source paragraph', () => {
		const source = 'A wide range of procedures (Fig. 1A) (1–3). Sensing (2, 4, 5). Hernansanz et al. (24) demonstrated assistance.';
		const translated = '已用于多种手术（图1A）（1–3）。传感仍有挑战（2，4，5）。Hernansanz 等人 (24) 展示了机器人辅助能力。';
		const known = new Set([1, 2, 3, 4, 5, 24]);
		expect(linkLibraryCitations(translated, known, [], source, ['parenthesized'])).toBe(
			'已用于多种手术（图1A）[（1–3）](#ref-1–3)。传感仍有挑战[（2，4，5）](#ref-2，4，5)。Hernansanz 等人 [(24)](#ref-24) 展示了机器人辅助能力。'
		);
		expect(linkLibraryCitations(translated, known)).toBe(translated);
	});
	it('leaves the Nature magnetic reprogramming list plain and links its genuine superscript range', () => {
		const source = 'During our experiments, we found two distinct characteristics: (1) magnetic neutralization and (2) magnetic reversal.';
		const translated = '实验发现两种不同的特性：（1）磁中和和（2）磁反转。生物相容性<sup>1–4</sup>。';
		const known = new Set([1, 2, 3, 4]);
		expect(linkLibraryCitations(translated, known, [], source, ['superscript'])).toBe(
			'实验发现两种不同的特性：（1）磁中和和（2）磁反转。生物相容性[<sup>1–4</sup>](#ref-1–4)。'
		);
		expect(linkLibraryCitations('实验发现两种不同的特性：（1）磁中和和（2）磁反转。', known, [], source, ['parenthesized']))
			.toBe('实验发现两种不同的特性：（1）磁中和和（2）磁反转。');
	});
	it('links the Science paragraph from its saved translation, including italic digits', () => {
		const source = 'Self-organization occurs in eusocial insects (1–3), gregarious arthropods (4, 5), and vertebrates (6–8).';
		const translated = '自组织出现在真社会性昆虫（*1*–*3*）、群居节肢动物（4，5）和脊椎动物（6–8）中。';
		const known = new Set([1, 2, 3, 4, 5, 6, 7, 8]);
		expect(linkLibraryCitations(translated, known, [], source, ['parenthesized'])).toBe(
			'自组织出现在真社会性昆虫[（*1*–*3*）](#ref-1–3)、群居节肢动物[（4，5）](#ref-4，5)和脊椎动物[（6–8）](#ref-6–8)中。'
		);
	});
	it('leaves ambiguous markers in place when a paper has no inferred style', () => {
		const input = 'Results [2], elsewhere (3), author¹ and a range 1–3.';
		const known = new Set([1, 2, 3]);
		expect(linkLibraryCitations(input, known, [], input)).toBe(input);
		expect(restoreFlattenedCitations('异常增生1。', 'Abnormal growths in brain tissue1.', known)).toBe('异常增生1。');
	});
	it('preserves equation, figure, table, coordinate and uncorroborated numbers in translations', () => {
		const source = 'Equation (1). Fig. (2). Table (3). The coordinates (1, 2). `The method (4)` and $ (5) $.';
		const translated = '公式（1）。图（2）。表（3）。坐标（1, 2）。记录（4）。参数（5）。计数（6）。';
		const known = new Set([1, 2, 3, 4, 5, 6]);
		expect(linkLibraryCitations(translated, known, [], source, ['parenthesized'])).toBe(translated);
		expect(linkLibraryCitations('图（2）和 $f(2)$。', known, [], 'Results (2).', ['parenthesized'])).toBe('图（2）和 $f(2)$。');
		expect(linkLibraryCitations('第（1）项。', known, [], 'Equation (1), previously shown (1).', ['parenthesized'])).toBe('第（1）项。');
	});
	it('restores a matching flattened citation in the translated BBHF paragraph', () => {
		const translated = '这是一种脑组织异常增生1。';
		const known = new Set([1]);
		const restored = restoreFlattenedCitations(translated, 'Abnormal growths in brain tissue1.', known, ['superscript']);
		expect(linkLibraryCitations(restored, known, [], '', ['superscript'])).toBe('这是一种脑组织异常增生[<sup>1</sup>](#ref-1)。');
		expect(restoreFlattenedCitations(translated, 'Abnormal growths in brain tissue.', known, ['superscript'])).toBe(translated);
	});
	it('leaves ambiguous digits, figure and equation labels, code, links and formulas intact', () => {
		const known = new Set([1, 2, 3]);
		const source = 'tissue1. system2. Other tissue1. cortex3. axis0.';
		const translated = '异常增生1。重复数字1。见附图2。见附表2。见公式3。`异常增生2。` [异常增生3。](#note) $大脑皮层3。$ 组织构造0。';
		expect(restoreFlattenedCitations(translated, source, known, ['superscript'])).toBe(translated);
		for (const value of ['见附图2。', '见附表2。', '见公式2。', '`脑组织2。`', '[脑组织2。](#note)', '$脑组织2。$', '5 mm s⁻¹。']) {
			expect(restoreFlattenedCitations(value, 'system2.', known, ['superscript'])).toBe(value);
		}
		expect(restoreFlattenedCitations('脑组织2。', '`system2.`', known, ['superscript'])).toBe('脑组织2。');
	});
	it('never promotes arbitrary or attributed HTML to a citation', () => {
		for (const marker of ['<sup onclick="alert(1)">54</sup>', '<sup><img src=x onerror=alert(1)>54</sup>', '<sup>54<script>alert(1)</script></sup>']) {
			expect(linkLibraryCitations(`Prior work${marker}.`, new Set([54]))).toBe(`Prior work${marker}.`);
		}
	});
});

import type { LibraryReference } from '$lib/apis/library';
import { isPdfSuperscriptCitation, libraryAuthorYearCitations, pdfCitationAtPoint, pdfCitationLinkDestination, pdfCitationTextLayer } from './libraryReferences';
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
		expect(pdfCitationAtPoint(root, { x: 104, y: 12 }, new Set([28, 29, 30, 31]), ['superscript'])?.numbers).toEqual([28, 29, 30, 31]);
		expect(pdfCitationAtPoint(root, { x: 40, y: 14 }, new Set([28, 29, 30, 31]), ['superscript'])).toBeNull();
	});
	it('keeps separated raised citations distinct rather than interpreting them as one reference number', () => {
		const root = textLayer([{text:'Prior work',rect:box(0,10,80,14)},{text:'28',rect:box(81,8,9,8)},{text:' ',rect:box(90,10,3,14)},{text:'29',rect:box(93,8,9,8)}]);
		expect(pdfCitationAtPoint(root, { x: 98, y: 12 }, new Set([28, 29]), ['superscript'])?.numbers).toEqual([28, 29]);
	});
	it('retains bracket markers across spans and rejects unraised prose numbers', () => {
		const root = textLayer([{ text: 'Results [', rect: box(0, 10, 60, 14) }, { text: '2, 4', rect: box(60, 10, 30, 14) }, { text: '] in 2020', rect: box(90, 10, 70, 14) }]);
		expect(pdfCitationAtPoint(root, { x: 70, y: 16 }, new Set([2, 4]), ['bracketed'])?.numbers).toEqual([2, 4]);
		expect(pdfCitationAtPoint(textLayer([{ text: 'A group of 28', rect: box(0, 10, 100, 14) }]), { x: 95, y: 16 }, new Set([28]), ['superscript'])).toBeNull();
		expect(isPdfSuperscriptCitation(box(10, 10, 8, 14), [box(0, 10, 10, 14)])).toBe(false);
	});
	it('hits space-padded bracket ranges and comma lists while leaving array labels plain', () => {
		const known = new Set([2, 3, 4, 5, 7, 8]);
		for (const [text, numbers] of [['accessibility challenge [\u00a02–5\u00a0]', [2, 3, 4, 5]], ['microrobots [ 7, 8 ]', [7, 8]]] as const) {
			const root = textLayer([{ text, rect: box(0, 10, text.length * 5, 14) }]);
			const point = { x: (text.search(/[,–]/) + 0.5) * 5, y: 17 };
			expect(pdfCitationAtPoint(root, point, known, ['bracketed'])?.numbers).toEqual(numbers);
		}
		const array = 'Array: [ 7, 8 ]';
		expect(pdfCitationAtPoint(textLayer([{ text: array, rect: box(0, 10, array.length * 5, 14) }]),
			{ x: 52, y: 17 }, known, ['bracketed'])).toBeNull();
	});
	it('opens all three references at either bracket or the dash in the PDF range', () => {
		const root = textLayer([
			{ text: 'procedures', rect: box(0, 0, 60, 10) },
			{ text: '[1]', rect: box(0, 13, 12, 10) },
			{ text: '–', rect: box(12, 13, 5, 10) },
			{ text: '[3]. These systems', rect: box(17, 13, 90, 10) }
		]);
		for (const x of [4, 14, 22]) {
			expect(pdfCitationAtPoint(root, { x, y: 18 }, new Set([1, 2, 3]), ['bracketed'])?.numbers).toEqual([1, 2, 3]);
		}
	});
	it('rejects a PDF dimension whose font geometry resembles a raised citation', () => {
		const root = textLayer([
			{ text: 'NdFeB N45, Ø8 ', rect: box(0, 10, 90, 14) },
			{ text: '(3)', rect: box(91, 8, 12, 8) },
			{ text: ' × 4 mm', rect: box(104, 10, 45, 14) }
		]);
		const refs = [{ ...reference('Gwisai, T.', '2022', 3), page_index: 18 }];
		expect(pdfCitationAtPoint(root, { x: 97, y: 12 }, new Set([3]), ['superscript'], refs)).toBeNull();
		expect(pdfCitationAtPoint(root, { x: 97, y: 12 }, new Set([3]), ['parenthesized'], refs, null, 18)).toBeNull();
	});
	it('decodes PDF.js explicit internal link destinations and ignores external links', () => {
		const target = (href: string, internal: boolean) => {
			const anchor = {
				closest: (selector: string) => selector === 'a[href]' || (internal && selector === '[data-internal-link]') ? anchor : null,
				getAttribute: () => href
			};
			return anchor as unknown as Element;
		};
		const href = '#' + encodeURIComponent(JSON.stringify([{ num: 176, gen: 0 }, { name: 'XYZ' }, 302, 535, null]));
		expect(pdfCitationLinkDestination(target(href, true))).toEqual({ num: 176, gen: 0 });
		expect(pdfCitationLinkDestination(target('#%5B13,%7B%22name%22%3A%22Fit%22%7D%5D', true))).toBe(13);
		expect(pdfCitationLinkDestination(target(href, false))).toBeNull();
		expect(pdfCitationLinkDestination(target('#%5Bbroken', true))).toBeNull();
	});
	it('matches a parenthesized PDF reference range when its link targets the bibliography', () => {
		const root = textLayer([
			{ text: '(', rect: box(0, 10, 4, 14) },
			{ text: '1', rect: box(4, 10, 7, 14) },
			{ text: '–', rect: box(11, 10, 5, 14) },
			{ text: '3', rect: box(16, 10, 7, 14) },
			{ text: '). However,', rect: box(23, 10, 80, 14) }
		]);
		const refs = [1, 2, 3].map(number => ({ ...reference('Dupont, P.', '2021', number), page_index: 13 }));
		const point = { x: 19, y: 16 };
		const known = new Set([1, 2, 3]);
		expect(pdfCitationAtPoint(root, point, known, [], refs, null, 13)?.numbers).toEqual([1, 2, 3]);
		expect(pdfCitationAtPoint(root, point, known, ['parenthesized'], refs)?.numbers).toEqual([1, 2, 3]);
		expect(pdfCitationAtPoint(root, point, known, [], refs, null, 1)).toBeNull();
		expect(pdfCitationAtPoint(root, point, known, [], refs)).toBeNull();
		const equation = textLayer([{ text: 'Eq. (2)', rect: box(0, 10, 60, 14) }]);
		expect(pdfCitationAtPoint(equation, { x: 48, y: 16 }, known, ['parenthesized'], refs, null, 13)).toBeNull();
	});
	it('hits Science parentheses, italic digits and separators in the PDF.js text layer', () => {
		const root = textLayer([
			{ text: 'organization occur in eusocial insects (', rect: box(0, 10, 160, 14) },
			{ text: '1', rect: box(160, 10, 8, 14) },
			{ text: '–', rect: box(168, 10, 8, 14) },
			{ text: '3', rect: box(176, 10, 8, 14) },
			{ text: '), gre-', rect: box(184, 10, 35, 14) }
		]);
		for (const x of [158, 164, 172, 180, 186]) {
			expect(pdfCitationAtPoint(root, { x, y: 17 }, new Set([1, 2, 3]), ['parenthesized'])?.numbers).toEqual([1, 2, 3]);
		}
		expect(pdfCitationAtPoint(root, { x: 172, y: 17 }, new Set([1, 2, 3]), ['superscript'])).toBeNull();
	});
	it('does not promote the original Nature list or its author affiliation numbers', () => {
		const list = textLayer([
			{ text: '(1) magnetic neutralization and (2) magnetic reversal.', rect: box(0, 10, 265, 14) }
		]);
		for (const x of [8, 168]) {
			expect(pdfCitationAtPoint(list, { x, y: 17 }, new Set([1, 2]), ['superscript'])).toBeNull();
			expect(pdfCitationAtPoint(list, { x, y: 17 }, new Set([1, 2]), ['parenthesized'])).toBeNull();
		}
		const authors = textLayer([
			{ text: 'Xianqiang Bao', rect: box(0, 10, 90, 14) },
			{ text: '1,2,3,10', rect: box(91, 8, 40, 8) },
			{ text: ', Fan Wang', rect: box(131, 10, 75, 14) }
		]);
		expect(pdfCitationAtPoint(authors, { x: 96, y: 12 }, new Set([1, 2, 3, 10]), ['superscript'])).toBeNull();
	});
	it('uses the PDF link over the same parenthetical group when the pointer is on its unlinked punctuation', () => {
		const root = textLayer([
			{ text: '(', rect: box(0, 10, 4, 14) },
			{ text: '2', rect: box(4, 10, 7, 14) },
			{ text: ',\u00a0', rect: box(11, 10, 6, 14) },
			{ text: '4', rect: box(17, 10, 7, 14) },
			{ text: ', 5)', rect: box(24, 10, 15, 14) },
		]);
		const anchor = (rect: DOMRect) => {
			const link = {
				closest: (selector: string) => selector === 'a[href]' || selector === '[data-internal-link]' ? link : null,
				getBoundingClientRect: () => rect,
				getAttribute: () => '#%5B13%2C%7B%22name%22%3A%22Fit%22%7D%5D'
			};
			return link as unknown as Element;
		};
		const refs = [2, 4, 5].map(number => ({ ...reference('Dupont, P.', '2021', number), page_index: 13 }));
		const point = { x: 14, y: 15 }, known = new Set([2, 4, 5]);
		expect(pdfCitationAtPoint(root, point, known, [], refs, null, 13, anchor(box(4, 10, 7, 14)))?.numbers).toEqual([2, 4, 5]);
		expect(pdfCitationAtPoint(root, point, known, [], refs, null, 13, anchor(box(40, 10, 5, 14)))).toBeNull();
	});
	it('resolves publisher citation destinations and preserves native annotation links', () => {
		const root = textLayer([{ text: 'Text', rect: box(0, 10, 50, 14) }]);
		const rect = box(49, 9, 12, 10);
		const names = ['s41551-025-01479-x.indd:\uFEFF1.\uFEFF Smith, J. Article — title', 'F.citation.1', 'paper.indd:R1:134'];
		for (const [name, expected] of [...names.map(name => [name, [1]] as const), ['F.eq.1', undefined] as const]) {
			const href = '#' + escape(name);
			const anchor = {
				closest: (selector: string) => selector === 'a[href]' || selector === '[data-internal-link]' ? anchor : null,
				getAttribute: () => href,
				getBoundingClientRect: () => rect
			};
			const target = anchor as unknown as Element;
			const known = new Set([1]);
			expect(pdfCitationLinkDestination(target)).toBe(name);
			expect(pdfCitationAtPoint(root, { x: 54, y: 14 }, known, [], [], target)?.numbers).toEqual(expected);
			expect(pdfCitationAtPoint(root, { x: 20, y: 14 }, known, [], [], target)).toBeNull();
			expect(target.getAttribute('href')).toBe(href);
		}
	});
	it('does not turn equation labels into parenthesized citations', () => {
		const root = textLayer([{ text: 'Eq. (2)', rect: box(0, 10, 60, 14) }]);
		expect(pdfCitationAtPoint(root, { x: 48, y: 16 }, new Set([2]), ['parenthesized'])).toBeNull();
		const inverse = textLayer([{ text: 'The encoder ', rect: box(0, 10, 70, 14) }, { text: 'φ−', rect: box(70, 10, 10, 14) }, { text: '1', rect: box(80, 8, 5, 8) }]);
		expect(pdfCitationAtPoint(inverse, { x: 82, y: 12 }, new Set([1]), ['superscript'])).toBeNull();
		const power = textLayer([{text:'The function x',rect:box(0,10,80,14)},{text:'2',rect:box(80,8,5,8)}]);
		expect(pdfCitationAtPoint(power, { x: 82, y: 12 }, new Set([2]), ['superscript'])).toBeNull();
	});
	it('resolves Unicode superscript citations at their own glyph positions, excluding powers', () => {
		const root = textLayer([{ text: 'Prior results²⁸–³¹', rect: box(0, 10, 180, 14) }]);
		expect(pdfCitationAtPoint(root, { x: 158, y: 16 }, new Set([28, 29, 30, 31]), ['superscript'])?.numbers).toEqual([28, 29, 30, 31]);
		expect(pdfCitationAtPoint(textLayer([{ text: 'x²', rect: box(0, 10, 20, 14) }]), { x: 16, y: 16 }, new Set([2]), ['superscript'])).toBeNull();
	});
	it('matches author/year citations to references without inventing a reference number', () => {
		const refs = [reference('Smith, J.; Jones, A.', '2020'), reference('Brown, K.', '2021', 4)];
		const text = 'Smith et al. (2020) and Brown, 2021; unrelated Brown (1999).';
		const matches = libraryAuthorYearCitations(text, refs);
		expect(matches.map(match => match.items?.[0])).toEqual(refs);
		expect(matches[0].numbers).toEqual([]);
		expect(linkLibraryCitations(text, new Set([4]), refs, '', ['author-year'])).toContain('[Smith et al. (2020)](#cite-0)');
		const root = textLayer([{ text: 'Smith et al. (2020)', rect: box(0, 10, 150, 14) }]);
		expect(pdfCitationAtPoint(root, { x: 50, y: 16 }, new Set(), ['author-year'], refs)?.items).toEqual([refs[0]]);
	});
	it('links both years in the IJRR citation using the bibliography entries for Liu', () => {
		const refs = [reference('Liu, Y.; Chen, H.; Zou, Q.', '2023'), reference('Liu, Y.; Wang, Y.; Fang, K.', '2025'),
			reference('Xie, L.; Yang, Z.', '2025')];
		const text = 'is tractable in real time (Liu et al., 2023, 2025).';
		const match = libraryAuthorYearCitations(text, refs);
		expect(match).toHaveLength(1);
		expect(match[0].items).toEqual(refs.slice(0, 2));
		expect(linkLibraryCitations('可以实时处理（Liu et al.，2023，2025）。', new Set(), refs, text, ['author-year']))
			.toBe('可以实时处理（[Liu et al.，2023，2025）](#cite-0,1)。');
		expect(linkLibraryCitations('$Liu (2023, 2025)$', new Set(), refs, '', ['author-year'])).toBe('$Liu (2023, 2025)$');
		const root = textLayer([
			{ text: 'is tractable in real time (Liu et al., ', rect: box(0, 10, 155, 14) },
			{ text: '2023, ', rect: box(155, 10, 35, 14) },
			{ text: '2025).', rect: box(190, 10, 30, 14) }
		]);
		expect(pdfCitationAtPoint(root, { x: 203, y: 17 }, new Set(), ['author-year'], refs)?.items).toEqual(refs.slice(0, 2));
	});
});
