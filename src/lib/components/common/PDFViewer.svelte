<script lang="ts">
	import { onMount, onDestroy } from 'svelte';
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

	let outerContainer: HTMLDivElement;
	let sceneElement: HTMLDivElement;
	let loading = true;
	let error = '';
	let pdfDoc: PDFDocumentProxy | null = null;
	let pzInstance: PanZoom | null = null;
	let zoomLevel = 1;
	let rerenderTimer: ReturnType<typeof setTimeout> | null = null;
	let lastRenderedZoom = 1;
	let pageCount = 0;
	let activePage = 1;
	let loadGeneration = 0;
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
				// Debounced re-render at new resolution so text stays crisp
				if (rerenderTimer) clearTimeout(rerenderTimer);
				rerenderTimer = setTimeout(() => {
					if (Math.abs(zoomLevel - lastRenderedZoom) > 0.05) {
						void rerenderPages(zoomLevel, loadGeneration);
					}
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
		let closest = 1;
		let distance = Number.POSITIVE_INFINITY;
		for (const canvas of sceneElement.querySelectorAll<HTMLCanvasElement>('canvas[data-page]')) {
			const rect = canvas.getBoundingClientRect();
			const nextDistance = Math.abs(rect.top - viewport.top - 12);
			if (nextDistance < distance) {
				distance = nextDistance;
				closest = Number(canvas.dataset.page) || closest;
			}
		}
		activePage = closest;
	};

	export const resetView = () => {
		if (pzInstance) {
			pzInstance.moveTo(0, 0);
			pzInstance.zoomAbs(0, 0, 1);
			zoomLevel = 1;
			void rerenderPages(1, loadGeneration);
		}
	};

	// Re-render existing canvases at a new zoom level (preserves panzoom transform)
	const rerenderPages = async (forZoom: number, generation = loadGeneration) => {
		if (!pdfDoc || !sceneElement) return;
		const dpr = window.devicePixelRatio || 1;
		const containerWidth = outerContainer?.clientWidth || 800;

		const canvases = sceneElement.querySelectorAll('canvas');

		for (let i = 0; i < canvases.length; i++) {
			if (generation !== loadGeneration) return;
			const page = await pdfDoc.getPage(i + 1);
			if (generation !== loadGeneration) return;
			const viewport = page.getViewport({ scale: 1 });
			const cssScale = containerWidth / viewport.width;
			const renderScale = cssScale * forZoom * dpr;
			const scaledViewport = page.getViewport({ scale: renderScale });

			const canvas = canvases[i];
			canvas.width = scaledViewport.width;
			canvas.height = scaledViewport.height;
			canvas.style.width = `${Math.round(cssScale * viewport.width)}px`;
			canvas.style.height = `${Math.round(cssScale * viewport.height)}px`;

			const ctx = canvas.getContext('2d');
			if (ctx) {
				await page.render({ canvas, canvasContext: ctx, viewport: scaledViewport }).promise;
			}
		}
		lastRenderedZoom = forZoom;
	};

	const renderAllPages = async (generation = loadGeneration) => {
		if (!pdfDoc || !sceneElement) return;

		// Clear previous canvases
		sceneElement.innerHTML = '';
		pageCount = pdfDoc.numPages;
		activePage = 1;

		const dpr = window.devicePixelRatio || 1;

		for (let i = 1; i <= pdfDoc.numPages; i++) {
			if (generation !== loadGeneration) return;
			const page = await pdfDoc.getPage(i);
			if (generation !== loadGeneration) return;
			const viewport = page.getViewport({ scale: 1 });

			// Scale to fit container width
			const containerWidth = outerContainer?.clientWidth || 800;
			const cssScale = containerWidth / viewport.width;
			const renderScale = cssScale * dpr;
			const scaledViewport = page.getViewport({ scale: renderScale });

			const canvas = document.createElement('canvas');
			canvas.dataset.page = String(i);
			canvas.width = scaledViewport.width;
			canvas.height = scaledViewport.height;
			// CSS size stays at the CSS-pixel dimensions for layout
			canvas.style.width = `${Math.round(cssScale * viewport.width)}px`;
			canvas.style.height = `${Math.round(cssScale * viewport.height)}px`;
			canvas.style.display = 'block';

			if (i > 1) {
				canvas.style.marginTop = '4px';
			}

			sceneElement.appendChild(canvas);

			const ctx = canvas.getContext('2d');
			if (ctx) {
				await page.render({
					canvas,
					canvasContext: ctx,
					viewport: scaledViewport
				}).promise;
			}
		}

		if (generation !== loadGeneration) return;
		lastRenderedZoom = 1;
		initPanzoom();
	};

	const loadPdf = async () => {
		const request = ++loadGeneration;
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

		if (!url && !data) {
			loading = false;
			return;
		}

		try {
			const pdfjs = await import('pdfjs-dist');
			pdfjs.GlobalWorkerOptions.workerSrc = pdfWorkerUrl;

			let pdfData: ArrayBuffer | Uint8Array;
			if (data) {
				pdfData = data;
			} else {
				// Fetch with credentials so auth cookies are sent
				const res = await fetch(url!, { credentials: 'include' });
				if (!res.ok) throw new Error(`HTTP ${res.status}`);
				pdfData = await res.arrayBuffer();
			}
			const nextDoc = await pdfjs.getDocument({ data: pdfData }).promise;
			if (request !== loadGeneration) {
				await disposeDocument(nextDoc);
				return;
			}
			pdfDoc = nextDoc;
			await renderAllPages(request);
		} catch {
			if (request !== loadGeneration) return;
			console.error('PDF render error');
			error = 'Failed to load PDF.';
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
			if (!pdfDoc || loading) return;
			if (rerenderTimer) clearTimeout(rerenderTimer);
			const generation = loadGeneration;
			rerenderTimer = setTimeout(() => {
				void rerenderPages(zoomLevel, generation);
			}, 120);
		});
		if (outerContainer) resizeObserver.observe(outerContainer);
	});

	onDestroy(() => {
		loadGeneration += 1;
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
