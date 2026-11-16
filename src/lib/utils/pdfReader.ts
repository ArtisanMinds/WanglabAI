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
	text: string;
	rects: PdfSelectionRect[];
}

export interface PdfHighlight {
	id: string;
	rects: PdfSelectionRect[];
	color?: 'yellow' | 'green' | 'blue' | 'pink' | 'purple';
	interactive?: boolean;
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

type ClientRectBounds = Pick<DOMRect, 'left' | 'top' | 'right' | 'bottom'>;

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

/** Hit-test passive marks without placing a pointer-catching layer over native PDF text. */
export function pdfHighlightAtPoint(highlights: PdfHighlight[], page: number, x: number, y: number, rotation = 0): PdfHighlight | null {
	return [...highlights].reverse().find(highlight => highlight.interactive !== false && highlight.rects.some(source => {
		const rect = pdfDisplayRect(source, rotation);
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
