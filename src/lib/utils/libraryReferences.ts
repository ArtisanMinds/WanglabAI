import type { LibraryReference } from '$lib/apis/library';

/** Numbered scholarly citations; avoid matching Markdown link labels. */
export const libraryCitationPattern = () => /\[(\d{1,4}(?:(?:\s*[-–—,，;；]\s*|[ \t]+)\d{1,4})*)\](?!\()/g;

const superscriptDigits = '⁰¹²³⁴⁵⁶⁷⁸⁹';
const unicodeCitation = () => /[⁰¹²³⁴⁵⁶⁷⁸⁹]+(?:(?:[ \t]*[–—,，;；][ \t]*|[ \t]+)[⁰¹²³⁴⁵⁶⁷⁸⁹]+|[ \t]*[–—-][ \t]*\d{1,4}(?!\d))*/g;
const plainSuperscript = (text: string) => text.replace(/[⁰¹²³⁴⁵⁶⁷⁸⁹]/g, digit => String(superscriptDigits.indexOf(digit))).replace(/⁻/g, '-').replace(/⁽/g, '(').replace(/⁾/g, ')');

export function libraryCitationNumbers(list: string): number[] {
	return [...new Set(plainSuperscript(list).replace(/(\d)[ \t]+(?=\d)/g, '$1,').split(/[,，;；]/).flatMap(part => {
		const [start, end] = part.split(/[-–—]/).map(value => Number(value.trim()));
		if (!Number.isInteger(start) || start < 1) return [];
		return end && end > start && end - start < 30 ? Array.from({ length: end - start + 1 }, (_, index) => start + index) : [start];
	}))];
}

type CitationMatch = { start: number; end: number; numbers: number[]; items?: LibraryReference[] };
const escaped = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

/** Match only author/year pairs actually present in this paper's bibliography. */
export function libraryAuthorYearCitations(text: string, references: LibraryReference[]): CitationMatch[] {
	const matches = new Map<string, CitationMatch>();
	for (const item of references) {
		const year = /\b(?:18|19|20)\d{2}[a-z]?\b/i.exec(item.year ?? '')?.[0];
		if (!year || !item.authors) continue;
		// Zotero's local reference processor also distinguishes author/year from numbered entries.
		// Names come from the actual reference, rather than treating every printed year as a citation.
		const names = [...new Set((item.authors.match(/[\p{L}][\p{L}’'-]+/gu) ?? []).filter(name => !/^(?:and|et|al|the)$/i.test(name)))];
		if (!names.length) continue;
		const author = `(?:${names.map(escaped).join('|')})`;
		const pattern = new RegExp(`(?<![\\p{L}])${author}(?:\\s+(?:et\\s+al\\.?|(?:and|&)\\s+${author}))?\\s*(?:\\(\\s*|,\\s*)${escaped(year)}[a-z]?(?:\\s*\\))?`, 'giu');
		for (const match of text.matchAll(pattern)) {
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
	.replace(/[−]/g, '-').replace(/[;；]/g, ',')
	.replace(/(\d)[ \t]+(?=\d)/g, '$1,').replace(/\s*([,，–—-])\s*/g, '$1').trim();
const scriptNumber = '[0-9⁰¹²³⁴⁵⁶⁷⁸⁹,，;；–— \\t-]+';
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
const isVariablePower = (prefix: string) => /[+−\-^_=]\s*$/.test(prefix)
	|| /(?:^|[^\p{L}])[A-Za-zα-ω]\s*$/u.test(prefix)
	|| /[\])}]\s*$/.test(prefix);
const raisedCitation = (list: string, known: Set<number>) => {
	const normalized = citationList(list), numbers = libraryCitationNumbers(normalized);
	return numbers.length && numbers.every(number => known.has(number))
		? `[<sup>${normalized}</sup>](#ref-${normalized})` : null;
};

/** Leave math, code, existing links and arbitrary HTML outside citation rewriting. */
export function linkLibraryCitations(text: string, known: Set<number>, references: LibraryReference[] = []): string {
	const prose = (part: string, prefix: string) => {
		const matches: (CitationMatch & { marker: string })[] = [...part.matchAll(libraryCitationPattern())]
			.filter(match => libraryCitationNumbers(match[1]).some(number => known.has(number)) && !isVariablePower(prefix + part.slice(0, match.index)))
			.map(match => ({ start: match.index!, end: match.index! + match[0].length, numbers: libraryCitationNumbers(match[1]), marker: `[\\[${match[1]}\\]](#ref-${citationList(match[1])})` }));
		for (const match of [...part.matchAll(/\^\{([\d,，;；–— \t-]+)\}/g), ...part.matchAll(unicodeCitation())]) {
			const list = citationList(match[1] ?? match[0]), start = match.index!;
			const marker = raisedCitation(list, known);
			if (!marker || isVariablePower(prefix + part.slice(0, start))) continue;
			matches.push({ start, end: start + match[0].length, numbers: libraryCitationNumbers(list), marker });
		}
		for (const match of libraryAuthorYearCitations(part, references)) {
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
			result += raisedCitation(list, known) || `<sup>${list}</sup>`;
		} else {
			const citationMath = /^\$\{?\}?\s*\^\{([\d,，;；–— \t-]+)\}\$$/.exec(original);
			result += citationMath && !isVariablePower(prefix) ? raisedCitation(citationMath[1], known) ?? original : original;
		}
		offset = start + original.length;
	}
	return result + prose(text.slice(offset), text.slice(0, offset));
}

type TextEntry = { node: Text; start: number; end: number };
const nearPoint = (rect: DOMRect, point: { x: number; y: number }) => rect.width > 0 && rect.height > 0 && point.x >= rect.left - 2 && point.x <= rect.right + 2 && point.y >= rect.top - 2 && point.y <= rect.bottom + 2;

/** PDF.js keeps real document links above text. Resolve their text without changing the link. */
export function pdfStructuralLink(target: Element | null): boolean {
	const anchor = target?.closest('a[href]');
	const href = anchor?.getAttribute?.('href') ?? '';
	const destination = href.split('#')[1] ?? '';
	return /(?:^|[_:./-])(?:equ(?:ation)?|eqn?|fig(?:ure)?|tab(?:le)?|sec(?:tion)?|alg(?:orithm)?)[_.:-]?\d/i.test(destination);
}

export function pdfCitationTextLayer(target: Element | null): HTMLElement | null {
	if (pdfStructuralLink(target)) return null;
	return target?.closest<HTMLElement>('.textLayer, [data-library-ocr]')
		?? (target?.closest('.annotationLayer') ? target.closest('.page')?.querySelector<HTMLElement>('.textLayer') ?? null : null);
}

/** Small raised numeric runs are citations only beside normal prose, never inside a formula. */
export function isPdfSuperscriptCitation(marker: Pick<DOMRect, 'left' | 'right' | 'top' | 'bottom' | 'height'>, neighbours: Pick<DOMRect, 'left' | 'right' | 'top' | 'bottom' | 'height'>[]): boolean {
	return neighbours.some(body => body.height > marker.height * 1.12 && marker.height >= body.height * .35
		&& marker.bottom < body.bottom - body.height * .12 && marker.top >= body.top - body.height * .45
		&& marker.top <= body.top + body.height * .08
		&& marker.left >= body.right - body.height * .2 && marker.left - body.right <= body.height * 1.5);
}

/** Resolve real PDF.js/OCR geometry, including split spans, superscripts and author/year citations. */
export function pdfCitationAtPoint(root: HTMLElement, point: { x: number; y: number }, known: Set<number>, references: LibraryReference[] = [], target?: Element | null): { numbers: number[]; rect: DOMRect; items?: LibraryReference[] } | null {
	if (!known.size && !references.length) return null;
	if (pdfStructuralLink(target ?? null)) return null;
	const href = target?.closest('a[href]')?.getAttribute('href') ?? '';
	const referenceNumber = Number(/(?:#|[_:./-])(?:cr|ref(?:erence)?|bib(?:r|liography)?)[_.:-]?(\d+)$/i.exec(href)?.[1]);
	const walker = root.ownerDocument.createTreeWalker(root, 4 /* SHOW_TEXT */);
	const nodes: TextEntry[] = [];
	let text = '';
	for (let node = walker.nextNode() as Text | null; node; node = walker.nextNode() as Text | null) {
		if (node.parentElement?.closest('.endOfContent')) continue;
		// PDF spans need a word boundary between ordinary words but not split citation digits.
		const previous = nodes.at(-1)?.node;
		if (previous && /[\p{L}]$/u.test(previous.data) && /^[\p{L}]/u.test(node.data)) text += ' ';
		nodes.push({ node, start: text.length, end: text.length + node.length }); text += node.data;
	}
	const rectsFor = (match: { start: number; end: number }): DOMRect[] => {
		const start = nodes.find(entry => entry.end > match.start), end = nodes.find(entry => entry.end >= match.end);
		if (!start || !end) return [];
		const range = root.ownerDocument.createRange();
		range.setStart(start.node, match.start - start.start); range.setEnd(end.node, match.end - end.start);
		return Array.from(range.getClientRects());
	};
	const candidates: CitationMatch[] = [...text.matchAll(libraryCitationPattern())].map(match => ({ start: match.index!, end: match.index! + match[0].length, numbers: libraryCitationNumbers(match[1]) }));
	for (const match of text.matchAll(unicodeCitation())) {
		const prefix = text.slice(0, match.index);
		if (/[+−\-^_=]\s*$/.test(prefix) || /(?:^|[^\p{L}])[A-Za-zα-ω]\s*$/u.test(prefix)) continue;
		candidates.push({ start: match.index!, end: match.index! + match[0].length, numbers: libraryCitationNumbers(match[0]) });
	}
	for (const match of text.matchAll(/\((\d{1,3}(?:\s*[-–—,，]\s*\d{1,3})*)\)/g)) {
		// Baseline (1) is ambiguous. Accept it only when the prose explicitly cites literature.
		// Publisher links with a reference destination are handled by PDF.js itself.
		const numbers = libraryCitationNumbers(match[1]);
		if (!numbers.includes(referenceNumber) && !/(?:\brefs?\.?|\breferences?|\bcitations?|文献|参考文献)\s*$/i.test(text.slice(0, match.index))) continue;
		candidates.push({ start: match.index!, end: match.index! + match[0].length, numbers });
	}
	candidates.push(...libraryAuthorYearCitations(text, references));
	for (const match of candidates) {
		if (!match.items?.length && !match.numbers.some(number => known.has(number))) continue;
		const rect = rectsFor(match).find(rect => nearPoint(rect, point));
		if (rect) return { numbers: match.numbers, rect, ...(match.items ? { items: match.items } : {}) };
	}
	for (const match of text.matchAll(/(?<!\d)(\d{1,3}(?:(?:\s*[-–—,，]\s*|[ \t]+)\d{1,3})*)(?!\d)/g)) {
		const numbers = libraryCitationNumbers(match[1]);
		if (!numbers.length || !numbers.every(number => known.has(number))) continue;
		const start = match.index!, end = start + match[0].length;
		if (isVariablePower(text.slice(0, start))) continue;
		// PDF.js inserts normal-baseline whitespace between split superscript spans.
		// Use only the marker's actual glyph runs when checking whether it is raised.
		const markerEntries = nodes.filter(entry => entry.start < end && entry.end > start && /[\d–—-]/.test(entry.node.data.slice(Math.max(0, start - entry.start), end - entry.start)));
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
	return null;
}
