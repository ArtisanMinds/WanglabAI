import type { LibraryCitationStyle, LibraryReference } from '$lib/apis/library';
import { pdfSourceTextLines, pdfSourceTextRect } from './pdfReader';

export function citationExclusionRects(item: { kind?: string | null; page_index: number;
	bbox?: readonly number[] | null; meta?: Record<string, unknown> }) {
	const page = item.page_index + 1;
	const bbox = item.bbox;
	// A page-sized fallback records an unlocated bibliography item.
	if (item.kind === 'reference' && bbox?.[0] === 0 && bbox[1] === 0 && bbox[2] === 1 && bbox[3] === 1)
		return pdfSourceTextLines(item.meta?.source_lines, page).map(line => pdfSourceTextRect(page, line.bbox));
	return bbox ? [pdfSourceTextRect(page, bbox)] : [];
}

/** One heading per citation, including journals that omit article titles. */
export function referenceHeading(item: LibraryReference) {
	const label = item.label?.trim() || '';
	const number = item.number ?? label.match(/^(?:\[(\d+)\]|(\d+)[.)]?)$/)?.slice(1).find(Boolean);
	const text = item.text?.trim() || '';
	const prefix = text.match(/^(?:\[(\d+)\]|\((\d+)\)|(?:([0-9]+)[.)]))\s*/);
	const printed = prefix && number != null && Number(prefix[1] || prefix[2] || prefix[3]) === Number(number)
		? text.slice(prefix[0].length) : text;
	return { number, heading: item.title || printed || item.authors || label, structured: !!item.title || !printed };
}

/** Numbered scholarly citations; avoid matching Markdown link labels. */
export const libraryCitationPattern = () => /[\[［]\s*\d{1,4}(?:(?:\s*[-−–—,，;；]\s*|[ \t\u00a0]+)\d{1,4})*\s*[\]］](?:\s*[-−–—]\s*[\[［]\s*\d{1,4}\s*[\]］])?(?!\()/g;
const parentheticalNumber = '[*_]{0,2}\\d{1,3}[*_]{0,2}';
const parenthesizedCitationPattern = () => new RegExp(`[(（]\\s*(${parentheticalNumber}(?:\\s*[-−–—,，、;；]\\s*${parentheticalNumber})*)\\s*[)）]`, 'g');
const bareRangePattern = () => /(?<![\d.[［(（])\d{1,4}[ \t]*[-−–—][ \t]*\d{1,4}(?![\d\]］)）]|\.\d)/g;
const explicitReference = /(?:\brefs?\.?|\breferences?|\bcitations?|文献|参考文献)\s*$/i;
const structuralCitationPrefix = /(?:\b(?:eqs?|equations?|figs?|figures?|tabs?|tables?|secs?|sections?|algorithms?|footnotes?|notes?|items?|steps?)\.?|图|表|式|方程|章节|算法|编号|步骤|坐标|向量|脚注|注释|第)\s*$/iu;
const bracketedFormulaPrefix = /(?:\b(?:array|indices|vector|matrix)|数组|索引|向量|矩阵)\s*[:：]\s*$/iu;
const parenthesizedFormulaPrefix = /(?:[+⁻−\-^_=]|(?:^|[^\p{L}])[A-Za-zα-ω]|\b(?:coordinates?|vectors?|matrix|points?|values?)|[⌀Øø∅\x1f]\s*\d+(?:\.\d+)?)\s*$/iu;
const measurementSuffix = /^\s*(?:[×⋅*÷=+^_°%]|(?:mm|cm|µm|μm|nm|km|kg|mg|ms|MPa|kPa|Hz|kHz|K|mT|µL|μL|mL)\b)/u;
const parenthesizedFormula = (before: string, after: string) => structuralCitationPrefix.test(before)
	|| parenthesizedFormulaPrefix.test(before) || measurementSuffix.test(after);

const superscriptDigits = '⁰¹²³⁴⁵⁶⁷⁸⁹';
const unicodeCitation = () => /[⁰¹²³⁴⁵⁶⁷⁸⁹]+(?:(?:[ \t]*[⁻−–—,，;；-][ \t]*|[ \t]+)[⁰¹²³⁴⁵⁶⁷⁸⁹]+|[ \t]*[–—-][ \t]*\d{1,4}(?!\d))*/g;
const plainSuperscript = (text: string) => text.replace(/[⁰¹²³⁴⁵⁶⁷⁸⁹]/g, digit => String(superscriptDigits.indexOf(digit))).replace(/⁻/g, '-').replace(/⁽/g, '(').replace(/⁾/g, ')');

export function libraryCitationNumbers(list: string): number[] {
	return [...new Set(citationList(list).split(/[,，]/).flatMap(part => {
		const [start, end] = part.split(/[-−–—]/).map(value => Number(value.trim()));
		if (!Number.isInteger(start) || start < 1) return [];
		return end && end > start && end - start < 30 ? Array.from({ length: end - start + 1 }, (_, index) => start + index) : [start];
	}))];
}

type CitationMatch = { start: number; end: number; numbers: number[]; items?: LibraryReference[] };
const escaped = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

/** Match only author/year pairs actually present in this paper's bibliography. */
export function libraryAuthorYearCitations(text: string, references: LibraryReference[]): CitationMatch[] {
	const matches = new Map<string, CitationMatch>();
	const yearPattern = '(?:18|19|20)\\d{2}[a-z]?';
	for (const item of references) {
		const year = /\b(?:18|19|20)\d{2}[a-z]?\b/i.exec(item.year ?? '')?.[0];
		if (!year || !item.authors) continue;
		// Zotero's local reference processor also distinguishes author/year from numbered entries.
		// Names come from the actual reference, rather than treating every printed year as a citation.
		const names = [...new Set((item.authors.match(/[\p{L}][\p{L}’'-]+/gu) ?? []).filter(name => !/^(?:and|et|al|the)$/i.test(name)))];
		if (!names.length) continue;
		const author = `(?:${names.map(escaped).join('|')})`;
		const pattern = new RegExp(`(?<![\\p{L}])${author}(?:\\s+(?:et\\s+al\\.?|(?:and|&)\\s+${author}))?\\s*(?:[(（]\\s*|[,，]\\s*)(${yearPattern}(?:\\s*[,，]\\s*${yearPattern})*)(?!\\d)(?:\\s*[)）])?`, 'giu');
		const bibliographyYear = new RegExp(`^${escaped(year)}[a-z]?$`, 'i');
		for (const match of text.matchAll(pattern)) {
			if (!match[1].split(/\s*[,，]\s*/).some(value => bibliographyYear.test(value))) continue;
			const start = match.index!, end = start + match[0].length, key = `${start}:${end}`;
			const found = matches.get(key) ?? { start, end, numbers: [], items: [] };
			found.items!.push(item);
			if (item.number !== null) found.numbers.push(item.number);
			matches.set(key, found);
		}
	}
	// A shorter surname match can occur inside "Smith and Jones (2020)".
	return [...matches.values()].filter(match => ![...matches.values()].some(other => other !== match && other.start <= match.start && other.end >= match.end && other.end - other.start > match.end - match.start));
}

/** Whitespace between complete citation numbers means separate citations, never concatenation. */
const citationList = (value: string) => plainSuperscript(value)
	.replace(/[\[\]［］]/g, '').replace(/[−]/g, '-').replace(/[;；、]/g, ',')
	.replace(/(\d)[ \t\u00a0]+(?=\d)/g, '$1,').replace(/\s*([,，–—-])\s*/g, '$1').trim();
const scriptNumber = '[0-9⁰¹²³⁴⁵⁶⁷⁸⁹,，;；⁻−–— \\t-]+';
const scriptAtom = `(?:<sup>${scriptNumber}<\\/sup>|&lt;sup&gt;${scriptNumber}&lt;\\/sup&gt;)`;
const scriptRun = `${scriptAtom}(?:[ \\t]*[,，;；–—-]?[ \\t]*${scriptAtom})*(?:[ \\t]*[–—-][ \\t]*\\d{1,4}(?!\\d))?`;
const numericScriptRun = new RegExp(`^${scriptRun}$`, 'i');
const protectedCitationSpans = () => new RegExp([
	'```[\\s\\S]*?```', '~~~[\\s\\S]*?~~~', '`+[^`\\n]*`+',
	'!?\\[[^\\]\\n]*\\]\\([^\\n)]*\\)',
	'\\$\\$[\\s\\S]*?\\$\\$', '\\$[^$\\n]*\\$',
	'\\\\\\([\\s\\S]*?\\\\\\)', '\\\\\\[[\\s\\S]*?\\\\\\]',
	scriptRun, '<!--[\\s\\S]*?-->', '<[^>]+>'
].join('|'), 'gi');
const isVariablePower = (prefix: string) => /[+⁻−\-^_=]\s*$/.test(prefix)
	|| /(?:^|[^\p{L}])[A-Za-zα-ω]\s*$/u.test(prefix)
	|| /[\])}]\s*$/.test(prefix);
const affiliationMarker = (before: string, after: string) => /^\p{Lu}[\p{Ll}\p{M}’'-]+\s+\p{Lu}/u.test(after)
	|| (/^\s*[,;&]/.test(after)
		&& /(?:^|[\n,;&]|\band)\s*\p{Lu}[\p{Ll}\p{M}’'-]+(?:[ \u00a0]+(?:\p{Lu}[\p{Ll}\p{M}’'-]+|\p{Lu}\.)){1,3}\s*$/u.test(before));
const raisedCitation = (list: string, known: Set<number>) => {
	const normalized = citationList(list), numbers = libraryCitationNumbers(normalized);
	return numbers.length && numbers.every(number => known.has(number))
		? `[<sup>${normalized}</sup>](#ref-${normalized})` : null;
};

function parenthesizedMarkers(text: string) {
	let listItem: number | null = null;
	let listEnd = 0;
	return [...text.matchAll(parenthesizedCitationPattern())].map(match => {
		const start = match.index!, end = start + match[0].length;
		const before = text.slice(0, start), after = text.slice(end);
		const label = citationList(match[1].replace(/[*_]/g, ''));
		const numbers = libraryCitationNumbers(label);
		const listText = text.slice(listEnd, start);
		const startsItem = /^\s*[\p{L}]/u.test(after) && (/(?:^|\n|[:：])[^\S\n]*$/.test(before)
			|| (listItem !== null && numbers[0] === listItem + 1 && !/[.!?。！？]/.test(listText)
				&& /(?:[,，;；]|\b(?:and|or)|以及|和|或|、)\s*$/iu.test(listText)));
		const list = startsItem && numbers.length === 1;
		listItem = list ? numbers[0] : null;
		listEnd = end;
		return { start, end, numbers, label, text: match[0], excluded: list || parenthesizedFormula(before, after) };
	});
}

function sourceCitationEvidence(source: string, known: Set<number>, styles: readonly LibraryCitationStyle[]) {
	const parenthesized = new Map<string, boolean>();
	const ranges = new Set<string>();
	const protectedSpans = [...source.matchAll(protectedCitationSpans())];
	const isProtected = (index: number) => protectedSpans.some(span => index >= span.index! && index < span.index! + span[0].length);
	if (styles.includes('bracketed')) {
		for (const match of source.matchAll(libraryCitationPattern())) {
			const numbers = libraryCitationNumbers(match[0]);
			const before = source.slice(0, match.index);
			if (numbers.length > 1 && !isProtected(match.index!) && !isVariablePower(before)
				&& !structuralCitationPrefix.test(before) && !bracketedFormulaPrefix.test(before)) ranges.add(numbers.join(','));
		}
	}
	if (styles.includes('parenthesized')) {
		for (const match of parenthesizedMarkers(source)) {
			if (!match.numbers.length || !match.numbers.every(number => known.has(number))) continue;
			const key = match.numbers.join(',');
			parenthesized.set(key, !match.excluded && !isProtected(match.start) && parenthesized.get(key) !== false);
		}
	}
	return { parenthesized, ranges };
}

/** Older guide text flattened raised digits. Require the same unambiguous marker in its saved source paragraph. */
export function restoreFlattenedCitations(text: string, source: string, known: Set<number>, styles: readonly LibraryCitationStyle[] = []): string {
	if (!known.size || !styles.includes('superscript')) return text;
	const sourceMarkers = new Map<string, number>();
	const suffix = /(?<=[\p{L}]{2})(\d{1,3}(?:[–—,]\d{1,3})*)(?=[.,;。；，])/gu;
	const sourceSpans = [...source.matchAll(protectedCitationSpans())];
	for (const match of source.matchAll(suffix)) {
		const key = match[1];
		const numbers = libraryCitationNumbers(key);
		if (numbers.length && numbers.every(number => known.has(number))
			&& !sourceSpans.some(span => match.index! >= span.index! && match.index! < span.index! + span[0].length)) {
			sourceMarkers.set(key, (sourceMarkers.get(key) ?? 0) + 1);
		}
	}
	const translated = /(?<=[\p{Script=Han}]{2})(\d{1,3}(?:[–—,]\d{1,3})*)(?=[。；，])/gu;
	const matches = [...text.matchAll(translated)];
	const protectedSpans = [...text.matchAll(protectedCitationSpans())];
	for (const match of matches.reverse()) {
		const start = match.index!;
		if (sourceMarkers.get(match[1]) !== 1 || matches.filter(other => other[1] === match[1]).length !== 1) continue;
		if (protectedSpans.some(span => start >= span.index! && start < span.index! + span[0].length)) continue;
		if (/(?:图|表|式|方程|章节|步骤|算法|图像|编号|型号|版本|组别|样本|试验|患者|受试者|第)\s*$/u.test(text.slice(0, start))) continue;
		text = text.slice(0, start) + `<sup>${match[1]}</sup>` + text.slice(start + match[0].length);
	}
	return text;
}

/** Leave math, code, existing links and arbitrary HTML outside citation rewriting. */
export function linkLibraryCitations(text: string, known: Set<number>, references: LibraryReference[] = [], source = '', styles: readonly LibraryCitationStyle[] = []): string {
	const { parenthesized, ranges } = sourceCitationEvidence(source, known, styles);
	const hasRaisedCitation = (before: string, after: string) => (styles.includes('superscript') || explicitReference.test(before))
		&& !isVariablePower(before) && !structuralCitationPrefix.test(before) && !measurementSuffix.test(after)
		&& !affiliationMarker(before, after);
	const parenthetical = parenthesizedMarkers(text);
	const prose = (part: string, prefix: string) => {
		const matches: (CitationMatch & { marker: string })[] = [...part.matchAll(libraryCitationPattern())]
			.filter(match => {
				const before = prefix + part.slice(0, match.index);
				return (styles.includes('bracketed') || explicitReference.test(before)) && !isVariablePower(before)
					&& !structuralCitationPrefix.test(before) && !bracketedFormulaPrefix.test(before)
					&& !measurementSuffix.test(part.slice(match.index! + match[0].length))
					&& libraryCitationNumbers(match[0]).some(number => known.has(number));
			})
			.map(match => ({ start: match.index!, end: match.index! + match[0].length, numbers: libraryCitationNumbers(match[0]), marker: `[${match[0].replace(/[\[\]]/g, '\\$&')}](#ref-${citationList(match[0])})` }));
		for (const entry of parenthetical) {
			const { numbers } = entry, start = entry.start - prefix.length, end = entry.end - prefix.length;
			if (start < 0 || end > part.length || entry.excluded || !numbers.length || !numbers.every(number => known.has(number))) continue;
			const before = text.slice(0, entry.start);
			if (!explicitReference.test(before) && !parenthesized.get(numbers.join(','))) continue;
			const marker = `[${entry.text}](#ref-${entry.label})`;
			matches.push({ start, end, numbers, marker });
		}
		for (const match of part.matchAll(bareRangePattern())) {
			const start = match.index!, end = start + match[0].length, before = prefix + part.slice(0, start);
			const numbers = libraryCitationNumbers(match[0]);
			if (numbers.length < 2 || !numbers.some(number => known.has(number)) || matches.some(other => start < other.end && end > other.start)) continue;
			const retained = ranges.has(numbers.join(',')) && !structuralCitationPrefix.test(before)
				&& /^\s*(?:[。；、.!?;，,）)]|$)/.test(part.slice(end));
			if (!explicitReference.test(before) && !retained) continue;
			matches.push({ start, end, numbers, marker: `[${match[0]}](#ref-${citationList(match[0])})` });
		}
		for (const match of [...part.matchAll(/\^\{([\d,，;；–— \t-]+)\}/g), ...part.matchAll(unicodeCitation())]) {
			const list = citationList(match[1] ?? match[0]), start = match.index!;
			const marker = raisedCitation(list, known);
			if (!marker || !hasRaisedCitation(prefix + part.slice(0, start), part.slice(start + match[0].length))) continue;
			matches.push({ start, end: start + match[0].length, numbers: libraryCitationNumbers(list), marker });
		}
		for (const match of styles.includes('author-year') ? libraryAuthorYearCitations(part, references) : []) {
			if (matches.some(other => match.start < other.end && match.end > other.start)) continue;
			const indices = match.items!.map(item => references.indexOf(item));
			matches.push({ ...match, marker: `[${part.slice(match.start, match.end).replace(/[\[\]]/g, '\\$&')}](#cite-${indices.join(',')})` });
		}
		for (const match of matches.sort((a, b) => b.start - a.start)) part = part.slice(0, match.start) + match.marker + part.slice(match.end);
		return part;
	};
	let result = '', offset = 0;
	for (const span of text.matchAll(protectedCitationSpans())) {
		const start = span.index!, original = span[0], prefix = text.slice(0, start);
		result += prose(text.slice(offset, start), text.slice(0, offset));
		if (numericScriptRun.test(original) && !isVariablePower(prefix)) {
			const list = citationList(original.replace(/(?:<\/sup>|&lt;\/sup&gt;)[ \t]*(?=(?:<sup>|&lt;sup&gt;))/gi, ' ')
				.replace(/<\/?sup>|&lt;\/?sup&gt;/gi, ''));
			// Exact numeric wrappers are safe to render even when the bibliography is incomplete.
			// A variable power remains raised text and never opens a reference card.
			result += (hasRaisedCitation(prefix, text.slice(start + original.length)) && raisedCitation(list, known)) || `<sup>${list}</sup>`;
		} else {
			const citationMath = /^\$\{?\}?\s*\^\{([\d,，;；–— \t-]+)\}\$$/.exec(original);
			result += citationMath && hasRaisedCitation(prefix, text.slice(start + original.length)) ? raisedCitation(citationMath[1], known) ?? original : original;
		}
		offset = start + original.length;
	}
	return result + prose(text.slice(offset), text.slice(0, offset));
}

type TextEntry = { node: Text; start: number; end: number };
const nearPoint = (rect: DOMRect, point: { x: number; y: number }) => rect.width > 0 && rect.height > 0 && point.x >= rect.left - 2 && point.x <= rect.right + 2 && point.y >= rect.top - 2 && point.y <= rect.bottom + 2;
const overlaps = (rect: DOMRect, other: DOMRect) => rect.left < other.right && rect.right > other.left
	&& rect.top < other.bottom && rect.bottom > other.top;

/** Find native links beside a citation's unlinked punctuation in the PDF text layer. */
export function pdfNearbyCitationLinks(layer: HTMLElement, point: { x: number; y: number }): HTMLAnchorElement[] {
	const links = layer.closest('.page')?.querySelectorAll<HTMLAnchorElement>('.annotationLayer [data-internal-link] a[href]');
	return Array.from(links ?? []).flatMap(anchor => {
		if (pdfStructuralLink(anchor)) return [];
		const rect = anchor.getBoundingClientRect();
		const distance = Math.max(rect.left - point.x, point.x - rect.right, 0);
		return rect.width > 0 && point.y >= rect.top - 2 && point.y <= rect.bottom + 2 && distance <= rect.height
			? [{ anchor, distance }] : [];
	}).sort((a, b) => a.distance - b.distance).map(({ anchor }) => anchor);
}

/** PDF.js keeps real document links above text. Resolve their text without changing the link. */
export function pdfStructuralLink(target: Element | null): boolean {
	const anchor = target?.closest('a[href]');
	const href = anchor?.getAttribute?.('href') ?? '';
	const destination = href.split('#')[1] ?? '';
	return /(?:^|[_:./-])(?:equ(?:ation)?|eqn?|fig(?:ure)?|tab(?:le)?|sec(?:tion)?|alg(?:orithm)?|footnote|fn|aff(?:iliation)?)[_.:-]?\d/i.test(destination);
}

export function pdfCitationTextLayer(target: Element | null): HTMLElement | null {
	if (pdfStructuralLink(target)) return null;
	return target?.closest<HTMLElement>('.textLayer, [data-library-ocr]')
		?? (target?.closest('.annotationLayer') ? target.closest('.page')?.querySelector<HTMLElement>('.textLayer') ?? null : null);
}

type PdfPageReference = { num: number; gen: number };

/** PDF.js uses legacy escape for named destinations and JSON page references. */
export function pdfCitationLinkDestination(target: Element | null): number | PdfPageReference | string | null {
	const anchor = target?.closest('a[href]');
	if (!anchor?.closest('[data-internal-link]')) return null;
	const fragment = anchor.getAttribute('href')?.split('#')[1];
	if (!fragment) return null;
	try {
		const decoded = unescape(fragment);
		if (!decoded.startsWith('[')) return decoded;
		const destination: unknown = JSON.parse(decoded);
		if (!Array.isArray(destination)) return null;
		const page = destination[0];
		if (Number.isInteger(page) && page >= 0) return page;
		if (page && Number.isInteger(page.num) && page.num > 0 && Number.isInteger(page.gen) && page.gen >= 0)
			return { num: page.num, gen: page.gen };
	} catch {
		return null;
	}
	return null;
}

function pdfLinkedReferenceNumber(target?: Element | null): number {
	const destination = pdfCitationLinkDestination(target ?? null);
	if (typeof destination !== 'string') return 0;
	const name = destination.replace(/\uFEFF|ï»¿/g, '');
	return Number(/(?:^|[_:.\/-])(?:cr|ref(?:erence)?|citation|bib(?:r|liography)?)[_.:-]?(\d+)(?=$|[:._])/i.exec(name)?.[1]
		?? /(?:\.indd:)(?:R(\d+):|(\d+)\.(?:\s|$))/i.exec(name)?.slice(1).find(Boolean) ?? 0);
}

/** Small raised numeric runs are citations only beside normal prose, never inside a formula. */
export function isPdfSuperscriptCitation(marker: Pick<DOMRect, 'left' | 'right' | 'top' | 'bottom' | 'height'>, neighbours: Pick<DOMRect, 'left' | 'right' | 'top' | 'bottom' | 'height'>[]): boolean {
	return neighbours.some(body => body.height > marker.height * 1.12 && marker.height >= body.height * .35
		&& marker.bottom < body.bottom - body.height * .12 && marker.top >= body.top - body.height * .45
		&& marker.top <= body.top + body.height * .08
		&& marker.left >= body.right - body.height * .2 && marker.left - body.right <= body.height * 1.5);
}

/** Resolve real PDF.js/OCR geometry, including split spans, superscripts and author/year citations. */
export function pdfCitationAtPoint(root: HTMLElement, point: { x: number; y: number }, known: Set<number>, styles: readonly LibraryCitationStyle[] = [], references: LibraryReference[] = [], target?: Element | null, destinationPage?: number | null, destinationTarget = target): { numbers: number[]; rect: DOMRect; items?: LibraryReference[] } | null {
	if (!known.size && !references.length) return null;
	if (pdfStructuralLink(target ?? null)) return null;
	const referenceNumber = pdfLinkedReferenceNumber(destinationTarget);
	const walker = root.ownerDocument.createTreeWalker(root, 4 /* SHOW_TEXT */);
	const nodes: TextEntry[] = [];
	let text = '';
	for (let node = walker.nextNode() as Text | null; node; node = walker.nextNode() as Text | null) {
		if (node.parentElement?.closest('.endOfContent')) continue;
		// PDF spans need a word boundary between ordinary words but not split citation digits.
		const previous = nodes.at(-1)?.node;
		if (previous?.parentElement?.nextElementSibling?.tagName === 'BR') text += '\n';
		else if (previous && /[\p{L}]$/u.test(previous.data) && /^[\p{L}]/u.test(node.data)) text += ' ';
		nodes.push({ node, start: text.length, end: text.length + node.length }); text += node.data;
	}
	const rectsFor = (match: { start: number; end: number }): DOMRect[] => {
		const start = nodes.find(entry => entry.end > match.start), end = nodes.find(entry => entry.end >= match.end);
		if (!start || !end) return [];
		const range = root.ownerDocument.createRange();
		range.setStart(start.node, match.start - start.start); range.setEnd(end.node, match.end - end.start);
		return Array.from(range.getClientRects());
	};
	const markers = [...text.matchAll(libraryCitationPattern())].map(match => ({ start: match.index!, end: match.index! + match[0].length, numbers: libraryCitationNumbers(match[0]) }));
	const candidates: CitationMatch[] = markers.filter(({ start, end }) => {
		const before = text.slice(0, start);
		return (styles.includes('bracketed') || explicitReference.test(before)) && !isVariablePower(before)
			&& !structuralCitationPrefix.test(before) && !bracketedFormulaPrefix.test(before) && !measurementSuffix.test(text.slice(end));
	});
	for (const match of text.matchAll(unicodeCitation())) {
		const start = match.index!, end = start + match[0].length;
		const before = text.slice(0, start), after = text.slice(end);
		if (!(styles.includes('superscript') || explicitReference.test(before)) || isVariablePower(before)
			|| structuralCitationPrefix.test(before) || measurementSuffix.test(after) || affiliationMarker(before, after)) continue;
		candidates.push({ start, end, numbers: libraryCitationNumbers(match[0]) });
	}
	for (const match of parenthesizedMarkers(text)) {
		const { start, end, numbers, excluded } = match;
		markers.push(match);
		if (excluded) continue;
		const linked = numbers.includes(referenceNumber) || (!styles.length && destinationPage != null
			&& references.some(item => item.page_index === destinationPage && item.number !== null && numbers.includes(item.number)));
		if (!linked && !styles.includes('parenthesized') && !explicitReference.test(text.slice(0, start))) continue;
		const rects = rectsFor({ start, end });
		const hit = rects.find(rect => nearPoint(rect, point));
		if (!hit) continue;
		const targetRect = destinationTarget?.closest('a[href]')?.getBoundingClientRect();
		if (linked && targetRect && !rects.some(rect => overlaps(rect, targetRect))) continue;
		if (numbers.some(number => known.has(number))) return { numbers, rect: hit };
	}
	if (styles.includes('author-year')) candidates.push(...libraryAuthorYearCitations(text, references));
	for (const match of candidates) {
		if (!match.items?.length && !match.numbers.some(number => known.has(number))) continue;
		const rect = rectsFor(match).find(rect => nearPoint(rect, point));
		if (rect) return { numbers: match.numbers, rect, ...(match.items ? { items: match.items } : {}) };
	}
	if (markers.some(match => rectsFor(match).some(rect => nearPoint(rect, point)))) return null;
	for (const match of styles.includes('superscript') ? text.matchAll(/(?<!\d)(\d{1,4}(?:(?:[ \t]*[-−–—,，;；][ \t]*|[ \t]+)\d{1,4})*)(?!\d)/g) : []) {
		const numbers = libraryCitationNumbers(match[1]);
		if (!numbers.length || !numbers.every(number => known.has(number))) continue;
		const start = match.index!, end = start + match[0].length;
		const before = text.slice(0, start), after = text.slice(end);
		if (isVariablePower(before) || structuralCitationPrefix.test(before) || measurementSuffix.test(after)
			|| (affiliationMarker(before, after) && !numbers.includes(referenceNumber))) continue;
		// PDF.js inserts normal-baseline whitespace between split superscript spans.
		// Use only the marker's actual glyph runs when checking whether it is raised.
		const markerEntries = nodes.filter(entry => entry.start < end && entry.end > start && /[\d−–—-]/.test(entry.node.data.slice(Math.max(0, start - entry.start), end - entry.start)));
		if (markerEntries.some(entry => entry.node.parentElement?.closest('.katex, math'))) continue;
		const rects = markerEntries.flatMap(entry => rectsFor({ start: Math.max(start, entry.start), end: Math.min(end, entry.end) }));
		const rect = rects.find(rect => nearPoint(rect, point));
		if (!rect) continue;
		const neighbours = nodes.filter(entry => entry.end <= start || entry.start >= end)
			.filter(entry => /\p{L}{2}/u.test(entry.node.data) && !entry.node.parentElement?.closest('.katex, math'))
			.flatMap(entry => rectsFor(entry));
		const first = rects.reduce((left, rect) => rect.left < left.left ? rect : left, rects[0]);
		if (first && isPdfSuperscriptCitation(first, neighbours)) return { numbers, rect };
	}
	if (referenceNumber && known.has(referenceNumber)) {
		const rect = target?.closest('a[href]')?.getBoundingClientRect();
		if (rect && nearPoint(rect, point)) return { numbers: [referenceNumber], rect };
	}
	return null;
}
