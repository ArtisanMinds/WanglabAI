<script lang="ts">
	import { getContext, onMount, onDestroy } from 'svelte';
	import pdfWorkerUrl from 'pdfjs-dist/build/pdf.worker.mjs?url';
	import type { PDFDocumentProxy } from 'pdfjs-dist/types/src/display/api';
	import panzoom, { type PanZoom } from 'panzoom';
	import Spinner from './Spinner.svelte';
	import Tooltip from './Tooltip.svelte';
	import ChevronLeft from '$lib/components/icons/ChevronLeft.svelte';
	import ChevronRight from '$lib/components/icons/ChevronRight.svelte';
	import Minus from '$lib/components/icons/Minus.svelte';
	import Plus from '$lib/components/icons/Plus.svelte';
	import Reset from '$lib/components/icons/Reset.svelte';

	export let url: string | null = null;
	export let data: ArrayBuffer | Uint8Array | null = null;
	export let className = 'w-full h-[70vh]';
	const i18n = getContext('i18n');

	let outerContainer: HTMLDivElement;
	let sceneElement: HTMLDivElement;
	let loading = true;
	let error = '';
	let pdfDoc: PDFDocumentProxy | null = null;
	let pzInstance: PanZoom | null = null;
	let zoomLevel = 1;
	let rerenderTimer: ReturnType<typeof setTimeout> | null = null;
	type PageView = { canvas: HTMLCanvasElement; rendered: string };
	let pages: PageView[] = [];
	const nearby = new Set<number>();
	let pageObserver: IntersectionObserver | null = null;
	let renderRevision = 0;
	let renderController: AbortController | null = null;
	let renderingView: PageView | null = null;
	let rendering = false;
	let renderFrame: number | null = null;
	let observedWidth = 0;
	const MAX_CANVAS_PIXELS = 16_777_216;

	const cancelRender = () => {
		renderRevision++;
		renderController?.abort();
	};
	const queueRender = () => {
		if (renderFrame !== null) return;
		renderFrame = requestAnimationFrame(() => {
			renderFrame = null;
			void renderNearbyPages();
		});
	};
	let pageCount = 0;
	let activePage = 1;
	let loadGeneration = 0;
	let loadRequest: AbortController | null = null;
	let resizeObserver: ResizeObserver | null = null;
	let mounted = false;
	let previousUrl: string | null = null;
	let previousData: ArrayBuffer | Uint8Array | null = null;

	const disposeDocument = async (document: PDFDocumentProxy | null) => {
		if (!document) return;
		try {
			await document.destroy();
		} catch {
			// PDF.js can reject destroy while a page is already being torn down.
			// The generation guard below still prevents stale pixels from landing.
		}
	};

	const initPanzoom = () => {
		if (pzInstance) {
			pzInstance.dispose();
		}
		if (sceneElement) {
			pzInstance = panzoom(sceneElement, {
				bounds: true,
				boundsPadding: 0.1,
				zoomSpeed: 0.065,
				maxZoom: 3,
				minZoom: 0.5,
				beforeWheel: (e) => {
					// Only zoom on pinch (ctrlKey / metaKey); let normal scroll pass through
					if (!e.ctrlKey && !e.metaKey) {
						return true; // returning true cancels the panzoom wheel handling
					}
					return false;
				},
				beforeMouseDown: () => {
					// Only allow drag-to-pan when zoomed in (not at default scale)
					const transform = pzInstance?.getTransform();
					if (transform && Math.abs(transform.scale - 1) < 0.01) {
						return true; // cancel panzoom mouse handling at 1x — allow text selection / normal interaction
					}
					return false;
				}
			});
			pzInstance.on('zoom', () => {
				zoomLevel = pzInstance?.getTransform()?.scale ?? 1;
				cancelRender();
				// Debounced re-render at new resolution so text stays crisp
				if (rerenderTimer) clearTimeout(rerenderTimer);
				rerenderTimer = setTimeout(() => {
					rerenderTimer = null;
					queueRender();
				}, 300);
			});
		}
	};

	const zoomIn = () => {
		if (!pzInstance || !outerContainer) return;
		const cx = outerContainer.clientWidth / 2;
		const cy = outerContainer.clientHeight / 2;
		const current = pzInstance.getTransform().scale;
		if (current >= 3) return;
		pzInstance.zoomTo(cx, cy, Math.min(1.25, 3 / current)); // +25%, capped at 300%
		zoomLevel = pzInstance.getTransform().scale;
	};

	const zoomOut = () => {
		if (!pzInstance || !outerContainer) return;
		const cx = outerContainer.clientWidth / 2;
		const cy = outerContainer.clientHeight / 2;
		const current = pzInstance.getTransform().scale;
		if (current <= 0.5) return;
		pzInstance.zoomTo(cx, cy, Math.max(0.8, 0.5 / current)); // -20%, capped at 50%
		zoomLevel = pzInstance.getTransform().scale;
	};

	const scrollToPage = (pageNumber: number) => {
		const target = Math.min(pageCount, Math.max(1, Math.round(pageNumber)));
		const canvas = sceneElement?.querySelector<HTMLCanvasElement>(`canvas[data-page="${target}"]`);
		if (!canvas || !outerContainer) return;
		outerContainer.scrollTo({ top: Math.max(0, canvas.offsetTop - 12), behavior: 'smooth' });
		activePage = target;
	};

	const previousPage = () => scrollToPage(activePage - 1);
	const nextPage = () => scrollToPage(activePage + 1);

	const updateActivePage = () => {
		if (!outerContainer || !sceneElement || pageCount === 0) return;
		const viewport = outerContainer.getBoundingClientRect();
		let closest = activePage;
		let distance = Number.POSITIVE_INFINITY;
		for (const number of nearby) {
			const canvas = pages[number - 1]?.canvas;
			if (!canvas) continue;
			const rect = canvas.getBoundingClientRect();
			const nextDistance = Math.abs(rect.top - viewport.top - 12);
			if (nextDistance < distance) {
				distance = nextDistance;
				closest = number;
			}
		}
		activePage = closest;
	};

	export const resetView = () => {
		if (pzInstance) {
			pzInstance.moveTo(0, 0);
			pzInstance.zoomAbs(0, 0, 1);
			zoomLevel = 1;
			if (rerenderTimer) clearTimeout(rerenderTimer);
			rerenderTimer = null;
			cancelRender();
			queueRender();
		}
	};

	// Preserve page geometry while only rasterizing the viewport and near pages.
	// The native sidebar uses the same observer/lookahead and 16 MP budget.
	const renderNearbyPages = async () => {
		if (rendering || rerenderTimer !== null || !pdfDoc || nearby.size === 0) return;
		rendering = true;
		const document = pdfDoc;
		const generation = loadGeneration;
		let interrupted = false;
		try {
			while (generation === loadGeneration && document === pdfDoc) {
				const width = Math.max(1, outerContainer.clientWidth);
				const zoom = zoomLevel;
				const dpr = window.devicePixelRatio || 1;
				const key = `${width}:${zoom}:${dpr}`;
				const bounds = outerContainer.getBoundingClientRect();
				const candidates = [...nearby].filter(number => pages[number - 1]?.rendered !== key);
				const distance = (number: number) => {
					const rect = pages[number - 1].canvas.getBoundingClientRect();
					if (rect.bottom > bounds.top && rect.top < bounds.bottom) return -1;
					return Math.max(bounds.top - rect.bottom, rect.top - bounds.bottom, 0);
				};
				candidates.sort((a, b) => distance(a) - distance(b));
				const number = candidates[0];
				if (number === undefined) break;
				const view = pages[number - 1];
				const revision = renderRevision;
				const controller = new AbortController();
				renderController = controller;
				renderingView = view;
				let page: Awaited<ReturnType<PDFDocumentProxy['getPage']>> | undefined;
				try {
					page = await document.getPage(number);
					controller.signal.throwIfAborted();
					if (generation !== loadGeneration || !nearby.has(number)) continue;
					const original = page.getViewport({ scale: 1 });
					const aspect = original.width / original.height;
					view.canvas.style.aspectRatio = String(aspect);
					const ratio = Math.min(zoom * dpr, Math.sqrt(MAX_CANVAS_PIXELS / (width * width / aspect)));
					const viewport = page.getViewport({ scale: width / original.width * ratio });
					// Resizing a canvas clears its bitmap. Clear the cache marker before
					// starting so an aborted render cannot leave a blank canvas marked as
					// complete when a later zoom/resize returns to this key.
					view.rendered = '';
					view.canvas.width = Math.max(1, Math.floor(viewport.width));
					view.canvas.height = Math.max(1, Math.floor(viewport.height));
					const context = view.canvas.getContext('2d');
					if (!context) throw new Error('PDF canvas has no 2D context');
					const task = page.render({ canvas: view.canvas, canvasContext: context, viewport });
					const cancel = () => task.cancel();
					controller.signal.addEventListener('abort', cancel, { once: true });
					try { await task.promise; } finally { controller.signal.removeEventListener('abort', cancel); }
					controller.signal.throwIfAborted();
					view.rendered = key;
				} catch {
					if (!controller.signal.aborted && generation === loadGeneration) {
						view.rendered = key; // Do not spin on a malformed page.
						error = $i18n.t('Failed to load file');
					}
				} finally {
					page?.cleanup();
					if (generation !== loadGeneration || !nearby.has(number)) {
						view.canvas.width = view.canvas.height = 0;
						view.rendered = '';
					}
					if (renderController === controller) renderController = null;
					if (renderingView === view) renderingView = null;
				}
				if (revision !== renderRevision) { interrupted = true; break; }
			}
		} finally {
			rendering = false;
			if (pdfDoc && (interrupted || generation !== loadGeneration)) queueRender();
		}
	};

	const preparePages = async (generation: number) => {
		const document = pdfDoc;
		if (!document || !sceneElement) return;
		const first = await document.getPage(1);
		const viewport = first.getViewport({ scale: 1 });
		first.cleanup();
		if (generation !== loadGeneration) return;
		pageCount = document.numPages;
		activePage = 1;
		const fragment = window.document.createDocumentFragment();
		pages = Array.from({ length: pageCount }, (_, index) => {
			const canvas = window.document.createElement('canvas');
			canvas.dataset.page = String(index + 1);
			canvas.width = canvas.height = 0;
			canvas.style.cssText = `display:block;width:100%;height:auto;aspect-ratio:${viewport.width / viewport.height};margin-top:${index ? 4 : 0}px`;
			fragment.appendChild(canvas);
			return { canvas, rendered: '' };
		});
		sceneElement.appendChild(fragment);
		pageObserver = new IntersectionObserver(entries => {
			if (generation !== loadGeneration) return;
			cancelRender();
			for (const entry of entries) {
				const canvas = entry.target as HTMLCanvasElement;
				const number = Number(canvas.dataset.page);
				if (entry.isIntersecting) nearby.add(number);
				else {
					nearby.delete(number);
					// The active PDF.js task releases this bitmap after cancellation.
					if (renderingView?.canvas !== canvas) canvas.width = canvas.height = 0;
					pages[number - 1].rendered = '';
				}
			}
			queueRender();
			updateActivePage();
		}, { root: outerContainer, rootMargin: '100% 0px' });
		for (const { canvas } of pages) pageObserver.observe(canvas);
		nearby.add(1);
		zoomLevel = 1;
		initPanzoom();
		queueRender();
	};

	const loadPdf = async () => {
		const request = ++loadGeneration;
		cancelRender();
		pageObserver?.disconnect();
		nearby.clear();
		pages = [];
		if (rerenderTimer) clearTimeout(rerenderTimer);
		rerenderTimer = null;
		loadRequest?.abort();
		const controller = new AbortController();
		loadRequest = controller;
		const sourceUrl = url;
		const sourceData = data;
		loading = true;
		error = '';
		pageCount = 0;
		activePage = 1;
		pzInstance?.dispose();
		pzInstance = null;
		if (sceneElement) sceneElement.innerHTML = '';
		const oldDocument = pdfDoc;
		pdfDoc = null;
		await disposeDocument(oldDocument);
		if (controller.signal.aborted) return;

		if (!sourceUrl && !sourceData) {
			loading = false;
			return;
		}

		try {
			const pdfjs = await import('pdfjs-dist');
			controller.signal.throwIfAborted();
			pdfjs.GlobalWorkerOptions.workerSrc = pdfWorkerUrl;

			let pdfData: ArrayBuffer | Uint8Array;
			if (sourceData) {
				pdfData = sourceData;
			} else {
				// Fetch with credentials so auth cookies are sent
				const res = await fetch(sourceUrl!, { credentials: 'include', signal: controller.signal });
				if (!res.ok) throw new Error(`HTTP ${res.status}`);
				pdfData = await res.arrayBuffer();
			}
			controller.signal.throwIfAborted();
			const task = pdfjs.getDocument({ data: pdfData });
			const cancel = () => { void task.destroy().catch(() => {}); };
			controller.signal.addEventListener('abort', cancel, { once: true });
			let nextDoc: PDFDocumentProxy;
			try {
				nextDoc = await task.promise;
			} finally {
				controller.signal.removeEventListener('abort', cancel);
			}
			if (request !== loadGeneration) {
				await disposeDocument(nextDoc);
				return;
			}
			pdfDoc = nextDoc;
			await preparePages(request);
		} catch {
			if (request !== loadGeneration) return;
			console.error('PDF render error');
			error = $i18n.t('Failed to load file');
		} finally {
			if (request === loadGeneration) loading = false;
		}
	};

	// Project files can switch without remounting the preview component. Track
	// the source identity so a new URL/blob always gets a fresh PDF document.
	$: if (mounted && (url !== previousUrl || data !== previousData)) {
		previousUrl = url;
		previousData = data;
		void loadPdf();
	}

	onMount(() => {
		mounted = true;
		previousUrl = url;
		previousData = data;
		void loadPdf();
		resizeObserver = new ResizeObserver(() => {
			if (!pdfDoc || loading || outerContainer.clientWidth === observedWidth) return;
			observedWidth = outerContainer.clientWidth;
			cancelRender();
			if (rerenderTimer) clearTimeout(rerenderTimer);
			rerenderTimer = setTimeout(() => { rerenderTimer = null; queueRender(); }, 120);
		});
		if (outerContainer) resizeObserver.observe(outerContainer);
	});

	onDestroy(() => {
		loadGeneration += 1;
		cancelRender();
		pageObserver?.disconnect();
		nearby.clear();
		if (renderFrame !== null) cancelAnimationFrame(renderFrame);
		loadRequest?.abort();
		if (rerenderTimer) clearTimeout(rerenderTimer);
		resizeObserver?.disconnect();
		pzInstance?.dispose();
		const document = pdfDoc;
		pdfDoc = null;
		void disposeDocument(document);
	});
</script>

<div class="relative {className}">
	{#if loading}
		<div class="absolute inset-0 flex items-center justify-center">
			<Spinner className="size-5" />
		</div>
	{:else if error}
		<div class="absolute inset-0 flex items-center justify-center text-sm text-red-500">
			{error}
		</div>
	{/if}

	<div class="overflow-y-auto h-full" bind:this={outerContainer} on:scroll={updateActivePage}>
		<div bind:this={sceneElement} class="w-full"></div>
	</div>

	{#if !loading && !error && pdfDoc}
		<div
			class="pdf-dock absolute bottom-3 left-1/2 z-10 flex -translate-x-1/2 items-center gap-0.5 rounded-xl border px-1 py-0.5 shadow-lg backdrop-blur-sm"
			role="toolbar"
			aria-label="PDF controls"
		>
			<Tooltip content="Previous page">
				<button
					class="pdf-action"
					on:click={previousPage}
					disabled={activePage <= 1}
					aria-label="Previous page"
				>
					<ChevronLeft className="size-3.5" />
				</button>
			</Tooltip>
			<span class="pdf-page" aria-live="polite">{activePage} / {pageCount}</span>
			<Tooltip content="Next page">
				<button
					class="pdf-action"
					on:click={nextPage}
					disabled={activePage >= pageCount}
					aria-label="Next page"
				>
					<ChevronRight className="size-3.5" />
				</button>
			</Tooltip>
			<span class="pdf-divider" aria-hidden="true"></span>
			<Tooltip content="Zoom out">
				<button
					class="pdf-action"
					on:click={zoomOut}
					disabled={zoomLevel <= 0.5}
					aria-label="Zoom out"
				>
					<Minus className="size-3.5" />
				</button>
			</Tooltip>
			<button class="pdf-page pdf-zoom" on:click={resetView} aria-label="Reset zoom">
				{Math.round(zoomLevel * 100)}%
			</button>
			<Tooltip content="Zoom in">
				<button class="pdf-action" on:click={zoomIn} disabled={zoomLevel >= 3} aria-label="Zoom in">
					<Plus className="size-3.5" />
				</button>
			</Tooltip>
			<Tooltip content="Reset view">
				<button class="pdf-action" on:click={resetView} aria-label="Reset view">
					<Reset className="size-3.5" />
				</button>
			</Tooltip>
		</div>
	{/if}
</div>

<style>
	.pdf-dock {
		border-color: rgb(229 231 235 / 0.85);
		background: rgb(255 255 255 / 0.94);
		color: rgb(107 114 128);
	}

	.pdf-action,
	.pdf-zoom {
		display: grid;
		height: 1.75rem;
		width: 1.75rem;
		place-items: center;
		border: 0;
		border-radius: 9999px;
		background: transparent;
		color: inherit;
		font-size: 0.6875rem;
		font-variant-numeric: tabular-nums;
	}

	.pdf-action:hover:not(:disabled),
	.pdf-zoom:hover {
		background: rgb(243 244 246);
		color: rgb(31 41 55);
	}

	.pdf-action:disabled {
		cursor: default;
		opacity: 0.35;
	}

	.pdf-page {
		min-width: 2.75rem;
		text-align: center;
	}

	.pdf-divider {
		height: 1rem;
		width: 1px;
		margin: 0 0.125rem;
		background: rgb(229 231 235);
	}

	:global(.dark) .pdf-dock {
		border-color: rgb(75 85 99 / 0.8);
		background: rgb(32 32 35 / 0.94);
		color: rgb(156 163 175);
	}

	:global(.dark) .pdf-action:hover:not(:disabled),
	:global(.dark) .pdf-zoom:hover {
		background: rgb(55 65 81);
		color: rgb(229 231 235);
	}

	:global(.dark) .pdf-divider {
		background: rgb(75 85 99);
	}
</style>
