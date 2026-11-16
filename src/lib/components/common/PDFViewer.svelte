<script lang="ts">
	import { getContext, onMount, onDestroy } from 'svelte';
	import { autoUpdate, computePosition, flip, offset, shift } from '@floating-ui/dom';
	import type { i18n as I18n } from 'i18next';
	import type { Writable } from 'svelte/store';
	import type { PDFDocumentLoadingTask, PDFDocumentProxy } from 'pdfjs-dist';
	import type { PDFViewer as PdfViewer, EventBus, PDFLinkService } from 'pdfjs-dist/web/pdf_viewer.mjs';
	import pdfWorkerUrl from 'pdfjs-dist/build/pdf.worker.mjs?url';
	import 'pdfjs-dist/web/pdf_viewer.css';
	import { PdfCMapReader, PdfFontReader, PdfWasmReader } from '$lib/utils/pdfReader/assets';
	import { TextRange } from '$lib/utils/pdfReader/hypothesis/text-range';
	import { pdfPageNumber, pdfSelectionRect, pdfSelectionAnchor, pdfHighlightAtPoint, pdfDisplayRect, type PdfSelectionRect, type PdfTextSelection, type PdfReadingProgress, type PdfViewState, type PdfHighlight } from '$lib/utils/pdfReader';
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
	export let highlights: PdfHighlight[] = [];
	export let page: number | undefined = undefined;
	export let onPageChange: ((progress: PdfReadingProgress) => void) | undefined = undefined;
	export let onTextSelection: ((selection: PdfTextSelection) => void) | undefined = undefined;
	export let onSelectionClear: (() => void) | undefined = undefined;
	export let onHighlightClick: ((highlight: PdfHighlight) => void) | undefined = undefined;
	export let selectedHighlightId = '';

	const i18n = getContext<Writable<I18n>>('i18n');
	let container: HTMLDivElement;
	let canvasHost: HTMLDivElement;
	let readerRoot: HTMLDivElement;
	let textSelection: PdfTextSelection | null = null;
	let selectionRange: Range | null = null;
	let selectionPoint: { x: number; y: number } | undefined;
	let activeHighlight: PdfHighlight | null = null;
	let highlightAnchor: HTMLElement | null = null;
	let focusHighlightActions = false;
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
	let requestedPage: number | undefined;
	let resize: ResizeObserver | null = null;
	let resizeFrame = 0;
	let lastProgress = '';
	let restoringView = false;
	let viewWidth = 0;
	let lastLocation: { pageNumber: number; left: number; top: number } | null = null;
	let layoutOnly = false;
	const resumeProgress = () => { layoutOnly = false; };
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
	const closeActions = () => {
		clearSelection();
		activeHighlight = null;
		highlightAnchor = null;
		focusHighlightActions = false;
	};
	/** Keep the action slot outside document flow and inside the visible reading area. */
	const floatingActions = (node: HTMLElement, _state: unknown) => {
		let disposed = false;
		const getAnchor = () => {
			const viewport = container.getBoundingClientRect();
			const rects = selectionRange ? Array.from(selectionRange.getClientRects())
				: highlightAnchor?.isConnected ? [highlightAnchor.getBoundingClientRect()] : [];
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
	};
	const jump = (number: number) => {
		resumeProgress();
		if (viewer && pageCount) viewer.currentPageNumber = pdfPageNumber(number, pageCount);
	};
	export const resetView = () => {
		if (viewer) { viewer.currentScaleValue = 'page-width'; fitScale = viewer.currentScale; }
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
		clearSelection();
		selectionPoint = undefined;
		activeHighlight = highlight;
		highlightAnchor = anchor;
		focusHighlightActions = keyboard;
		onHighlightClick?.(highlight);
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
			for (const highlight of highlights) for (const sourceRect of highlight.rects) {
				const rect = pdfDisplayRect(sourceRect, rotation);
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
	};
	const readSelection = (point?: { x: number; y: number }) => {
		if ((!onTextSelection && !$$slots.selectionActions) || !pdf) return false;
		const selection = window.getSelection();
		if (!selection?.rangeCount || selection.isCollapsed || !selection.toString().trim()) { clearSelection(); return false; }
		let range = selection.getRangeAt(0);
		if (!canvasHost.contains(range.startContainer) || !canvasHost.contains(range.endContainer)) { clearSelection(); return false; }
		try { range = TextRange.trimmedRange(range); } catch { return false; }
		const selectedRects = Array.from(new Map(Array.from(range.getClientRects(),
			(rect) => [`${rect.left}:${rect.top}:${rect.right}:${rect.bottom}`, rect] as const)).values());
		const rects = Array.from(canvasHost.querySelectorAll<HTMLElement>('.page')).flatMap((node) => {
			if (!range.intersectsNode(node)) return [];
			const number = Number(node.dataset.pageNumber);
			const bounds = node.getBoundingClientRect();
			return selectedRects.map(rect => pdfSelectionRect(number, rect, bounds)).filter(rect => rect !== null);
		});
		if (!rects.length) return false;
		activeHighlight = null;
		highlightAnchor = null;
		selectionRange = range.cloneRange();
		selectionPoint = point;
		textSelection = { documentId, page: rects[0].page, text: range.toString(), rects };
		onTextSelection?.(textSelection);
		return true;
	};
	const onPointerUp = (event: PointerEvent) => {
		const point = { x: event.clientX, y: event.clientY };
		const dragged = pointerStart && Math.hypot(point.x - pointerStart.x, point.y - pointerStart.y) > 4;
		pointerStart = null;
		// The browser finishes touch/native selection after pointerup.
		clearTimeout(selectionTimer);
		selectionTimer = setTimeout(() => {
			if (readSelection(point) || dragged) return;
			activeHighlight = null;
			const pageNode = event.target instanceof Element ? event.target.closest<HTMLElement>('.page') : null;
			if (!pageNode || (!onHighlightClick && !$$slots.highlightActions)) return;
			const bounds = pageNode.getBoundingClientRect();
			const number = Number(pageNode.dataset.pageNumber);
			const highlight = pdfHighlightAtPoint(highlights, number,
				(point.x - bounds.left) / bounds.width, (point.y - bounds.top) / bounds.height,
				viewer?.getPageView(number - 1)?.viewport.rotation ?? 0);
			if (!highlight) return;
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
		const previous = task;
		task = null;
		try { await previous?.destroy(); } catch { /* A superseded loading worker may already be destroyed. */ }
	};

	const load = async () => {
		const current = ++generation;
		const source = { url, data, documentId, page: page ?? initialPage, view: initialView };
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
		if (!source.url && !source.data) { loading = false; return; }
		try {
			const engine = await import('pdfjs-dist');
			const library = await import('pdfjs-dist/web/pdf_viewer.mjs');
			if (current !== generation) return;
			engine.GlobalWorkerOptions.workerSrc = pdfWorkerUrl;
			lifetime = new AbortController();
			const bus = new library.EventBus();
			eventBus = bus;
			const linkService = new library.PDFLinkService({ eventBus: bus, externalLinkTarget: 2, externalLinkRel: 'noopener noreferrer' });
			links = linkService;
			const find = new library.PDFFindController({ eventBus: bus, linkService });
			const viewerOptions = {
				container, viewer: canvasHost, eventBus: bus, linkService, findController: find,
				textLayerMode: 1, annotationMode: 1, maxCanvasPixels: 16_777_216,
				removePageBorders: true, abortSignal: lifetime.signal
			};
			const nextViewer = new library.PDFViewer(viewerOptions);
			viewer = nextViewer;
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
					if (current === generation) { viewWidth = container.clientWidth; restoringView = false; nextViewer.update(); }
				}
			});
			bus.on('pagerendered', renderHighlights);
			bus.on('pagechanging', ({ pageNumber }: { pageNumber: number }) => {
				if (current !== generation) return;
				activePage = pageNumber;
				pageInput = pageNumber;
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
		}
	};

	$: if (mounted && (url !== previousUrl || data !== previousData || documentId !== previousId)) {
		previousUrl = url;
		previousData = data;
		previousId = documentId;
		void load();
	}
	$: if (mounted && highlights && selectedHighlightId !== undefined) renderHighlights();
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
			});
		});
		resize.observe(container);
		return () => {
			document.removeEventListener('selectionchange', onSelectionChange);
			document.removeEventListener('pointerdown', onOutsidePointerDown);
			document.removeEventListener('pointerup', onOutsidePointerUp);
		};
	});
	onDestroy(() => {
		generation++;
		resize?.disconnect();
		cancelAnimationFrame(resizeFrame);
		void dispose();
	});
</script>

<!-- svelte-ignore a11y-no-static-element-interactions -->
<div class="pdf-reader relative flex flex-col overflow-hidden {className}" bind:this={readerRoot} data-pdf-document={documentId} on:pointerdown={resumeProgress} on:keydown={(event) => { resumeProgress(); if (event.key === 'Escape') closeActions(); }} on:wheel|passive={resumeProgress} on:touchstart|passive={resumeProgress}>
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
			<div class="pdf-scrollport" bind:this={container} on:pointerdown={(event) => { pointerStart = { x: event.clientX, y: event.clientY }; closeActions(); }} on:pointerup={onPointerUp} on:pointercancel={() => { pointerStart = null; }} on:keyup={(event) => { if (event.key !== 'Escape') readSelection(); }}>
				<div class="pdfViewer" bind:this={canvasHost}></div>
			</div>
			{#if textSelection && $$slots.selectionActions}
				<!-- Keep a mouse click on an action from collapsing the native selection. -->
				<!-- svelte-ignore a11y-no-static-element-interactions -->
				<div class="pdf-context-actions" data-pdf-selection-actions role="toolbar" tabindex="-1" aria-label={$i18n.t('Selected text')} use:floatingActions={textSelection} on:mousedown|preventDefault>
					<slot name="selectionActions" selection={textSelection} />
				</div>
			{:else if activeHighlight && $$slots.highlightActions}
				<div class="pdf-context-actions" data-pdf-highlight-actions role="toolbar" tabindex="-1" aria-label={$i18n.t('Highlight')} use:floatingActions={activeHighlight}>
					<slot name="highlightActions" highlight={activeHighlight} />
				</div>
			{/if}
			{#if loading}<div class="pdf-status" role="status"><Spinner className="size-5" /></div>
			{:else if error}<div class="pdf-status" role="alert"><span>{error}</span><button class="rounded-lg px-3 py-1.5 text-sm hover:bg-gray-100 dark:hover:bg-gray-800" on:click={load}>{$i18n.t('Retry')}</button></div>{/if}
		</div>
	</div>
</div>

<style>
	.pdf-reader { color: var(--color-gray-600, #4b5563); background: rgb(243 244 246 / 0.6); }
	.pdf-toolbar, .pdf-search { display: flex; flex: none; align-items: center; gap: 2px; min-height: 36px; padding: 3px 6px; border-bottom: 1px solid rgb(229 231 235 / 0.8); background: rgb(255 255 255 / 0.94); }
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
	.pdf-scrollport :global([data-library-highlights]) { position: absolute; inset: 0; pointer-events: none; z-index: 4; }
	.pdf-scrollport :global([data-library-highlights] > *) { position: absolute; padding: 0; border: 0; border-radius: 2px; background: #facc15; opacity: 0.3; mix-blend-mode: multiply; pointer-events: none; }
	.pdf-scrollport :global([data-library-highlights] [data-selected='true']), .pdf-scrollport :global([data-library-highlights] button:focus-visible) { outline: 2px solid #b45309; outline-offset: 1px; opacity: 0.5; }
	.pdf-scrollport :global([data-library-highlights] [data-color='green']) { background: #4ade80; }
	.pdf-scrollport :global([data-library-highlights] [data-color='blue']) { background: #60a5fa; }
	.pdf-scrollport :global([data-library-highlights] [data-color='pink']) { background: #f472b6; }
	.pdf-scrollport :global([data-library-highlights] [data-color='purple']) { background: #c084fc; }
	.pdf-status { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center; gap: 8px; background: inherit; font-size: 13px; }
	.pdf-context-actions { position: absolute; z-index: 20; display: flex; align-items: center; flex-wrap: wrap; gap: 3px; max-width: calc(100% - 16px); padding: 4px; border: 1px solid rgb(229 231 235); border-radius: 10px; background: rgb(255 255 255 / 0.98); color: rgb(55 65 81); box-shadow: 0 4px 18px rgb(0 0 0 / 0.16); visibility: hidden; }
	:global(.dark) .pdf-context-actions { background: rgb(32 32 35 / 0.98); color: rgb(229 231 235); border-color: rgb(75 85 99); }
	:global(.dark) .pdf-reader { color: rgb(156 163 175); background: rgb(24 24 27); }
	:global(.dark) .pdf-toolbar, :global(.dark) .pdf-search, :global(.dark) .pdf-outline { background: rgb(32 32 35 / 0.96); border-color: rgb(75 85 99 / 0.6); }
	:global(.dark) .pdf-action:hover:not(:disabled), :global(.dark) .pdf-action.active, :global(.dark) .pdf-scale:hover:not(:disabled), :global(.dark) .pdf-outline button:hover { background: rgb(55 65 81); color: rgb(229 231 235); }
	:global(.dark) .pdf-divider { background: rgb(75 85 99); }
</style>
