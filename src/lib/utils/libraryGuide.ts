type GuideTextPart = { text: string; pages?: number[] };

const numberedList = /(^|\s)([①-⑳❶-❿⓵-⓾])\s*/gu;
const circledNumbers = '①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳';
const filledNumbers = '❶❷❸❹❺❻❼❽❾❿';
const doubleNumbers = '⓵⓶⓷⓸⓹⓺⓻⓼⓽⓾';
const pageCitation = /[(（](?:(?:第\s*(\d+)(?:\s*[-–—至]\s*(\d+))?\s*页)|(?:pp?\.\s*(\d+)(?:\s*[-–—]\s*(\d+))?))[)）]/giu;

/** Format stored guide text and link explicit one-based PDF page citations. */
export function libraryGuideText(text: string, pageCount?: number | null): GuideTextPart[] {
	const formatted = text.replace(numberedList, (_, space: string, digit: string) =>
		`${space}(${Math.max(circledNumbers.indexOf(digit), filledNumbers.indexOf(digit), doubleNumbers.indexOf(digit)) + 1}) `);
	const parts: GuideTextPart[] = [];
	let cursor = 0;
	for (const match of formatted.matchAll(pageCitation)) {
		const start = Number(match[1] ?? match[3]);
		const end = Number(match[2] ?? match[4] ?? start);
		if (!Number.isSafeInteger(start) || !Number.isSafeInteger(end) || start < 1 || end < start || (pageCount && end > pageCount)) continue;
		if (match.index > cursor) parts.push({ text: formatted.slice(cursor, match.index) });
		parts.push({ text: match[0], pages: start === end ? [start] : [start, end] });
		cursor = match.index + match[0].length;
	}
	if (cursor < formatted.length) parts.push({ text: formatted.slice(cursor) });
	return parts;
}
