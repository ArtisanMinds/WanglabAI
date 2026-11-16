import { describe, expect, it } from 'vitest';
import { pdfPageNumber, pdfSelectionRect, pdfReaderMessage, pdfSelectionAnchor, pdfHighlightAtPoint, pdfDisplayRect, type PdfSelectionRect } from './pdfReader';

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
	const viewport = { left: 20, top: 40, right: 520, bottom: 440 };
	const lines = [
		{ left: 40, top: -20, right: 300, bottom: 0 },
		{ left: 0, top: 60, right: 320, bottom: 80 },
		{ left: 40, top: 420, right: 300, bottom: 460 }
	];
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
