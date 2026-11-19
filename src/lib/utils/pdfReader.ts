/** Shared PDF reading events; coordinates are relative to the displayed page. */
export interface PdfSelectionRect {
	page: number;
	x: number;
	y: number;
	width: number;
	height: number;
	/** Parser regions use the unrotated page; browser selections use displayed-page coordinates. */
	coordinateSpace?: 'pdf';
}

export interface PdfTextSelection {
	documentId: string;
	page: number;
	endPage: number;
	text: string;
	rects: PdfSelectionRect[];
}

export interface PdfHighlight {
	id: string;
	rects: PdfSelectionRect[];
	color?: 'yellow' | 'green' | 'blue' | 'pink' | 'purple';
	interactive?: boolean;
}

export interface PdfSourceRegion {
	id: string;
	page: number;
	text: string;
	rect: PdfSelectionRect;
}

/** Only source-confirmed materials enter this passive selection layer. */
export interface PdfMaterialRegion {
	id: string;
	page: number;
	label: string;
	rect: PdfSelectionRect;
	hitRect?: PdfSelectionRect;
}

export interface PdfSourceTextWord {
	text: string;
	/** Normalized, unrotated CropBox coordinates from PDF text or OCR. */
	bbox: [number, number, number, number];
}

export interface PdfSourceTextLine extends PdfSourceTextWord {
	page: number;
	words: PdfSourceTextWord[];
}

/** Read actual extraction geometry; missing word boxes never become invented text positions. */
export function pdfSourceTextLines(value: unknown, page: number): PdfSourceTextLine[] {
	const word = (value: unknown): PdfSourceTextWord | null => {
		if (!value || typeof value !== 'object') return null;
		const { text, bbox } = value as { text?: unknown; bbox?: unknown };
		if (typeof text !== 'string' || !text.trim() || !Array.isArray(bbox) || bbox.length !== 4
			|| bbox.some(number => typeof number !== 'number' || !Number.isFinite(number) || number < 0 || number > 1)
			|| bbox[2] <= bbox[0] || bbox[3] <= bbox[1]) return null;
		return { text, bbox: [bbox[0], bbox[1], bbox[2], bbox[3]] };
	};
	return Array.isArray(value) ? value.flatMap(value => {
		const line = word(value);
		if (!line) return [];
		const words = (value as { words?: unknown }).words;
		return [{ ...line, page, words: Array.isArray(words) ? words.map(word).filter((item): item is PdfSourceTextWord => item !== null) : [] }];
	}) : [];
}

/** Convert one real source line or word to the reader's stored PDF coordinates. */
export function pdfSourceTextRect(page: number, bbox: readonly number[]): PdfSelectionRect {
	const [left, top, right, bottom] = bbox;
	return { page, x: left, y: top, width: right - left, height: bottom - top, coordinateSpace: 'pdf' };
}

export interface PdfViewState {
	scale: number | 'page-width';
	left: number;
	top: number;
}

export interface PdfReadingProgress extends PdfViewState {
	documentId: string;
	page: number;
	pageCount: number;
	progress: number;
}

/** Position at the top of the reading viewport, in displayed page coordinates. */
export interface PdfReadingPosition {
	page: number;
	x: number;
	y: number;
}

export interface PdfTextFragment {
	x: number; y: number; width: number; height: number;
}

/** Infer the two measured body-column extents from text lines in one unrotated page. */
export function pdfTextColumns(lines: readonly PdfTextFragment[]) {
	const body = lines.filter(line => line.width >= .18 && line.width <= .52 && line.height > 0 && line.height < .05);
	let columns: { cut: number; left: { left: number; right: number }; right: { left: number; right: number } } | null = null;
	let best = 0;
	const bounds = (lines: PdfTextFragment[]) => ({
		left: Math.min(...lines.map(line => line.x)), right: Math.max(...lines.map(line => line.x + line.width))
	});
	for (let x = .32; x <= .68; x += .01) {
		const left = body.filter(line => line.x + line.width <= x - .008);
		const right = body.filter(line => line.x >= x + .008);
		if (left.length < 4 || right.length < 4) continue;
		const overlap = Math.min(Math.max(...left.map(line => line.y + line.height)), Math.max(...right.map(line => line.y + line.height)))
			- Math.max(Math.min(...left.map(line => line.y)), Math.min(...right.map(line => line.y)));
		if (overlap < .08) continue;
		const crossing = body.length - left.length - right.length;
		if (crossing > body.length * .15) continue;
		const score = Math.min(left.length, right.length) * 10 + left.length + right.length - crossing * 12 - Math.abs(.5 - x);
		if (score > best) { best = score; columns = { cut: x, left: bounds(left), right: bounds(right) }; }
	}
	return columns;
}

/**
 * PDF drawing order can alternate between columns. Identify a persistent gutter from
 * visual text lines, then read each column within bands separated by full-width lines.
 * Return original indexes so callers move the existing PDF.js spans and retain mappings.
 */
export function pdfTextReadingOrder(fragments: PdfTextFragment[]): number[] {
	const original = fragments.map((_, index) => index);
	type Line = PdfTextFragment & { indexes: number[] };
	const lines: Line[] = [];
	for (const index of [...original].sort((a, b) => fragments[a].y - fragments[b].y || fragments[a].x - fragments[b].x)) {
		const rect = fragments[index];
		if (rect.width <= 0 || rect.height <= 0) return original;
		const line = lines.find(line => {
			const overlap = Math.min(line.y + line.height, rect.y + rect.height) - Math.max(line.y, rect.y);
			const gap = Math.max(rect.x - line.x - line.width, line.x - rect.x - rect.width, 0);
			return overlap >= Math.min(line.height, rect.height) * .5 && gap <= Math.max(.012, Math.min(line.height, rect.height));
		});
		if (!line) { lines.push({ ...rect, indexes: [index] }); continue; }
		const right = Math.max(line.x + line.width, rect.x + rect.width);
		const bottom = Math.max(line.y + line.height, rect.y + rect.height);
		line.x = Math.min(line.x, rect.x); line.y = Math.min(line.y, rect.y);
		line.width = right - line.x; line.height = bottom - line.y; line.indexes.push(index);
	}
	const columns = pdfTextColumns(lines);
	if (!columns) return original;
	const { cut } = columns;
	const spanning = lines.filter(line => line.x < cut && line.x + line.width > cut);
	const band = (line: Line) => spanning.filter(separator => separator.y + separator.height / 2 < line.y + line.height / 2).length;
	const column = (line: Line) => line.x + line.width <= cut ? 0 : line.x >= cut ? 1 : 2;
	return [...lines].sort((a, b) => band(a) - band(b) || column(a) - column(b) || a.y - b.y || a.x - b.x)
		.flatMap(line => line.indexes.sort((a, b) => fragments[a].x - fragments[b].x));
}

/** Join text-layer fragments belonging to a visual line; keep column gutters intact. */
export function pdfHighlightLines(rects: PdfSelectionRect[]): PdfSelectionRect[] {
	const lines: PdfSelectionRect[] = [];
	for (const rect of [...rects].filter(rect => rect.width > 0 && rect.height > 0)
		.sort((a, b) => a.page - b.page || a.y - b.y || a.x - b.x)) {
		const line = lines.find(line => {
			if (line.page !== rect.page || line.coordinateSpace !== rect.coordinateSpace) return false;
			const height = Math.min(line.height, rect.height);
			const overlap = Math.min(line.y + line.height, rect.y + rect.height) - Math.max(line.y, rect.y);
			const gap = Math.max(rect.x - line.x - line.width, line.x - rect.x - rect.width, 0);
			return overlap >= height * 0.65 && Math.abs(line.y - rect.y) <= height * 0.35 &&
				gap <= Math.min(0.012, height * 0.65);
		});
		if (!line) { lines.push({ ...rect }); continue; }
		const right = Math.max(line.x + line.width, rect.x + rect.width);
		const bottom = Math.max(line.y + line.height, rect.y + rect.height);
		line.x = Math.min(line.x, rect.x); line.y = Math.min(line.y, rect.y);
		line.width = right - line.x; line.height = bottom - line.y;
	}
	return lines;
}

/** Pick the source block nearest a reading position, retaining column information. */
export function pdfReadingBlock<T extends { id: string; bbox?: readonly number[] | null }>(
	blocks: T[], position: Pick<PdfReadingPosition, 'x' | 'y'>
): { block: T; fraction: number } | null {
	let nearest: T | null = null;
	let distance = Infinity;
	for (const block of blocks) {
		if (!block.bbox) continue;
		const [left, top, right, bottom] = block.bbox;
		const dy = Math.max(top - position.y, 0, position.y - bottom);
		const dx = Math.max(left - position.x, 0, position.x - right);
		const candidate = dy * 4 + dx;
		if (candidate < distance) { distance = candidate; nearest = block; }
	}
	if (!nearest?.bbox) return null;
	const [, top, , bottom] = nearest.bbox;
	return { block: nearest, fraction: Math.max(0, Math.min(1, (position.y - top) / Math.max(0.0001, bottom - top))) };
}

type ClientRectBounds = Pick<DOMRect, 'left' | 'top' | 'right' | 'bottom'>;

/** Keep the toolbar above or below the whole visible selection when there is room. */
export function textSelectionToolbarPosition(
	rects: readonly ClientRectBounds[],
	viewport: ClientRectBounds,
	size: { width: number; height: number },
	gap = 8
): { left: number; top: number } | null {
	const visible = rects.filter(rect => rect.right > rect.left && rect.bottom > rect.top
		&& rect.right > viewport.left && rect.left < viewport.right
		&& rect.bottom > viewport.top && rect.top < viewport.bottom);
	if (!visible.length || viewport.bottom - viewport.top < size.height + gap * 2
		|| viewport.right - viewport.left < size.width + gap * 2) return null;
	const bounds = visible.reduce((bounds, rect) => ({
		left: Math.min(bounds.left, rect.left), top: Math.min(bounds.top, rect.top),
		right: Math.max(bounds.right, rect.right), bottom: Math.max(bounds.bottom, rect.bottom)
	}));
	const left = Math.max(viewport.left + gap, Math.min(viewport.right - gap - size.width,
		(Math.max(viewport.left, bounds.left) + Math.min(viewport.right, bounds.right) - size.width) / 2));
	const minTop = viewport.top + gap;
	const maxTop = viewport.bottom - gap - size.height;
	const above = bounds.top - size.height - gap;
	const below = bounds.bottom + gap;
	const top = above >= minTop ? above : below <= maxTop ? below
		: bounds.top - viewport.top > viewport.bottom - bounds.bottom ? minTop : maxTop;
	return { left, top };
}

/** Anchor actions to a visible line, even when a selection spans several pages. */
export function pdfSelectionAnchor(
	rects: ClientRectBounds[],
	viewport: ClientRectBounds,
	point?: { x: number; y: number }
): ClientRectBounds | null {
	const visible = rects.map(rect => ({
		left: Math.max(rect.left, viewport.left), top: Math.max(rect.top, viewport.top),
		right: Math.min(rect.right, viewport.right), bottom: Math.min(rect.bottom, viewport.bottom)
	})).filter(rect => rect.right > rect.left && rect.bottom > rect.top);
	if (!point) return visible.at(-1) ?? null;
	const distance = (rect: ClientRectBounds) => Math.hypot(
		Math.max(rect.left - point.x, 0, point.x - rect.right),
		Math.max(rect.top - point.y, 0, point.y - rect.bottom)
	);
	return visible.reduce<ClientRectBounds | null>((nearest, rect) =>
		!nearest || distance(rect) < distance(nearest) ? rect : nearest, null);
}

/** Convert parser regions to the rotated viewport while preserving stored browser selections. */
export function pdfDisplayRect(rect: PdfSelectionRect, rotation: number): PdfSelectionRect {
	if (rect.coordinateSpace !== 'pdf') return rect;
	const { coordinateSpace: _space, ...display } = rect;
	switch (((rotation % 360) + 360) % 360) {
		case 90: return { ...display, x: 1 - rect.y - rect.height, y: rect.x, width: rect.height, height: rect.width };
		case 180: return { ...display, x: 1 - rect.x - rect.width, y: 1 - rect.y - rect.height };
		case 270: return { ...display, x: rect.y, y: 1 - rect.x - rect.width, width: rect.height, height: rect.width };
		default: return display;
	}
}

/** Prefer the smallest containing material when source regions overlap. */
export function pdfMaterialAtPoint(regions: PdfMaterialRegion[], page: number, x: number, y: number, rotation = 0): PdfMaterialRegion | null {
	const contains = (source: PdfSelectionRect) => {
		const rect = pdfDisplayRect(source, rotation);
		return x >= rect.x && x <= rect.x + rect.width && y >= rect.y && y <= rect.y + rect.height;
	};
	const candidates = regions.filter(region => region.page === page).sort((a, b) => a.rect.width * a.rect.height - b.rect.width * b.rect.height);
	return candidates.find(region => contains(region.rect))
		?? candidates.find(region => region.hitRect && contains(region.hitRect)) ?? null;
}

/** Hit-test passive marks without placing a pointer-catching layer over native PDF text. */
export function pdfHighlightAtPoint(highlights: PdfHighlight[], page: number, x: number, y: number, rotation = 0): PdfHighlight | null {
	return [...highlights].reverse().find(highlight => highlight.interactive !== false && pdfHighlightLines(highlight.rects.map(source => pdfDisplayRect(source, rotation))).some(rect => {
		return rect.page === page && x >= rect.x && x <= rect.x + rect.width && y >= rect.y && y <= rect.y + rect.height;
	})) ?? null;
}

/** Keep external page requests within the loaded document. */
export function pdfPageNumber(page: number, pageCount: number): number {
	return Math.min(Math.max(1, pageCount), Math.max(1, Math.round(Number.isFinite(page) ? page : 1)));
}

/** Clip browser selection rectangles to one page and normalize across zoom levels. */
export function pdfSelectionRect(
	page: number,
	rect: Pick<DOMRect, 'left' | 'top' | 'right' | 'bottom'>,
	bounds: Pick<DOMRect, 'left' | 'top' | 'width' | 'height'>
): PdfSelectionRect | null {
	if (bounds.width <= 0 || bounds.height <= 0) return null;
	const left = Math.max(bounds.left, rect.left);
	const top = Math.max(bounds.top, rect.top);
	const right = Math.min(bounds.left + bounds.width, rect.right);
	const bottom = Math.min(bounds.top + bounds.height, rect.bottom);
	if (right <= left || bottom <= top) return null;
	return { page, x: (left - bounds.left) / bounds.width, y: (top - bounds.top) / bounds.height,
		width: (right - left) / bounds.width, height: (bottom - top) / bounds.height };
}

/** Only the expected embedding frame can supply a document to the shared reader. */
export function pdfReaderMessage(
	event: Pick<MessageEvent, 'origin' | 'source' | 'data'>,
	parent: MessageEventSource,
	origin: string,
	channel: string
): { documentId: string; data: Uint8Array; page: number } | null {
	if (!channel || event.origin !== origin || event.source !== parent) return null;
	const message = event.data;
	if (message?.type !== 'wangh:pdf:open' || message.channel !== channel ||
		typeof message.documentId !== 'string' || !message.documentId ||
		!(message.data instanceof Uint8Array) || !message.data.byteLength) return null;
	return { documentId: message.documentId, data: message.data,
		page: Number.isInteger(message.page) && message.page > 0 ? message.page : 1 };
}
