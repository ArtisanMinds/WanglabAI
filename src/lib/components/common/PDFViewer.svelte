<script lang="ts">
	import { getContext, onMount, onDestroy } from 'svelte';
	import { autoUpdate, computePosition, flip, offset, shift } from '@floating-ui/dom';
	import type { i18n as I18n } from 'i18next';
	import type { Writable } from 'svelte/store';
	import type { PDFDocumentLoadingTask, PDFDocumentProxy } from 'pdfjs-dist';
	import { positionTextSelectionToolbar } from '$lib/utils/textSelectionToolbar';
	import type { PDFViewer as PdfViewer, EventBus, PDFLinkService } from 'pdfjs-dist/web/pdf_viewer.mjs';
	import pdfWorkerUrl from 'pdfjs-dist/build/pdf.worker.mjs?url';
	import 'pdfjs-dist/web/pdf_viewer.css';
	import { PdfCMapReader, PdfFontReader, PdfWasmReader } from '$lib/utils/pdfReader/assets';
	import { TextRange } from '$lib/utils/pdfReader/hypothesis/text-range';
	import { pdfHighlightLines, pdfPageNumber, pdfSelectionRect, pdfSelectionAnchor, pdfHighlightAtPoint, pdfMaterialAtPoint, pdfDisplayRect, pdfTextReadingOrder, type PdfSelectionRect, type PdfTextSelection, type PdfReadingProgress, type PdfViewState, type PdfHighlight, type PdfReadingPosition, type PdfSourceRegion, type PdfSourceTextLine, type PdfMaterialRegion } from '$lib/utils/pdfReader';
	import { pdfCitationAtPoint, pdfCitationLinkDestination, pdfCitationTextLayer, pdfNearbyCitationLinks, pdfStructuralLink } from '$lib/utils/libraryReferences';
	import type { LibraryCitationStyle, LibraryReference } from '$lib/apis/library';
	import Spinner from './Spinner.svelte';
	import Tooltip from './Tooltip.svelte';
	import ChevronLeft from '$lib/components/icons/ChevronLeft.svelte';
	import ChevronRight from '$lib/components/icons/ChevronRight.svelte';
	import Minus from '$lib/components/icons/Minus.svelte';
	import Plus from '$lib/components/icons/Plus.svelte';
	import ListBullet from '$lib/components/icons/ListBullet.svelte';
	import Search from '$lib/components/icons/Search.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';

	export let url: string | null = null;
	export let data: ArrayBuffer | Uint8Array | null = null;
	export let documentId = '';
	export let className = 'w-full h-[70vh]';
	export let initialPage = 1;
	export let initialView: Partial<PdfViewState> | null = null;
	export let preserveViewOnReload = false;
	export let highlights: PdfHighlight[] = [];
	export let sourceRegions: PdfSourceRegion[] = [];
	export let sourceTextLines: PdfSourceTextLine[] = [];
	export let materialRegions: PdfMaterialRegion[] = [];
	export let onMaterialSelect: ((region: PdfMaterialRegion | null, dismissed?: boolean) => void) | undefined = undefined;
	export let page: number | undefined = undefined;
	export let onPageChange: ((progress: PdfReadingProgress) => void) | undefined = undefined;
	export let onTextSelection: ((selection: PdfTextSelection) => void) | undefined = undefined;
	export let onSelectionClear: (() => void) | undefined = undefined;
	export let onHighlightClick: ((highlight: PdfHighlight) => void) | undefined = undefined;
	export let selectedHighlightId = '';
	export let readingMode: 'continuous' | 'page' = 'continuous';
	export let onPositionChange: ((position: PdfReadingPosition) => void) | undefined = undefined;
	export let onPdfPoint: ((point: { page: number; x: number; y: number }) => void) | undefined = undefined;
	export let pickPdfPoint = false;
	export let citationNumbers: number[] = [];
	export let citationReferences: LibraryReference[] = [];
	export let citationStyles: LibraryCitationStyle[] = [];
	export let nonCitationRegions: PdfSelectionRect[] = [];
	export let onCitationHover: ((citation: { numbers: number[]; items?: LibraryReference[]; anchor: HTMLElement; rect: DOMRect } | null) => void) | undefined = undefined;
	$: knownCitations = new Set(citationNumbers);
	let lastCitationCheck = 0;
	let citationCheck = 0;
	const destinationPages = new WeakMap<PDFDocumentProxy, Map<string, Promise<number | null>>>();
	function citationDestinationPage(target: Element | null) {
		const source = pdf;
		const destination = pdfCitationLinkDestination(target);
		if (typeof destination === 'number') return destination;
		if (!source || !destination) return null;
		const cached = typeof destination === 'string' ? null : source.cachedPageNumber(destination);
		if (cached != null) return cached - 1;
		let pages = destinationPages.get(source);
		if (!pages) {
			pages = new Map();
			destinationPages.set(source, pages);
		}
		const key = typeof destination === 'string' ? destination : `${destination.num}:${destination.gen}`;
		let pending = pages.get(key);
		if (!pending) {
			pending = (async () => {
				const page = typeof destination === 'string' ? (await source.getDestination(destination))?.[0] : destination;
				if (typeof page === 'number') return page;
				return page ? await source.getPageIndex(page) : null;
			})().catch(() => null);
			pages.set(key, pending);
		}
		return pending;
	}
	function excludedCitationArea(pageNode: HTMLElement | null, point: { x: number; y: number }) {
		if (!pageNode || !nonCitationRegions.length) return false;
		const number = Number(pageNode.dataset.pageNumber);
		const bounds = pageNode.getBoundingClientRect();
		const rotation = viewer?.getPageView(number - 1)?.viewport.rotation ?? 0;
		const x = (point.x - bounds.left) / bounds.width, y = (point.y - bounds.top) / bounds.height;
		return nonCitationRegions.some(region => {
			if (region.page !== number) return false;
			const rect = pdfDisplayRect(region, rotation);
			return x >= rect.x && x <= rect.x + rect.width && y >= rect.y && y <= rect.y + rect.height;
		});
	}
	async function citationHovered(event: PointerEvent) {
		if (!onCitationHover || pointerStart || window.getSelection()?.toString() || performance.now() - lastCitationCheck < 70) return;
		const check = ++citationCheck;
		lastCitationCheck = performance.now();
		const target = event.target instanceof HTMLElement ? event.target : null;
		const layer = pdfCitationTextLayer(target);
		if (!layer) { if (pdfStructuralLink(target)) onCitationHover(null); return; }
		if (!target || (!knownCitations.size && !citationReferences.length)) return;
		const point = { x: event.clientX, y: event.clientY };
		if (excludedCitationArea(target.closest<HTMLElement>('.page'), point)) { onCitationHover(null); return; }
		const immediate = pdfCitationAtPoint(layer, point, knownCitations, citationStyles, citationReferences, target);
		if (immediate) { onCitationHover({ ...immediate, anchor: target }); return; }
		const source = pdf;
		const ownLink = target.closest<HTMLAnchorElement>('[data-internal-link] a[href]');
		const links = ownLink ? [ownLink] : pdfNearbyCitationLinks(layer, point);
		for (const link of links) {
			const destination = citationDestinationPage(link);
			if (destination === null) continue;
			const destinationPage = destination instanceof Promise ? await destination : destination;
			if (check !== citationCheck || pdf !== source || !target.isConnected) return;
			const found = pdfCitationAtPoint(layer, point, knownCitations, citationStyles, citationReferences, target, destinationPage, link);
			if (found) { onCitationHover({ ...found, anchor: target }); return; }
		}
	}
	/** Move existing nodes only: PDF.js search and accessibility retain their span mappings. */
	function orderTextLayer(pageNumber: number) {
		const pageView = viewer?.getPageView(pageNumber - 1);
		if (!pageView || pageView.viewport.rotation % 360) return;
		const layer = (pageView.div as HTMLElement).querySelector<HTMLElement>('.textLayer');
		if (!layer || layer.dataset.libraryReadingOrder) return;
		const bounds = layer.getBoundingClientRect();
		if (!bounds.width || !bounds.height) return;
		const arrange = (parent: HTMLElement) => {
			const nodes = Array.from(parent.children).filter((node): node is HTMLElement => node instanceof HTMLElement && node.tagName === 'SPAN');
			for (const node of nodes) if (node.classList.contains('markedContent')) arrange(node);
			if (nodes.length < 8 || nodes.some(node => node.dir === 'rtl')) return;
			const rects = nodes.map(node => {
				const children = node.classList.contains('markedContent') ? Array.from(node.querySelectorAll<HTMLElement>('span:not(.markedContent)')) : [node];
				const boxes = children.map(child => child.getBoundingClientRect());
				const left = Math.min(...boxes.map(box => box.left)); const top = Math.min(...boxes.map(box => box.top));
				return { x: (left - bounds.left) / bounds.width, y: (top - bounds.top) / bounds.height,
					width: (Math.max(...boxes.map(box => box.right)) - left) / bounds.width, height: (Math.max(...boxes.map(box => box.bottom)) - top) / bounds.height };
			});
			const order = pdfTextReadingOrder(rects);
			if (order.every((index, position) => index === position)) return;
			const breaks = new Map(nodes.map(node => [node, node.nextElementSibling?.tagName === 'BR' ? node.nextElementSibling : null]));
			const fragment = document.createDocumentFragment();
			for (const index of order) { fragment.append(nodes[index]); const lineBreak = breaks.get(nodes[index]); if (lineBreak) fragment.append(lineBreak); }
			parent.insertBefore(fragment, parent.querySelector(':scope > .endOfContent'));
		};
		arrange(layer); layer.dataset.libraryReadingOrder = 'true';
	}
	const renderedTextPages = new Set<number>();
	/** Scanned pages receive only measured OCR words; native PDF.js spans remain authoritative. */
	function renderSourceTextLayers() {
		if (!canvasHost || !viewer) return;
		const measure = document.createElement('canvas').getContext('2d');
		if (!measure) return;
		for (const number of renderedTextPages) {
			const pageView = viewer.getPageView(number - 1);
			const pageNode = pageView?.div as HTMLElement | undefined;
			if (!pageNode) continue;
			const existing = pageNode.querySelector<HTMLElement>('[data-library-ocr]');
			if (pageNode.querySelector('.textLayer')?.textContent?.trim()) { existing?.remove(); continue; }
			const lines = sourceTextLines.filter(line => line.page === number && line.words.length);
			if (!lines.length) { existing?.remove(); continue; }
			const rotation = ((pageView.viewport.rotation % 360) + 360) % 360;
			const width = rotation % 180 ? pageNode.clientHeight : pageNode.clientWidth;
			const height = rotation % 180 ? pageNode.clientWidth : pageNode.clientHeight;
			if (!width || !height) continue;
			const key = JSON.stringify([width, height, rotation, lines]);
			if (existing?.dataset.libraryOcrKey === key) continue;
			existing?.remove();
			const layer = document.createElement('div');
			layer.dataset.libraryOcr = '';
			layer.dataset.libraryOcrKey = key;
			layer.style.width = `${width}px`; layer.style.height = `${height}px`;
			if (rotation === 90) layer.style.transform = `translateX(${pageNode.clientWidth}px) rotate(90deg)`;
			if (rotation === 180) layer.style.transform = `translate(${width}px, ${height}px) rotate(180deg)`;
			if (rotation === 270) layer.style.transform = `translateY(${pageNode.clientHeight}px) rotate(270deg)`;
			const order = pdfTextReadingOrder(lines.map(line => ({ x: line.bbox[0], y: line.bbox[1], width: line.bbox[2] - line.bbox[0], height: line.bbox[3] - line.bbox[1] })));
			const seen = new Set<string>();
			for (const index of order) {
				for (const word of lines[index].words) {
					const key = `${word.bbox.join(':')}:${word.text}`;
					if (seen.has(key)) continue;
					seen.add(key);
					const [left, top, right, bottom] = word.bbox;
					const size = (bottom - top) * height;
					measure.font = `${size}px sans-serif`;
					const textWidth = measure.measureText(word.text).width;
					if (!textWidth) continue;
					const span = document.createElement('span');
					span.textContent = word.text;
					span.dataset.sourceBbox = word.bbox.join(',');
					span.style.cssText = `left:${left * width}px;top:${top * height}px;font-size:${size}px;transform:scaleX(${(right - left) * width / textWidth})`;
					layer.append(span, document.createTextNode(' '));
				}
				layer.append(document.createTextNode('\n'));
			}
			pageNode.append(layer);
		}
	}
	$: if (mounted && sourceTextLines) renderSourceTextLayers();
	let appliedReadingMode = readingMode;
	let syncUntil = 0;
	let positionRequest = 0;
	let deferredPosition: PdfReadingPosition | null = null;

	const i18n = getContext<Writable<I18n>>('i18n');
	let container: HTMLDivElement;
	let canvasHost: HTMLDivElement;
	let readerRoot: HTMLDivElement;
	let textSelection: PdfTextSelection | null = null;
	let selectionRange: Range | null = null;
	let selectionPoint: { x: number; y: number } | undefined;
	let activeHighlight: PdfHighlight | null = null;
	let activeSource: PdfSourceRegion | null = null;
	let activeMaterial: PdfMaterialRegion | null = null;
	let materialAnchor: HTMLElement | null = null;
	let sourceAnchor: DOMRect | null = null;
	let highlightAnchor: HTMLElement | null = null;
	let focusHighlightActions = false;
	let focusMaterialActions = false;
	let pointerStart: { x: number; y: number } | null = null;
	let selectionTimer: ReturnType<typeof setTimeout> | undefined;
	let loading = true;
	let error = '';
	let pageCount = 0;
	let activePage = 1;
	let pageInput = 1;
	let zoom = 1;
	let fitScale = 1;
	let query = '';
	let showSearch = false;
	let showOutline = false;
	let nightMode = document.documentElement.classList.contains('dark');
	let matches = { current: 0, total: 0 };
	type OutlineEntry = { title: string; depth: number; dest: string | unknown[] | null };
	let outline: OutlineEntry[] = [];
	let viewer: PdfViewer | null = null;
	let eventBus: EventBus | null = null;
	let links: PDFLinkService | null = null;
	let pdf: PDFDocumentProxy | null = null;
	let task: PDFDocumentLoadingTask | null = null;
	let lifetime: AbortController | null = null;
	let generation = 0;
	let mounted = false;
	let previousUrl: typeof url;
	let previousData: typeof data;
	let previousId: string;
	type RetainedView = PdfViewState & { page: number };
	let retainedView: RetainedView | null = null;
	let readyDocument: { url: typeof url; promise: Promise<boolean>; resolve: (ready: boolean) => void } | null = null;
	let requestedPage: number | undefined;
	let resize: ResizeObserver | null = null;
	let resizeFrame = 0;
	let lastProgress = '';
	let restoringView = false;
	let viewWidth = 0;
	let lastLocation: { pageNumber: number; left: number; top: number } | null = null;
	let layoutOnly = false;
	const resumeProgress = () => { layoutOnly = false; syncUntil = 0; positionRequest++; };
	const clearSelection = () => {
		if (textSelection) onSelectionClear?.();
		textSelection = null;
		selectionRange = null;
	};
	export const clearTextSelection = () => {
		clearSelection();
		const selection = window.getSelection();
		if (selection?.anchorNode && canvasHost?.contains(selection.anchorNode)) selection.removeAllRanges();
	};
	const markMaterialSelection = () => {
		for (const mark of canvasHost?.querySelectorAll<HTMLElement>('[data-material-id]') ?? []) {
			const selected = mark.dataset.materialId === activeMaterial?.id;
			mark.dataset.selected = String(selected);
			mark.setAttribute('aria-pressed', String(selected));
		}
	};
	const clearMaterial = (dismissed = false) => {
		if (activeMaterial || dismissed) onMaterialSelect?.(null, dismissed);
		activeMaterial = null; materialAnchor = null; focusMaterialActions = false;
		markMaterialSelection();
	};
	const closeActions = (dismissMaterial = false) => {
		clearSelection();
		clearMaterial(dismissMaterial);
		activeHighlight = null;
		activeSource = null; sourceAnchor = null;
		highlightAnchor = null;
		focusHighlightActions = false;
	};
	/** Keep the action slot outside document flow and inside the visible reading area. */
	const floatingActions = (node: HTMLElement, _state: unknown) => {
		let disposed = false;
		const getAnchor = () => {
			const viewport = container.getBoundingClientRect();
			const rects = activeMaterial && materialAnchor?.isConnected ? [materialAnchor.getBoundingClientRect()]
				: activeSource && sourceAnchor ? [sourceAnchor] : highlightAnchor?.isConnected ? [highlightAnchor.getBoundingClientRect()] : [];
			return pdfSelectionAnchor(rects, viewport, selectionPoint);
		};
		const reference = {
			contextElement: container,
			getBoundingClientRect: () => {
				const rect = getAnchor();
				return rect ? new DOMRect(rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top) : new DOMRect();
			}
		};
		const update = async () => {
			if (!getAnchor()) { node.style.visibility = 'hidden'; return; }
			const position = await computePosition(reference, node, {
				placement: 'top', middleware: [offset(8), flip({ boundary: container, padding: 8 }), shift({ boundary: container, padding: 8 })]
			});
			if (disposed) return;
			node.style.left = `${position.x}px`;
			node.style.top = `${position.y}px`;
			node.style.visibility = getAnchor() ? 'visible' : 'hidden';
			if (focusHighlightActions && activeHighlight && node.style.visibility === 'visible') {
				focusHighlightActions = false;
				node.querySelector<HTMLElement>('button:not(:disabled), [href], input, [tabindex="0"]')?.focus();
			}
			if (focusMaterialActions && activeMaterial && node.style.visibility === 'visible') {
				focusMaterialActions = false;
				node.querySelector<HTMLElement>('button:not(:disabled), [href], [tabindex="0"]')?.focus();
			}
		};
		const stop = autoUpdate(reference, node, update);
		return { update, destroy: () => { disposed = true; stop(); } };
	};

	const publishView = (location: { pageNumber: number; left: number; top: number }) => {
		if (!pageCount || !viewer || restoringView || layoutOnly || !container.clientWidth || !container.clientHeight || container.clientWidth !== viewWidth) return;
		lastLocation = { pageNumber: location.pageNumber, left: location.left, top: location.top };
		const progress: PdfReadingProgress = {
			documentId, page: location.pageNumber, pageCount, progress: location.pageNumber / pageCount,
			scale: viewer.currentScaleValue === 'page-width' ? 'page-width' : Math.round(viewer.currentScale * 10000) / 10000,
			left: location.left, top: location.top
		};
		const current = JSON.stringify(progress);
		if (current === lastProgress) return;
		lastProgress = current;
		onPageChange?.(progress);
		if (performance.now() >= syncUntil && onPositionChange) {
			const viewport = container.getBoundingClientRect();
			const pageNode = Array.from(canvasHost.querySelectorAll<HTMLElement>('.page'))
				.find(node => node.getBoundingClientRect().bottom > viewport.top + 12);
			if (pageNode) {
				const bounds = pageNode.getBoundingClientRect();
				onPositionChange({ page: Number(pageNode.dataset.pageNumber),
					x: Math.max(0, Math.min(1, (viewport.left + 16 - bounds.left) / bounds.width)),
					y: Math.max(0, Math.min(1, (viewport.top + 12 - bounds.top) / bounds.height)) });
			}
		}
	};
	const captureView = (): RetainedView | null => {
		if (!viewer || !lastLocation) return null;
		return {
			page: lastLocation.pageNumber, left: lastLocation.left, top: lastLocation.top,
			scale: viewer.currentScaleValue === 'page-width' ? 'page-width' : viewer.currentScale
		};
	};
	const jump = (number: number) => {
		resumeProgress();
		if (viewer && pageCount) viewer.currentPageNumber = pdfPageNumber(number, pageCount);
	};
	export const resetView = () => {
		if (viewer) { viewer.currentScaleValue = 'page-width'; fitScale = viewer.currentScale; }
	};
	let lastPicked: { node: HTMLElement; x: number; y: number } | undefined;
	function pdfPointAt(node: HTMLElement, horizontal: number, vertical: number) {
		const page = Number(node.dataset.pageNumber);
		const pageView = viewer?.getPageView(page - 1);
		if (!pageView?.pdfPage) return;
		const viewport = pageView.viewport;
		const [x, y] = viewport.convertToPdfPoint(horizontal * viewport.width, vertical * viewport.height);
		const [left, , , top] = pageView.pdfPage.view;
		return {page, x: x - left, y: top - y};
	}
	function selectPdfPoint(event: MouseEvent) {
		if (!onPdfPoint || !(event.target instanceof Element) || event.target.closest('a')) return;
		const node = event.target.closest<HTMLElement>('.page[data-page-number]');
		if (!node) return;
		const bounds = node.getBoundingClientRect();
		lastPicked = {node, x:(event.clientX - bounds.left) / bounds.width, y:(event.clientY - bounds.top) / bounds.height};
		if (event.type === 'dblclick' || pickPdfPoint) {
			const position = pdfPointAt(node, lastPicked.x, lastPicked.y);
			if (position) onPdfPoint(position);
		}
	}
	export function currentPdfPoint() {
		if (!viewer || !container) return;
		const visible = container.getBoundingClientRect();
		if (lastPicked && canvasHost.contains(lastPicked.node)) {
			const box = lastPicked.node.getBoundingClientRect();
			const y = box.top + lastPicked.y * box.height, x = box.left + lastPicked.x * box.width;
			if (y >= visible.top && y <= visible.bottom && x >= visible.left && x <= visible.right) return pdfPointAt(lastPicked.node, lastPicked.x, lastPicked.y);
		}
		const node = viewer.getPageView(viewer.currentPageNumber - 1)?.div;
		if (!node) return;
		const box = node.getBoundingClientRect();
		if (!box.width || !box.height) return;
		return pdfPointAt(node,
			(Math.max(box.left,visible.left) + Math.min(box.right,visible.right) - 2 * box.left) / (2 * box.width),
			(Math.max(box.top,visible.top) + Math.min(box.bottom,visible.bottom) - 2 * box.top) / (2 * box.height));
	}
	export async function pagePointRect(
		page: number, left: number, top: number, width: number, height: number
	): Promise<PdfSelectionRect | undefined> {
		const currentPdf = pdf;
		if (!currentPdf || page < 1 || page > currentPdf.numPages) return;
		const pdfPage = await currentPdf.getPage(page);
		if (pdf !== currentPdf) return;
		const [x1, y1, x2, y2] = pdfPage.view;
		return {
			page, x: left / (x2 - x1), y: top / (y2 - y1),
			width: width / (x2 - x1), height: height / (y2 - y1), coordinateSpace: 'pdf'
		};
	}
	/** Wait for the specified PDF to finish initializing and restoring its view. */
	export async function waitForDocument(expectedUrl: string): Promise<boolean> {
		const pending = readyDocument;
		return pending?.url === expectedUrl && await pending.promise && readyDocument === pending;
	}
	/** Scroll a bilingual partner position without publishing it back to the partner. */
	export const syncPosition = async (position: PdfReadingPosition): Promise<void> => {
		const request = ++positionRequest;
		const currentViewer = viewer; const currentPdf = pdf;
		if (!currentViewer || !currentPdf) return;
		if (!container.clientWidth || !container.clientHeight) { deferredPosition = position; return; }
		deferredPosition = null;
		const number = pdfPageNumber(position.page, pageCount);
		const pageView = currentViewer.getPageView(number - 1);
		if (!pageView.pdfPage) {
			const page = await currentPdf.getPage(number);
			if (viewer !== currentViewer || pdf !== currentPdf || request !== positionRequest) return;
			if (!pageView.pdfPage) pageView.setPdfPage(page);
		}
		if (request !== positionRequest) return;
		syncUntil = performance.now() + 250;
		layoutOnly = false;
		const [left, top] = pageView.viewport.convertToPdfPoint(
			Math.max(0, Math.min(1, position.x)) * pageView.viewport.width,
			Math.max(0, Math.min(1, position.y)) * pageView.viewport.height - 12);
		currentViewer.scrollPageIntoView({ pageNumber: number,
			destArray: [null, { name: 'XYZ' }, left, top, null],
			allowNegativeOffset: true, ignoreDestinationZoom: true });
	};
	/** Reveal a source passage using PDF.js coordinates at the current zoom. */
	export const revealRegion = async (rect: PdfSelectionRect): Promise<void> => {
		const currentViewer = viewer;
		const currentPdf = pdf;
		if (!currentViewer || !currentPdf || !Number.isFinite(rect.x) || !Number.isFinite(rect.y)) return;
		const number = pdfPageNumber(rect.page, pageCount);
		const pageView = currentViewer.getPageView(number - 1);
		if (!pageView.pdfPage) {
			const pdfPage = await currentPdf.getPage(number);
			if (viewer !== currentViewer || pdf !== currentPdf) return;
			if (!pageView.pdfPage) pageView.setPdfPage(pdfPage);
		}
		const region = pdfDisplayRect(rect, pageView.viewport.rotation);
		const [left, top] = pageView.viewport.convertToPdfPoint(
			Math.max(0, Math.min(1, region.x)) * pageView.viewport.width,
			Math.max(0, Math.min(1, region.y) * pageView.viewport.height - 32)
		);
		resumeProgress();
		closeActions();
		currentViewer.scrollPageIntoView({ pageNumber: number,
			destArray: [null, { name: 'XYZ' }, left, top, null],
			allowNegativeOffset: true, ignoreDestinationZoom: true });
	};
	const zoomBy = (factor: number) => {
		resumeProgress();
		if (viewer) viewer.currentScale = Math.max(0.25 * fitScale, Math.min(4 * fitScale, viewer.currentScale * factor));
	};
	const search = (again = false, backwards = false) => eventBus?.dispatch('find', {
		source: viewer, type: again ? 'again' : '', query, phraseSearch: true,
		caseSensitive: false, entireWord: false, highlightAll: true, findPrevious: backwards, matchDiacritics: false
	});
	const closeSearch = () => {
		showSearch = false;
		eventBus?.dispatch('findbarclose', { source: viewer });
	};
	const activateHighlight = (highlight: PdfHighlight, anchor: HTMLElement | null, keyboard = false) => {
		closeActions();
		selectionPoint = undefined;
		activeHighlight = highlight;
		highlightAnchor = anchor;
		focusHighlightActions = keyboard;
		onHighlightClick?.(highlight);
	};
	const activateMaterial = (region: PdfMaterialRegion, anchor: HTMLElement, keyboard = false) => {
		clearSelection();
		activeHighlight = null; highlightAnchor = null; focusHighlightActions = false;
		activeSource = null; sourceAnchor = null; selectionPoint = undefined;
		const changed = activeMaterial?.id !== region.id;
		activeMaterial = region; materialAnchor = anchor; focusMaterialActions = keyboard;
		markMaterialSelection();
		if (changed) onMaterialSelect?.(region);
	};
	/** Passive buttons provide keyboard access while native text receives every pointer gesture. */
	const renderMaterialRegions = () => {
		if (!canvasHost || !pdf || !$$slots.materialActions) return;
		const selected = activeMaterial && materialRegions.find(region => region.id === activeMaterial?.id);
		if (activeMaterial && !selected) clearMaterial();
		else if (selected) activeMaterial = selected;
		const focused = document.activeElement instanceof HTMLElement ? document.activeElement.dataset.materialId : undefined;
		let anchor: HTMLElement | null = null;
		for (const pageNode of canvasHost.querySelectorAll<HTMLElement>('.page')) {
			pageNode.querySelector('[data-library-materials]')?.remove();
			const number = Number(pageNode.dataset.pageNumber);
			const layer = document.createElement('div');
			layer.dataset.libraryMaterials = '';
			const rotation = viewer?.getPageView(number - 1)?.viewport.rotation ?? 0;
			for (const region of materialRegions.filter(region => region.page === number)) {
				const rect = pdfDisplayRect(region.hitRect ?? region.rect, rotation);
				const mark = document.createElement('button');
				mark.type = 'button'; mark.dataset.materialId = region.id;
				mark.setAttribute('aria-label', `${region.label} · ${$i18n.t('Reading page {{number}}', { number })}`);
				mark.addEventListener('focus', () => {
					activateMaterial(region, mark);
					// Tab can first scroll an offscreen region into view; show actions after that scroll.
					requestAnimationFrame(() => { if (mark.isConnected && document.activeElement === mark) activateMaterial(region, mark); });
				});
				mark.addEventListener('click', event => activateMaterial(region, mark, event.detail === 0));
				mark.style.cssText = `left:${rect.x * 100}%;top:${rect.y * 100}%;width:${rect.width * 100}%;height:${rect.height * 100}%`;
				layer.append(mark);
				if (activeMaterial?.id === region.id) anchor = mark;
			}
			if (layer.childNodes.length) pageNode.append(layer);
		}
		materialAnchor = anchor;
		markMaterialSelection();
		if (focused) Array.from(canvasHost.querySelectorAll<HTMLElement>('[data-material-id]')).find(mark => mark.dataset.materialId === focused)?.focus({ preventScroll: true });
	};
	const renderHighlights = () => {
		if (!canvasHost || !pdf) return;
		if (activeHighlight) activeHighlight = highlights.find(mark => mark.id === activeHighlight?.id && mark.interactive !== false) ?? null;
		const anchorPage = highlightAnchor?.closest<HTMLElement>('.page')?.dataset.pageNumber;
		let nextHighlightAnchor: HTMLElement | null = null;
		const keyboardHighlights = new Set<string>();
		for (const pageNode of canvasHost.querySelectorAll<HTMLElement>('.page')) {
			pageNode.querySelector('[data-library-highlights]')?.remove();
			const number = Number(pageNode.dataset.pageNumber);
			const layer = document.createElement('div');
			layer.dataset.libraryHighlights = '';
			const rotation = viewer?.getPageView(number - 1)?.viewport.rotation ?? 0;
			for (const highlight of highlights) for (const rect of pdfHighlightLines(highlight.rects.map(source => pdfDisplayRect(source, rotation)))) {
				if (rect.page !== number) continue;
				const mark = document.createElement(highlight.interactive !== false && (onHighlightClick || $$slots.highlightActions) ? 'button' : 'span');
				mark.dataset.highlightId = highlight.id;
				mark.dataset.color = highlight.color ?? 'yellow';
				mark.dataset.selected = String(highlight.id === selectedHighlightId);
				if (mark instanceof HTMLButtonElement) {
					mark.type = 'button';
					mark.tabIndex = keyboardHighlights.has(highlight.id) ? -1 : 0;
					keyboardHighlights.add(highlight.id);
					mark.setAttribute('aria-label', `${$i18n.t('Highlight')} ${highlights.indexOf(highlight) + 1}`);
					mark.addEventListener('click', (event) => activateHighlight(highlight, mark, event.detail === 0));
				}
				mark.style.cssText = `left:${rect.x * 100}%;top:${rect.y * 100}%;width:${rect.width * 100}%;height:${rect.height * 100}%`;
				layer.append(mark);
				if (activeHighlight?.id === highlight.id && !nextHighlightAnchor && (!anchorPage || number === Number(anchorPage))) nextHighlightAnchor = mark;
			}
			if (layer.childNodes.length) pageNode.append(layer);
		}
		highlightAnchor = nextHighlightAnchor;
		renderMaterialRegions();
	};
	const readSelection = (point?: { x: number; y: number }) => {
		if ((!onTextSelection && !$$slots.selectionActions) || !pdf) return false;
		const selection = window.getSelection();
		if (!selection?.rangeCount || selection.isCollapsed || !selection.toString().trim()) { clearSelection(); return false; }
		let range = selection.getRangeAt(0);
		const inTextLayer = (node: Node) => (node instanceof Element ? node : node.parentElement)?.closest('.textLayer, [data-library-ocr]');
		if (!canvasHost.contains(range.startContainer) || !canvasHost.contains(range.endContainer)
			|| !inTextLayer(range.startContainer) || !inTextLayer(range.endContainer)) { clearSelection(); return false; }
		try { range = TextRange.trimmedRange(range); } catch { return false; }
		const selectedRects = Array.from(new Map(Array.from(range.getClientRects(),
			(rect) => [`${rect.left}:${rect.top}:${rect.right}:${rect.bottom}`, rect] as const)).values());
		const rects = Array.from(canvasHost.querySelectorAll<HTMLElement>('.page')).flatMap((node) => {
			if (!range.intersectsNode(node)) return [];
			const number = Number(node.dataset.pageNumber);
			const ocr = node.querySelector('[data-library-ocr]');
			if (ocr) return Array.from(ocr.querySelectorAll<HTMLElement>('[data-source-bbox]')).filter(span => range.intersectsNode(span)).map(span => {
				const [left, top, right, bottom] = span.dataset.sourceBbox!.split(',').map(Number);
				return pdfDisplayRect({ page: number, x: left, y: top, width: right - left, height: bottom - top, coordinateSpace: 'pdf' }, viewer?.getPageView(number - 1)?.viewport.rotation ?? 0);
			});
			const bounds = node.getBoundingClientRect();
			return selectedRects.map(rect => pdfSelectionRect(number, rect, bounds)).filter(rect => rect !== null);
		});
		if (!rects.length) return false;
		clearMaterial();
		activeHighlight = null;
		activeSource = null; sourceAnchor = null;
		highlightAnchor = null;
		selectionRange = range.cloneRange();
		selectionPoint = point;
		textSelection = { documentId, page: rects[0].page, endPage: rects.at(-1)!.page, text: range.toString(), rects: pdfHighlightLines(rects) };
		onTextSelection?.(textSelection);
		return true;
	};
	const onPointerUp = (event: PointerEvent) => {
		if (event.button !== 0) { pointerStart = null; return; }
		const point = { x: event.clientX, y: event.clientY };
		const dragged = pointerStart && Math.hypot(point.x - pointerStart.x, point.y - pointerStart.y) > 4;
		pointerStart = null;
		// The browser finishes touch/native selection after pointerup.
		clearTimeout(selectionTimer);
		selectionTimer = setTimeout(() => {
			if (readSelection(point) || dragged) return;
			activeHighlight = null;
			activeSource = null; sourceAnchor = null;
			const pageNode = event.target instanceof Element ? event.target.closest<HTMLElement>('.page') : null;
			if (!pageNode) return;
			const bounds = pageNode.getBoundingClientRect();
			const number = Number(pageNode.dataset.pageNumber);
			const layer = pageNode.querySelector<HTMLElement>('[data-library-ocr]') ?? pageNode.querySelector<HTMLElement>('.textLayer');
			if (pdfStructuralLink(event.target instanceof Element ? event.target : null)) { onCitationHover?.(null); return; }
			const citation = layer && !excludedCitationArea(pageNode, point)
				&& pdfCitationAtPoint(layer, point, knownCitations, citationStyles, citationReferences, event.target as Element);
			if (citation && onCitationHover) { onCitationHover({ ...citation, anchor: event.target as HTMLElement }); return; }
			// PDF.js retains its native link click/navigation; only our source actions stop here.
			if (event.target instanceof Element && event.target.closest('a')) return;
			const x = (point.x - bounds.left) / bounds.width; const y = (point.y - bounds.top) / bounds.height;
			const rotation = viewer?.getPageView(number - 1)?.viewport.rotation ?? 0;
			const highlight = pdfHighlightAtPoint(highlights, number,
				x, y, rotation);
			if (!highlight) {
				const material = $$slots.materialActions && pdfMaterialAtPoint(materialRegions, number, x, y, rotation);
				if (material) {
					const anchor = Array.from(pageNode.querySelectorAll<HTMLElement>('[data-material-id]')).find(mark => mark.dataset.materialId === material.id);
					if (anchor) activateMaterial(material, anchor);
					return;
				}
				if (!$$slots.sourceActions) return;
				const candidates = sourceRegions.filter(region => {
					const rect = pdfDisplayRect(region.rect, rotation);
					return region.page === number && x >= rect.x && x <= rect.x + rect.width && y >= rect.y && y <= rect.y + rect.height;
				});
				activeSource = candidates.sort((a, b) => a.rect.width * a.rect.height - b.rect.width * b.rect.height)[0] ?? null;
				if (activeSource) { sourceAnchor = new DOMRect(point.x - 3, point.y - 3, 6, 6); selectionPoint = point; }
				return;
			}
			const marks = Array.from(pageNode.querySelectorAll<HTMLElement>('[data-highlight-id]'));
			const anchor = marks.find(mark => {
				const rect = mark.getBoundingClientRect();
				return mark.dataset.highlightId === highlight.id && point.x >= rect.left && point.x <= rect.right && point.y >= rect.top && point.y <= rect.bottom;
			}) ?? null;
			activateHighlight(highlight, anchor);
		}, 0);
	};

	const dispose = async () => {
		closeActions();
		clearTimeout(selectionTimer);
		lifetime?.abort();
		lifetime = null;
		viewer?.setDocument(null);
		links?.setDocument(null);
		viewer = null;
		links = null;
		eventBus = null;
		pdf = null;
		renderedTextPages.clear();
		const previous = task;
		task = null;
		try { await previous?.destroy(); } catch { /* A superseded loading worker may already be destroyed. */ }
	};

	const load = async (view: RetainedView | null = null) => {
		const current = ++generation;
		readyDocument?.resolve(false);
		const ready = Promise.withResolvers<boolean>();
		readyDocument = { url, ...ready };
		positionRequest++; deferredPosition = null;
		const source = { url, data, page: page ?? view?.page ?? initialPage, view: view ?? initialView };
		loading = true;
		restoringView = true;
		lastProgress = '';
		lastLocation = null;
		layoutOnly = false;
		error = '';
		pageCount = 0;
		outline = [];
		matches = { current: 0, total: 0 };
		query = '';
		await dispose();
		if (current !== generation) return;
		if (!source.url && !source.data) { loading = false; ready.resolve(false); return; }
		try {
			const engine = await import('pdfjs-dist');
			const library = await import('pdfjs-dist/web/pdf_viewer.mjs');
			if (current !== generation) return;
			engine.GlobalWorkerOptions.workerSrc = pdfWorkerUrl;
			lifetime = new AbortController();
			const bus = new library.EventBus();
			eventBus = bus;
			const linkService = new library.PDFLinkService({ eventBus: bus, externalLinkTarget: 2, externalLinkRel: 'noopener noreferrer', ignoreDestinationZoom: true });
			links = linkService;
			const find = new library.PDFFindController({ eventBus: bus, linkService });
			const viewerOptions = {
				container, viewer: canvasHost, eventBus: bus, linkService, findController: find,
				textLayerMode: 1, annotationMode: 1, maxCanvasPixels: 16_777_216,
				removePageBorders: true, abortSignal: lifetime.signal
			};
			const nextViewer = new library.PDFViewer(viewerOptions);
			viewer = nextViewer;
			nextViewer.scrollMode = readingMode === 'page' ? 3 : 0;
			appliedReadingMode = readingMode;
			linkService.setViewer(nextViewer);
			bus.on('pagesinit', async () => {
				if (current !== generation) return;
				const number = pdfPageNumber(source.page, pageCount);
				activePage = number; pageInput = number;
				try {
					// Load the target page's own dimensions before restoring its PDF coordinates.
					const pageView = nextViewer.getPageView(number - 1);
					if (!pageView.pdfPage) {
						const pdfPage = await pdf!.getPage(number);
						if (current !== generation) return;
						if (!pageView.pdfPage) pageView.setPdfPage(pdfPage);
					}
					nextViewer.currentPageNumber = number;
					nextViewer.currentScaleValue = 'page-width';
					fitScale = nextViewer.currentScale;
					const scale = source.view?.scale;
					if (typeof scale === 'number' && Number.isFinite(scale) && scale > 0) nextViewer.currentScale = scale;
					if (Number.isFinite(source.view?.left) && Number.isFinite(source.view?.top)) {
						nextViewer.scrollPageIntoView({ pageNumber: number,
							destArray: [null, { name: 'XYZ' }, source.view!.left, source.view!.top, null],
							allowNegativeOffset: true, ignoreDestinationZoom: true });
					} else nextViewer.currentPageNumber = number;
				} catch {
					if (current === generation) error = $i18n.t('Failed to load file');
				} finally {
					if (current === generation) {
						viewWidth = container.clientWidth;
						restoringView = false;
						nextViewer.update();
						ready.resolve(!error);
					}
				}
			});
			bus.on('pagerendered', renderHighlights);
			bus.on('textlayerrendered', ({ pageNumber }: { pageNumber: number }) => {
				if (current !== generation) return;
				orderTextLayer(pageNumber); renderedTextPages.add(pageNumber); renderSourceTextLayers();
			});
			bus.on('pagechanging', ({ pageNumber }: { pageNumber: number }) => {
				if (current !== generation) return;
				activePage = pageNumber;
				pageInput = pageNumber;
				// PAGE mode attaches its page after this event, including cached pages.
				queueMicrotask(() => { if (current === generation) renderHighlights(); });
			});
			bus.on('updateviewarea', ({ location }: { location: { pageNumber: number; left: number; top: number } }) => {
				if (current === generation) publishView(location);
			});
			bus.on('scalechanging', ({ scale }: { scale: number }) => { if (current === generation) { zoom = scale; closeActions(); } });
			bus.on('updatefindmatchescount', ({ matchesCount }: { matchesCount: typeof matches }) => {
				if (current === generation) matches = matchesCount;
			});
			bus.on('updatefindcontrolstate', ({ matchesCount }: { matchesCount: typeof matches }) => {
				if (current === generation && matchesCount) matches = matchesCount;
			});
			const loadingTask = engine.getDocument({
				...(source.data ? { data: new Uint8Array(source.data instanceof ArrayBuffer ? source.data.slice(0) : source.data.slice()) }
					: { url: source.url!, withCredentials: true,
					httpHeaders: new URL(source.url!, window.location.href).origin === window.origin && localStorage.token
						? { Authorization: `Bearer ${localStorage.token}` } : undefined }),
				CMapReaderFactory: PdfCMapReader, StandardFontDataFactory: PdfFontReader, WasmFactory: PdfWasmReader,
				useWorkerFetch: false, isEvalSupported: false
			});
			task = loadingTask;
			const loaded = await loadingTask.promise;
			if (current !== generation) return;
			pdf = loaded;
			pageCount = loaded.numPages;
			linkService.setDocument(loaded);
			nextViewer.setDocument(loaded);
			loading = false;
			const entries = await loaded.getOutline().catch(() => null);
			if (current !== generation) return;
			const flatten = (items: NonNullable<typeof entries>, depth = 0): OutlineEntry[] => items.flatMap(item => [
				{ title: item.title, depth, dest: item.dest }, ...flatten(item.items, depth + 1)
			]);
			outline = flatten(entries ?? []);
		} catch {
			if (current !== generation) return;
			error = $i18n.t('Failed to load file');
			loading = false;
			ready.resolve(false);
		}
	};

	$: if (mounted && (url !== previousUrl || data !== previousData || documentId !== previousId)) {
		retainedView = preserveViewOnReload && documentId === previousId ? captureView() ?? retainedView : null;
		previousUrl = url;
		previousData = data;
		previousId = documentId;
		void load(retainedView);
	}
	$: if (mounted && viewer && readingMode !== appliedReadingMode) {
		appliedReadingMode = readingMode;
		const number = viewer.currentPageNumber;
		viewer.scrollMode = readingMode === 'page' ? 3 : 0;
		viewer.currentPageNumber = number;
		viewer.update();
		// Switching modes can reattach cached page DOM without a pagerendered event.
		queueMicrotask(renderHighlights);
	}
	$: if (mounted && highlights && selectedHighlightId !== undefined) renderHighlights();
	$: if (mounted && materialRegions) renderMaterialRegions();
	$: if (mounted && page !== undefined && page !== requestedPage) {
		requestedPage = page;
		jump(page);
	}
	onMount(() => {
		mounted = true;
		previousUrl = url;
		previousData = data;
		previousId = documentId;
		void load();
		const themeObserver = new MutationObserver(() => {
			nightMode = document.documentElement.classList.contains('dark');
		});
		themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
		const onSelectionChange = () => {
			if (!pointerStart && (textSelection || document.activeElement === container)) readSelection();
		};
		const onOutsidePointerDown = (event: PointerEvent) => {
			if (event.target instanceof Node && !readerRoot.contains(event.target)) closeActions();
		};
		const onOutsidePointerUp = (event: PointerEvent) => {
			if (pointerStart && event.target instanceof Node && !container.contains(event.target)) onPointerUp(event);
		};
		document.addEventListener('selectionchange', onSelectionChange);
		document.addEventListener('pointerdown', onOutsidePointerDown);
		document.addEventListener('pointerup', onOutsidePointerUp);
		resize = new ResizeObserver(() => {
			cancelAnimationFrame(resizeFrame);
			resizeFrame = requestAnimationFrame(() => {
				if (restoringView || !container.clientWidth || !container.clientHeight) return;
				const widthChanged = viewWidth !== container.clientWidth;
				viewWidth = container.clientWidth;
				if (viewer?.currentScaleValue === 'page-width' && widthChanged) {
					const location = lastLocation;
					// A smaller viewport can clamp the final page. Layout changes must not
					// replace the user's saved position with that temporary clamped location.
					layoutOnly = Boolean(location);
					restoringView = true;
					resetView();
					if (location) viewer.scrollPageIntoView({ pageNumber: location.pageNumber,
						destArray: [null, { name: 'XYZ' }, location.left, location.top, null],
						allowNegativeOffset: true, ignoreDestinationZoom: true });
					restoringView = false;
				}
				viewer?.update();
				if (deferredPosition) void syncPosition(deferredPosition);
			});
		});
		resize.observe(container);
		return () => {
			document.removeEventListener('selectionchange', onSelectionChange);
			document.removeEventListener('pointerdown', onOutsidePointerDown);
			document.removeEventListener('pointerup', onOutsidePointerUp);
			themeObserver.disconnect();
		};
	});
	onDestroy(() => {
		generation++;
		readyDocument?.resolve(false);
		readyDocument = null;
		resize?.disconnect();
		cancelAnimationFrame(resizeFrame);
		void dispose();
	});
</script>

<!-- svelte-ignore a11y-no-static-element-interactions -->
<div class="pdf-reader relative flex flex-col overflow-hidden {className}" class:pdf-night={nightMode} bind:this={readerRoot} data-pdf-document={documentId} on:pointerdown={resumeProgress} on:keydown={(event) => { resumeProgress(); if (event.key === 'Escape') closeActions(true); }} on:wheel|passive={resumeProgress} on:touchstart|passive={resumeProgress}>
	<div class="pdf-toolbar" role="toolbar" aria-label={$i18n.t('PDF controls')}>
		<Tooltip content={$i18n.t('Table of contents')}>
			<button class="pdf-action" class:active={showOutline} disabled={!outline.length} aria-label={$i18n.t('Table of contents')} aria-expanded={showOutline} on:click={() => showOutline = !showOutline}><ListBullet className="size-4" /></button>
		</Tooltip>
		<Tooltip content={$i18n.t('Search in document')}>
			<button class="pdf-action" class:active={showSearch} disabled={!pageCount} aria-label={$i18n.t('Search in document')} aria-expanded={showSearch} on:click={() => showSearch ? closeSearch() : showSearch = true}><Search className="size-4" /></button>
		</Tooltip>
		<span class="pdf-divider"></span>
		<button class="pdf-action" on:click={() => jump(activePage - 1)} disabled={activePage <= 1} aria-label={$i18n.t('Previous page')}><ChevronLeft className="size-3.5" /></button>
		<input class="pdf-page-input" type="number" min="1" max={pageCount || 1} bind:value={pageInput} disabled={!pageCount} aria-label={$i18n.t('Page number')} on:change={() => jump(pageInput)} on:keydown={(event) => { if (event.key === 'Enter') jump(pageInput); }} />
		<span class="pdf-page-count">/ {pageCount || '–'}</span>
		<button class="pdf-action" on:click={() => jump(activePage + 1)} disabled={activePage >= pageCount} aria-label={$i18n.t('Next page')}><ChevronRight className="size-3.5" /></button>
		<span class="pdf-toolbar-space"></span>
		<button class="pdf-action" on:click={() => zoomBy(0.8)} disabled={!pageCount || zoom / fitScale <= 0.25} aria-label={$i18n.t('Zoom out')}><Minus className="size-3.5" /></button>
		<Tooltip content={$i18n.t('Fit to width')}><button class="pdf-scale" disabled={!pageCount} on:click={resetView}>{Math.round(zoom / fitScale * 100)}%</button></Tooltip>
		<button class="pdf-action" on:click={() => zoomBy(1.25)} disabled={!pageCount || zoom / fitScale >= 4} aria-label={$i18n.t('Zoom in')}><Plus className="size-3.5" /></button>
	</div>
	{#if showSearch}
		<div class="pdf-search">
			<input type="search" placeholder={$i18n.t('Search in document')} aria-label={$i18n.t('Search in document')} bind:value={query} on:input={() => search()} on:keydown={(event) => { if (event.key === 'Enter') search(true, event.shiftKey); if (event.key === 'Escape') closeSearch(); }} />
			<span class="pdf-matches" aria-live="polite">{matches.current} / {matches.total}</span>
			<button class="pdf-action" on:click={() => search(true, true)} disabled={!query} aria-label={$i18n.t('Previous match')}><ChevronLeft className="size-3.5" /></button>
			<button class="pdf-action" on:click={() => search(true)} disabled={!query} aria-label={$i18n.t('Next match')}><ChevronRight className="size-3.5" /></button>
			<button class="pdf-action" on:click={closeSearch} aria-label={$i18n.t('Close')}><XMark className="size-3.5" /></button>
		</div>
	{/if}
	<div class="pdf-body">
		{#if showOutline && outline.length}
			<nav class="pdf-outline" aria-label={$i18n.t('Table of contents')}>
				{#each outline as entry}
					<button style:padding-left={`${12 + Math.min(entry.depth, 6) * 12}px`} on:click={() => { if (entry.dest) void links?.goToDestination(entry.dest); }}>{entry.title}</button>
				{/each}
			</nav>
		{/if}
		<div class="pdf-pages-wrapper">
			<!-- Selection stays native at every zoom level. -->
			<!-- svelte-ignore a11y-no-static-element-interactions -->
			<div class="pdf-scrollport" class:pdf-point-picker={pickPdfPoint} bind:this={container} on:click={selectPdfPoint} on:dblclick={selectPdfPoint} on:pointermove={citationHovered} on:pointerleave={() => { citationCheck++; }} on:scroll={() => { citationCheck++; onCitationHover?.(null); activeSource = null; sourceAnchor = null; clearMaterial(); }} on:pointerdown={(event) => { citationCheck++; pointerStart = { x: event.clientX, y: event.clientY }; closeActions(); }} on:pointerup={onPointerUp} on:pointercancel={() => { pointerStart = null; }} on:keyup={(event) => { if (event.key !== 'Escape') readSelection(); }}>
				<div class="pdfViewer" bind:this={canvasHost}></div>
			</div>
			{#if textSelection && $$slots.selectionActions}
				<!-- Keep a mouse click on an action from collapsing the native selection. -->
				<!-- svelte-ignore a11y-no-static-element-interactions -->
				<div class="pdf-context-actions pdf-selection-actions" data-pdf-selection-actions role="toolbar" tabindex="-1" aria-label={$i18n.t('Selected text')} use:positionTextSelectionToolbar={{ range: selectionRange, viewport: container }} on:mousedown|preventDefault>
					<slot name="selectionActions" selection={textSelection} />
				</div>
			{:else if activeHighlight && $$slots.highlightActions}
				<div class="pdf-context-actions" data-pdf-highlight-actions role="toolbar" tabindex="-1" aria-label={$i18n.t('Highlight')} use:floatingActions={activeHighlight}>
					<slot name="highlightActions" highlight={activeHighlight} />
				</div>
			{:else if activeMaterial && $$slots.materialActions}
				<div class="pdf-context-actions" data-pdf-material-actions role="toolbar" aria-label={activeMaterial.label} use:floatingActions={activeMaterial}>
					<slot name="materialActions" region={activeMaterial} />
				</div>
			{:else if activeSource && $$slots.sourceActions}
				<div class="pdf-context-actions" role="toolbar" aria-label={$i18n.t('Source')} use:floatingActions={activeSource}>
					<slot name="sourceActions" region={activeSource} />
				</div>
			{/if}
			{#if loading}<div class="pdf-status" role="status"><Spinner className="size-5" /></div>
			{:else if error}<div class="pdf-status" role="alert"><span>{error}</span><button class="rounded-lg px-3 py-1.5 text-sm hover:bg-gray-100 dark:hover:bg-gray-800" on:click={() => load(retainedView)}>{$i18n.t('Retry')}</button></div>{/if}
		</div>
	</div>
</div>

<style>
	.pdf-reader { color: var(--color-gray-600, #4b5563); background: rgb(243 244 246 / 0.6); }
	.pdf-toolbar, .pdf-search { display: flex; flex-wrap: nowrap; flex: none; align-items: center; gap: 2px; height: 36px; overflow-x: auto; scrollbar-width: none; padding: 3px 6px; border-bottom: 1px solid rgb(229 231 235 / 0.8); background: rgb(255 255 255 / 0.94); }
	.pdf-toolbar-space { flex: 1; }
	.pdf-action, .pdf-scale { display: grid; flex: none; place-items: center; height: 28px; min-width: 28px; border: 0; border-radius: 8px; background: transparent; color: inherit; font-size: 11px; font-variant-numeric: tabular-nums; }
	.pdf-action:hover:not(:disabled), .pdf-action.active, .pdf-scale:hover:not(:disabled) { background: rgb(243 244 246); color: rgb(31 41 55); }
	.pdf-action:disabled { opacity: 0.35; cursor: default; }
	.pdf-scale { min-width: 40px; }
	.pdf-divider { width: 1px; height: 16px; margin: 0 3px; background: rgb(229 231 235); }
	.pdf-page-input { width: 34px; padding: 2px; border: 0; border-radius: 4px; text-align: center; font-size: 12px; background: transparent; appearance: textfield; -moz-appearance: textfield; }
	.pdf-page-input::-webkit-inner-spin-button, .pdf-page-input::-webkit-outer-spin-button { -webkit-appearance: none; margin: 0; }
	.pdf-page-count, .pdf-matches { font-size: 12px; white-space: nowrap; font-variant-numeric: tabular-nums; }
	.pdf-search input { flex: 1; min-width: 0; padding: 4px 6px; border: 0; border-radius: 6px; background: transparent; font-size: 12px; }
	.pdf-matches { padding: 0 4px; }
	.pdf-body { display: flex; flex: 1; min-height: 0; position: relative; }
	.pdf-outline { width: min(40%, 240px); flex: none; overflow: auto; border-right: 1px solid rgb(229 231 235); padding: 6px 0; background: rgb(255 255 255 / 0.8); }
	.pdf-outline button { display: block; width: 100%; padding: 7px 10px; text-align: left; font-size: 12px; line-height: 1.4; overflow-wrap: anywhere; }
	.pdf-outline button:hover { background: rgb(243 244 246); }
	.pdf-pages-wrapper { position: relative; flex: 1; min-width: 0; }
	.pdf-scrollport { position: absolute; inset: 0; overflow: auto; overscroll-behavior: contain; }
	.pdf-scrollport :global(.pdfViewer) { --page-margin: 4px auto; --page-border: 0; --spreadHorizontalWrapped-margin-LR: 0; }
	.pdf-point-picker :global(.page), .pdf-point-picker :global(.textLayer span) { cursor: crosshair; }
	.pdf-scrollport :global([data-library-ocr]) { position: absolute; top: 0; left: 0; z-index: 2; overflow: clip; transform-origin: 0 0; pointer-events: none; user-select: text; line-height: 1; text-size-adjust: none; }
	.pdf-scrollport :global([data-library-ocr] > span) { position: absolute; color: transparent; white-space: pre; font-family: sans-serif; line-height: 1; transform-origin: 0 0; cursor: text; pointer-events: auto; }
	.pdf-scrollport :global([data-library-ocr] > span::selection) { background: Highlight; }
	.pdf-scrollport :global([data-library-highlights]) { position: absolute; inset: 0; pointer-events: none; z-index: 4; }
	.pdf-scrollport :global([data-library-highlights] > *) { position: absolute; padding: 0; border: 0; border-radius: 2px; background: #facc15; opacity: 0.3; mix-blend-mode: multiply; pointer-events: none; }
	.pdf-scrollport :global([data-library-highlights] [data-selected='true']), .pdf-scrollport :global([data-library-highlights] button:focus-visible) { box-shadow: inset 0 -2px 0 rgb(113 63 18 / .65); opacity: 0.48; }
	.pdf-scrollport :global([data-library-highlights] [data-color='green']) { background: #4ade80; }
	.pdf-scrollport :global([data-library-highlights] [data-color='blue']) { background: #60a5fa; }
	.pdf-scrollport :global([data-library-highlights] [data-color='pink']) { background: #f472b6; }
	.pdf-scrollport :global([data-library-highlights] [data-color='purple']) { background: #c084fc; }
	.pdf-scrollport :global([data-library-materials]) { position: absolute; inset: 0; pointer-events: none; z-index: 5; }
	.pdf-scrollport :global([data-library-materials] > button) { position: absolute; padding: 0; border: 0; border-radius: 3px; background: transparent; pointer-events: none; }
	.pdf-scrollport :global([data-library-materials] [data-selected='true']), .pdf-scrollport :global([data-library-materials] > button:focus-visible) { outline: 2px solid rgb(96 165 250 / .8); outline-offset: 2px; background: rgb(96 165 250 / .04); }
	.pdf-status { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center; gap: 8px; background: inherit; font-size: 13px; }
	.pdf-context-actions { position: absolute; z-index: 20; display: flex; align-items: center; flex-wrap: wrap; gap: 3px; max-width: calc(100% - 16px); padding: 4px; border: 1px solid rgb(229 231 235 / .8); border-radius: 10px; background: rgb(255 255 255 / .86); backdrop-filter: blur(14px); color: rgb(55 65 81); box-shadow: 0 4px 18px rgb(0 0 0 / 0.12); visibility: hidden; }
	.pdf-selection-actions { position: fixed; width: max-content; }
	:global(.dark) .pdf-context-actions { background: rgb(32 32 35 / .86); color: rgb(229 231 235); border-color: rgb(75 85 99 / .8); }
	:global(.dark) .pdf-reader { color: rgb(156 163 175); background: rgb(24 24 27); }
	:global(.dark) .pdf-toolbar, :global(.dark) .pdf-search, :global(.dark) .pdf-outline { background: rgb(32 32 35 / 0.96); border-color: rgb(75 85 99 / 0.6); }
	:global(.dark) .pdf-action:hover:not(:disabled), :global(.dark) .pdf-action.active, :global(.dark) .pdf-scale:hover:not(:disabled), :global(.dark) .pdf-outline button:hover { background: rgb(55 65 81); color: rgb(229 231 235); }
	:global(.dark) .pdf-divider { background: rgb(75 85 99); }
	/* Like Overleaf: dark mode keeps the PDF itself on its original white paper;
	   only the surrounding reader chrome turns dark, so the page does not glare
	   against pure black. A soft dimming of the page container tames the contrast. */
	:global(.dark) .pdf-reader :global(.page) { box-shadow: 0 1px 4px rgb(0 0 0 / .5); }
	:global(.dark) .pdf-reader { background: rgb(38 38 42); }
	/* Night mode (user-toggled): invert + hue-rotate so white→dark, black→light,
	   colored figures stay roughly correct. Brightness 0.9 softens the harsh white-on-black. */
	.pdf-reader.pdf-night :global(.page canvas) { filter: invert(1) hue-rotate(180deg) brightness(0.9); }
	.pdf-reader.pdf-night :global(.page .textLayer) { filter: invert(1) hue-rotate(180deg); }
</style>
