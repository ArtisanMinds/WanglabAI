import type { LibraryBlock, LibraryPageNote } from '$lib/apis/library';

export type TranslationFragment = { block: LibraryBlock; page: number; runIn?: boolean };

export function bibliographyText(block: LibraryBlock): string {
	const label = block.meta?.label?.trim();
	const text = block.text.trim();
	if (!label || text.startsWith(label + ' ')) return text;
	const number = label.match(/^\[?(\d+)\]?[.)]?$/)?.[1];
	const printed = text.match(/^\s*(?:\[(\d+)\]|(\d+)[.)])\s*/);
	return number && number === (printed?.[1] ?? printed?.[2]) ? text : `${label} ${text}`;
}

export function pageNoteText(block: LibraryBlock): string {
	const marker = block.meta?.label?.trim();
	const text = block.text.trim();
	return !marker || text.startsWith(marker) ? text : `${marker} ${text}`;
}

/** Keep a printed footnote number readable while Markdown loads and after rendering. */
export function translatedNoteText(text: string, label?: string): string {
	if (!text.trim()) return '';
	const tex = /^\s*(?:\$\s*)?(?:\{\})?\^(?:\{(\d{1,3})\}|(\d{1,3})(?!\d))\s*\$?\s*/.exec(text);
	const digits = tex?.[1] ?? tex?.[2] ?? label?.trim();
	if (!digits || !/^\d{1,3}$/.test(digits)) return text;
	const marker = Array.from(digits, digit => '⁰¹²³⁴⁵⁶⁷⁸⁹'[Number(digit)]).join('');
	if (!tex && (text.startsWith(marker) || text.startsWith(digits + ' '))) return text;
	return marker + ' ' + (tex ? text.slice(tex[0].length) : text);
}

const authorMetadata = new Set(['authors', 'affiliations', 'correspondence', 'contribution', 'funding']);

function noteKind(block: LibraryBlock): 'footnote' | 'metadata' | 'hidden' | undefined {
	const type = block.meta?.metadata_type;
	if (['header', 'footer'].includes(block.kind ?? '')) return 'hidden';
	if (block.kind === 'metadata' || block.meta?.role === 'metadata' || typeof type === 'string') {
		return typeof type === 'string' && authorMetadata.has(type) ? 'metadata' : 'hidden';
	}
	if (block.kind === 'footnote') return 'footnote';
}

export function pageTranslationContent(page: number, blocks: LibraryBlock[], notes: LibraryPageNote[] = []) {
	const onPage = notes.filter(note => note.page_index === page - 1);
	const byId = new Map(blocks.map(block => [block.id, block]));
	const noteBlocks = new Map<string, LibraryBlock>();
	for (const note of onPage) {
		const source = byId.get(note.id);
		noteBlocks.set(note.id, {
			id: note.id, source_id: source?.source_id ?? note.id, paper_id: source?.paper_id ?? '',
			page, page_index: note.page_index, kind: note.kind, text: note.text,
			bbox: note.bbox ?? source?.bbox,
			meta: { ...source?.meta, language: note.language ?? source?.meta?.language, label: note.marker ?? source?.meta?.label, metadata_type: note.metadata_type }
		});
	}
	for (const block of blocks) {
		if (noteKind(block) && !noteBlocks.has(block.id)) noteBlocks.set(block.id, block);
	}
	const pageNotes = [...noteBlocks.values()];
	return {
		body: blocks.filter(block => !noteBlocks.has(block.id)),
		footnotes: pageNotes.filter(block => noteKind(block) === 'footnote'),
		metadata: pageNotes.filter(block => noteKind(block) === 'metadata')
	};
}

export function translationUsesSource(region: { language?: string } | undefined, targetLanguage: string, sourceLanguage = '',
	saved?: { source?: string; translation?: string }): boolean {
	if (!region?.language && saved?.translation?.trim() && saved.translation.trim() !== saved.source?.trim()) return false;
	const source = (region?.language || sourceLanguage).toLowerCase().split('-')[0];
	return Boolean(source && source === targetLanguage.toLowerCase().split('-')[0]);
}

export function translationParagraph(block: LibraryBlock) {
	return ['', 'text', 'paragraph', 'body'].includes(block.kind ?? '') && !noteKind(block);
}

const validBox = (block: LibraryBlock) => block.bbox?.length === 4 && block.bbox[2] - block.bbox[0] < .9;
const prose = (text: string) => text.replace(/\$\^?\{?[\d,–—-]+\}?\$|\^\{[\d,–—-]+\}|\[[\d,–— -]+\]|[⁰¹²³⁴⁵⁶⁷⁸⁹]+(?:[–—,，][⁰¹²³⁴⁵⁶⁷⁸⁹]+)*/g, '').trim();
const unfinished = (text: string) => !/[.!?。！？]["'”’）)\]]*$/.test(prose(text));
const continuation = (text: string) => /^[a-zα-ω]/u.test(prose(text));
const carriedExpression = (text: string) => /^(?:\$(?!\$)[^$\n]+\$\s*[,;]|\((?:figs?\.|figures?)\s+[^()]+\)\s*[.,;])/iu.test(prose(text));
const list = (text: string) => /^\s*(?:[-*•]|\d+[.)]|[a-z][.)])\s+/m.test(text);
const bridge = (block: LibraryBlock) => Boolean(noteKind(block)) || block.kind === 'caption' || block.kind === 'figure';

function continuesParagraph(previous: LibraryBlock, next: LibraryBlock, acrossPage = false) {
	if (!translationParagraph(previous) || !translationParagraph(next) || list(next.text) || (!acrossPage && list(previous.text))) return false;
	const startsParagraph = next.meta?.paragraph_start;
	if (typeof startsParagraph === 'boolean') return !startsParagraph;
	return unfinished(previous.text) && (continuation(next.text) || (acrossPage && carriedExpression(next.text)));
}

/** Rejoin source fragments for reading without rewriting cached translations or evidence IDs. */
export function libraryTranslationFlow(pages: Record<number, { blocks: LibraryBlock[] }>) {
	const groups = new Map<string, TranslationFragment[]>(), hidden = new Set<string>();
	const owner = new Map<string, string>();
	const append = (first: TranslationFragment, next: TranslationFragment) => {
		const key = owner.get(first.block.id) ?? first.block.id;
		groups.set(key, [...(groups.get(key) ?? [first]), next]);
		owner.set(next.block.id, key); hidden.add(next.block.id);
	};
	const orderedPages = Object.keys(pages).map(Number).sort((a, b) => a - b);
	for (const page of orderedPages) {
		const blocks = pages[page].blocks;
		for (const heading of blocks.filter(block => block.kind === 'heading' && validBox(block) && block.text.length < 220)) {
			const a = heading.bbox!;
			const next = blocks.find(block => translationParagraph(block) && validBox(block) && block.id !== heading.id && Math.abs(block.bbox![0] - a[0]) < .025
				&& Math.abs(block.bbox![1] - a[1]) < Math.min(.008, (a[3] - a[1]) * .65)
				&& block.bbox![2] > a[2] && block.bbox![3] >= a[3]);
			if (!next) continue;
			if (prose(next.text).startsWith(prose(heading.text))) hidden.add(heading.id);
			else append({ block: heading, page, runIn: true }, { block: next, page });
		}
		// Captions and figures can sit between the two physical ends of one body paragraph.
		const text = blocks.filter(block => !bridge(block));
		for (let index = 1; index < text.length; index++) {
			const previous = text[index - 1], next = text[index];
			if (hidden.has(next.id) || !continuesParagraph(previous, next)) continue;
			if (next.meta?.paragraph_start === false) {
				append({ block: previous, page }, { block: next, page });
				continue;
			}
			if (!validBox(previous) || !validBox(next)) continue;
			const a = previous.bbox!, b = next.bbox!;
			const columnBreak = a[0] < .45 && b[0] > .45 && a[2] <= b[0] + .025 && b[1] <= a[1] + .008;
			const sameColumn = Math.abs(a[0] - b[0]) < .025 && b[1] >= a[3] - .003 && b[1] - a[3] < .026;
			if (columnBreak || sameColumn) append({ block: previous, page }, { block: next, page });
		}
		const nextPage = pages[page + 1];
		if (!nextPage) continue;
		const previous = [...blocks].reverse().find(block => !bridge(block));
		const next = nextPage.blocks.find(block => !bridge(block));
		if (previous && next && !hidden.has(next.id) && continuesParagraph(previous, next, true)
			&& (next.meta?.paragraph_start === false || (validBox(previous) && validBox(next) && previous.bbox![3] > .8))) {
			append({ block: previous, page }, { block: next, page: page + 1 });
		}
	}
	return { groups, hidden };
}

/** Render a cross-page continuation on its own page so page sync and source actions remain stable. */
export function pageTranslationFlow(pages: Record<number, { blocks: LibraryBlock[] }>) {
	const flow = libraryTranslationFlow(pages), groups = new Map<string, TranslationFragment[]>(), hidden = new Set(flow.hidden);
	const continued = new Set(Object.values(pages).flatMap(({ blocks }) => blocks
		.filter(block => translationParagraph(block) && block.meta?.paragraph_start === false).map(block => block.id)));
	for (const fragments of flow.groups.values()) {
		let segment: TranslationFragment[] = [];
		for (const fragment of fragments) {
			if (segment.length && segment[0].page !== fragment.page) {
				groups.set(segment[0].block.id, segment); segment = [];
				continued.add(fragment.block.id);
			}
			if (!segment.length) hidden.delete(fragment.block.id);
			segment.push(fragment);
		}
		if (segment.length) groups.set(segment[0].block.id, segment);
	}
	return { groups, hidden, continued };
}

export function translationFragmentText(text: string, runIn = false, paragraph = false): string {
	if (paragraph && !/^\s*(?:[-*•]|\d+[.)])\s+/m.test(text)) {
		text = text.split(/(\$\$[\s\S]*?\$\$|\$[^$\n]*\$|```[\s\S]*?```)/).map((part, index) => index % 2 ? part : part.replace(/\s*\n+\s*/g, ' ').replace(/([\u3400-\u9fff]) +(?=[\u3400-\u9fff])/g, '$1')).join('');
	}
	return runIn ? `**${text.trim().replace(/^#{1,6}\s+/, '').replace(/^\*\*|\*\*$/g, '')}**` : text;
}
