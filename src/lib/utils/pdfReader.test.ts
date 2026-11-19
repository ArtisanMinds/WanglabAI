import { describe, expect, it } from 'vitest';
import { pdfPageNumber, pdfSelectionRect, pdfReaderMessage, pdfSelectionAnchor, pdfHighlightAtPoint, pdfMaterialAtPoint, pdfDisplayRect, pdfHighlightLines, pdfReadingBlock, pdfTextReadingOrder, pdfSourceTextLines, pdfSourceTextRect, textSelectionToolbarPosition, type PdfSelectionRect } from './pdfReader';

describe('PDF and OCR source geometry', () => {
	it('keeps measured word boxes independent of the AI paragraph bounds', () => {
		const lines = pdfSourceTextLines([{ text: 'A measured line', bbox: [.1, .2, .4, .22], words: [
			{ text: 'A', bbox: [.1, .2, .11, .22] },
			{ text: 'measured', bbox: [.12, .2, .28, .22] },
			{ text: 'line', bbox: [.3, .2, .4, .22] }
		] }], 5);
		expect(lines[0].words).toHaveLength(3);
		expect(pdfSourceTextRect(lines[0].page, lines[0].words[1].bbox)).toEqual({
			page: 5, x: .12, y: .2, width: .28 - .12, height: .22 - .2, coordinateSpace: 'pdf'
		});
	});
	it('never synthesizes selectable words for prose without OCR positions', () => {
		expect(pdfSourceTextLines([{ text: 'AI prose', bbox: [.1, .2, .9, .8] }], 1)[0].words).toEqual([]);
		expect(pdfSourceTextLines([{ text: 'invalid geometry', bbox: [0, 0, 100, 200] }], 1)).toEqual([]);
		expect(pdfSourceTextLines([{ text: 'reversed', bbox: [.4, .2, .1, .3] }], 1)).toEqual([]);
		expect(pdfSourceTextLines(null, 1)).toEqual([]);
	});
});

describe('PDF native text reading order', () => {
	const column = (x: number, y = .2) => Array.from({ length: 6 }, (_, row) => ({ x, y: y + row * .04, width: .36, height: .018 }));
	it('reads interleaved PDF drawing commands down the left column before the right', () => {
		const left = column(.08); const right = column(.56);
		const interleaved = left.flatMap((line, index) => [line, right[index]]);
		expect(pdfTextReadingOrder(interleaved)).toEqual([0, 2, 4, 6, 8, 10, 1, 3, 5, 7, 9, 11]);
	});
	it('retains full-width headings and resumes columns below full-width material', () => {
		const top = column(.08).flatMap((line, index) => [line, column(.56)[index]]);
		const bottom = column(.08, .65).flatMap((line, index) => [line, column(.56, .65)[index]]);
		const fragments = [{ x: .1, y: .05, width: .8, height: .03 }, ...top, { x: .1, y: .5, width: .8, height: .08 }, ...bottom];
		expect(pdfTextReadingOrder(fragments)).toEqual([0, 1, 3, 5, 7, 9, 11, 2, 4, 6, 8, 10, 12, 13, 14, 16, 18, 20, 22, 24, 15, 17, 19, 21, 23, 25]);
	});
	it('keeps ordinary paragraphs and sparse table cells in their existing order', () => {
		const fullWidth = column(.08).map(line => ({ ...line, width: .84 }));
		expect(pdfTextReadingOrder(fullWidth)).toEqual([0, 1, 2, 3, 4, 5]);
		const cells = column(.08).flatMap((line, index) => [line, column(.56)[index]]).map(line => ({ ...line, width: .08 }));
		expect(pdfTextReadingOrder(cells)).toEqual(cells.map((_, index) => index));
	});
});

describe('shared PDF reading coordinates', () => {
	it('keeps citation navigation within the loaded document', () => {
		expect(pdfPageNumber(100, 12)).toBe(12);
		expect(pdfPageNumber(-4, 12)).toBe(1);
		expect(pdfPageNumber(Number.NaN, 12)).toBe(1);
	});
	it('clips a selection at the page boundary and records zoom-independent coordinates', () => {
		expect(pdfSelectionRect(2, { left: 90, top: 120, right: 300, bottom: 140 },
			{ left: 100, top: 100, width: 400, height: 600 })).toEqual({
			page: 2, x: 0, y: 20 / 600, width: 0.5, height: 20 / 600
		});
		expect(pdfSelectionRect(2, { left: 0, top: 0, right: 10, bottom: 10 },
			{ left: 100, top: 100, width: 400, height: 600 })).toBeNull();
	});
});

describe('PDF contextual actions', () => {
	it('merges adjacent spans and duplicates on a line without crossing columns, lines, or pages', () => {
		const rect = { page: 1, x: .1, y: .2, width: .12, height: .02 };
		const lines = pdfHighlightLines([rect, { ...rect },
			{ ...rect, x: .225, width: .1 },
			{ ...rect, x: .6 }, { ...rect, y: .23 }, { ...rect, page: 2 }]);
		expect(lines).toHaveLength(4);
		expect(lines[0].x).toBe(.1);
		expect(lines[0].width).toBeCloseTo(.225);
		expect(lines[1].x).toBe(.6);
		expect(lines[2].y).toBe(.23);
		expect(lines[3].page).toBe(2);
	});
	it('maps a reading position to the correct source column and fraction within its block', () => {
		const blocks = [{ id: 'left', bbox: [.1, .2, .4, .6] }, { id: 'right', bbox: [.6, .2, .9, .6] }];
		expect(pdfReadingBlock(blocks, { x: .65, y: .4 })?.block).toBe(blocks[1]);
		expect(pdfReadingBlock(blocks, { x: .65, y: .4 })?.fraction).toBeCloseTo(.5);
		expect(pdfReadingBlock(blocks, { x: .1, y: 0 })?.fraction).toBe(0);
		expect(pdfReadingBlock(blocks, { x: .1, y: 1 })?.fraction).toBe(1);
		expect(pdfReadingBlock([{ id: 'unpositioned' }], { x: .1, y: .1 })).toBeNull();
	});
	const viewport = { left: 20, top: 40, right: 520, bottom: 440 };
	const lines = [
		{ left: 40, top: -20, right: 300, bottom: 0 },
		{ left: 0, top: 60, right: 320, bottom: 80 },
		{ left: 40, top: 420, right: 300, bottom: 460 }
	];
	it('places the text selection toolbar outside the entire selection, regardless of rectangle order', () => {
		const size = { width: 160, height: 34 };
		const selected = [{ left: 36, right: 310, top: 180, bottom: 200 }, { left: 80, right: 380, top: 120, bottom: 140 }];
		expect(textSelectionToolbarPosition(selected, viewport, size)).toEqual({ left: 128, top: 78 });
		expect(textSelectionToolbarPosition([...selected, { left: 0, right: 310, top: 35, bottom: 55 }], viewport, size))
			.toEqual({ left: 120, top: 208 });
	});
	it('keeps long selections at the viewport edge and hides entirely offscreen selections', () => {
		const size = { width: 160, height: 34 };
		expect(textSelectionToolbarPosition(lines, viewport, size)?.top).toBe(48);
		expect(textSelectionToolbarPosition([lines[0]], viewport, size)).toBeNull();
	});
	it('anchors beside the pointer-selected visible line instead of the full multi-page range', () => {
		expect(pdfSelectionAnchor(lines, viewport, { x: 250, y: 65 })).toEqual({ left: 20, top: 60, right: 320, bottom: 80 });
		expect(pdfSelectionAnchor(lines, viewport, { x: 250, y: 450 })).toEqual({ left: 40, top: 420, right: 300, bottom: 440 });
	});
	it('anchors keyboard selections at a visible end and hides actions when scrolled away', () => {
		expect(pdfSelectionAnchor(lines, viewport)).toEqual({ left: 40, top: 420, right: 300, bottom: 440 });
		expect(pdfSelectionAnchor([lines[0]], viewport)).toBeNull();
		expect(pdfSelectionAnchor([{ left: 25, top: 50, right: 25, bottom: 70 }], viewport)).toBeNull();
	});
	it('finds a highlight using page-relative coordinates without blocking text selection', () => {
		const first = { id: 'first', rects: [{ page: 2, x: 0.1, y: 0.2, width: 0.5, height: 0.04 }] };
		const overlap = { id: 'latest', rects: [{ page: 2, x: 0.2, y: 0.2, width: 0.2, height: 0.04 }] };
		expect(pdfHighlightAtPoint([first, overlap], 2, 0.3, 0.22)).toBe(overlap);
		expect(pdfHighlightAtPoint([first, overlap], 2, 0.5, 0.22)).toBe(first);
		expect(pdfHighlightAtPoint([first, overlap], 1, 0.3, 0.22)).toBeNull();
		expect(pdfHighlightAtPoint([first, overlap], 2, 0.3, 0.5)).toBeNull();
	});
	it('places unrotated parser passages on each PDF page rotation without rotating saved selections twice', () => {
		const source: PdfSelectionRect = { page: 3, x: 0.125, y: 0.25, width: 0.25, height: 0.125, coordinateSpace: 'pdf' };
		expect(pdfDisplayRect(source, 0)).toEqual({ page: 3, x: 0.125, y: 0.25, width: 0.25, height: 0.125 });
		expect(pdfDisplayRect(source, 90)).toEqual({ page: 3, x: 0.625, y: 0.125, width: 0.125, height: 0.25 });
		expect(pdfDisplayRect(source, 180)).toEqual({ page: 3, x: 0.625, y: 0.625, width: 0.25, height: 0.125 });
		expect(pdfDisplayRect(source, -90)).toEqual({ page: 3, x: 0.25, y: 0.625, width: 0.125, height: 0.25 });
		const savedSelection = { page: 3, x: 0.3, y: 0.4, width: 0.2, height: 0.05 };
		expect(pdfDisplayRect(savedSelection, 90)).toBe(savedSelection);
	});
	it('hit-tests rotated source regions and excludes temporary passage indicators from editing', () => {
		const source = { id: 'source', rects: [{ page: 3, x: 0.125, y: 0.25, width: 0.25, height: 0.125, coordinateSpace: 'pdf' as const }] };
		expect(pdfHighlightAtPoint([source], 3, 0.7, 0.2, 90)).toBe(source);
		expect(pdfHighlightAtPoint([source], 3, 0.2, 0.3, 90)).toBeNull();
		expect(pdfHighlightAtPoint([{ ...source, interactive: false }], 3, 0.7, 0.2, 90)).toBeNull();
	});
	it('selects the smallest material at the pointer using the current PDF rotation', () => {
		const figure = { id: 'figure', page: 3, label: 'Figure 1', rect: { page: 3, x: .125, y: .25, width: .5, height: .25, coordinateSpace: 'pdf' as const } };
		const equation = { id: 'equation', page: 3, label: 'Equation 1', rect: { ...figure.rect, width: .25, height: .125 } };
		expect(pdfMaterialAtPoint([figure, equation], 3, .7, .2, 90)).toBe(equation);
		expect(pdfMaterialAtPoint([figure, equation], 3, .55, .5, 90)).toBe(figure);
		expect(pdfMaterialAtPoint([figure, equation], 2, .7, .2, 90)).toBeNull();
		expect(pdfMaterialAtPoint([figure, equation], 3, .2, .3, 90)).toBeNull();
	});
});

describe('embedded PDF document delivery', () => {
	const parent = {} as Window;
	const data = new Uint8Array([37, 80, 68, 70]);
	const event = { origin: 'https://reader.example', source: parent,
		data: { type: 'wangh:pdf:open', channel: 'reader-a', documentId: 'paper-a', data, page: 3 } };
	it('accepts the parent-owned document without transferring or detaching its buffer', () => {
		expect(pdfReaderMessage(event, parent, event.origin, 'reader-a')).toEqual({ documentId: 'paper-a', data, page: 3 });
		expect(data.byteLength).toBe(4);
	});
	it('does not accept another frame, origin, or reader channel', () => {
		expect(pdfReaderMessage({ ...event, source: {} as Window }, parent, event.origin, 'reader-a')).toBeNull();
		expect(pdfReaderMessage({ ...event, origin: 'https://other.example' }, parent, event.origin, 'reader-a')).toBeNull();
		expect(pdfReaderMessage(event, parent, event.origin, 'reader-b')).toBeNull();
	});
	it('rejects missing documents and normalizes the initial page', () => {
		expect(pdfReaderMessage({ ...event, data: { ...event.data, data: new Uint8Array() } }, parent, event.origin, 'reader-a')).toBeNull();
		expect(pdfReaderMessage({ ...event, data: { ...event.data, page: -2 } }, parent, event.origin, 'reader-a')?.page).toBe(1);
	});
});
