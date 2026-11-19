<script lang="ts">
	import { getContext, onMount, onDestroy } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { autoUpdate, computePosition, flip, offset, shift } from '@floating-ui/dom';
	import { materialImage, type LibraryMaterial } from '$lib/apis/library';
	import { normalizeMath } from '$lib/utils/libraryMath';
	import { confirmedMaterialRegion, materialLabel, translatedTableDisplay } from '$lib/utils/libraryMaterials';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import LibraryMaterialActions from './LibraryMaterialActions.svelte';
	export let paperId: string;
	export let item: LibraryMaterial;
	export let contentLanguage: 'original' | 'translation' = 'original';
	export let onLocate: (page: number, bbox?: number[]) => void = () => {};
	export let onSelect: (() => void) | undefined = undefined;
	export let selected = false;
	export let onAsk: (() => void) | undefined = undefined;
	export let asking = false;
	export let askDisabled = false;
	export let pageAspect = .75;
	const i18n = getContext<Writable<I18n>>('i18n');
	let root: HTMLElement;
	let image = '';
	let imageError = false;
	let imageRequest: Promise<string> | null = null;
	const controller = new AbortController();
	$: display = contentLanguage === 'translation' ? translatedTableDisplay(item) : { label: item, text: item.text, caption: item.caption };
	$: label = materialLabel(display.label, $i18n.t);
	$: content = item.kind === 'formula' ? item.text : display.text;
	$: caption = display.caption;
	$: formula = item.kind === 'formula' && !/\$|\\\(|\\\[/.test(item.text) ? `$$\n${item.text}\n$$` : item.text;
	$: imageAspect = item.bbox?.length === 4 ? (item.bbox[2] - item.bbox[0]) / (item.bbox[3] - item.bbox[1]) * pageAspect : 1.5;
	$: imageWidth = contentLanguage === 'translation' && item.kind === 'figure' && confirmed ? `${(item.bbox[2] - item.bbox[0]) * 100}%` : '100%';
	$: showImage = item.kind === 'figure' || (contentLanguage === 'original' && !item.text.trim() && ['table','algorithm'].includes(item.kind));
	$: confirmed = confirmedMaterialRegion(item, $i18n.t) !== null;
	$: imageAvailable = showImage && confirmed;
	$: selectable = confirmed && onSelect !== undefined;
	let hitTarget: HTMLElement;
	function floatAtMaterial(node: HTMLElement) {
		return { destroy: autoUpdate(hitTarget, node, () => {
			void computePosition(hitTarget, node, { strategy: 'fixed', placement: 'top', middleware: [offset(8), flip(), shift({ padding: 8 })] })
				.then(({ x, y }) => Object.assign(node.style, { left: `${x}px`, top: `${y}px`, visibility: 'visible' }));
		}) };
	}
	function selectTextMaterial(event: MouseEvent) {
		if (!selectable || window.getSelection()?.toString() || (event.target as HTMLElement)?.closest('a, button')) return;
		onSelect?.();
	}
	function renderText(text: string) {
		// Models may wrap the entire algorithm in a code fence. Show its steps directly,
		// while retaining the stored source for evidence and inline math rendering.
		const fenced = item.kind === 'algorithm' ? /^\s*(`{3,}|~{3,})[^\n]*\n([\s\S]*?)\n\1\s*$/.exec(text) : null;
		return normalizeMath(fenced ? fenced[2] : text, item.kind);
	}
	function loadImage(): Promise<string> {
		if (image) return Promise.resolve(image);
		imageRequest ??= materialImage(localStorage.token, paperId, item.index, controller.signal, [item.page_index, ...item.bbox].join(','), true).then(url => {
			if (controller.signal.aborted) { URL.revokeObjectURL(url); return ''; }
			image = url; imageError = false; return url;
		}).catch(reason => { if (!controller.signal.aborted) imageError = true; throw reason; }).finally(() => imageRequest = null);
		return imageRequest;
	}
	onMount(() => {
		if (!imageAvailable) return;
		const observer = new IntersectionObserver(entries => {
			if (entries.some(entry => entry.isIntersecting)) { observer.disconnect(); void loadImage().catch(() => {}); }
		}, { rootMargin: '400px' });
		observer.observe(root); return () => observer.disconnect();
	});
	onDestroy(() => { controller.abort(); if (image) URL.revokeObjectURL(image); });
</script>

<figure bind:this={root} class="material-card space-y-2 text-sm" data-material-region={item.region_id ?? item.id} data-content-language={contentLanguage}>
	<div class="flex items-center gap-2 text-xs">
		{#if selectable}<button type="button" class="material-action min-w-0 truncate font-medium" aria-pressed={selected} on:click={onSelect}>{label}</button>
		{:else}<span class="min-w-0 font-medium">{label}</span>{/if}
		{#if contentLanguage === 'original'}<Tooltip content={$i18n.t('Locate in original')}><button class="material-action ml-auto text-gray-500" on:click={() => onLocate(item.page_index + 1, confirmed ? item.bbox : undefined)}>{$i18n.t('Reading page {{number}}', { number: item.page_index + 1 })}</button></Tooltip>{/if}
	</div>
	{#if showImage && !imageAvailable}
		<button class="w-full rounded-lg border border-gray-200 p-5 text-left text-xs leading-6 text-gray-500 dark:border-gray-800" on:click={() => onLocate(item.page_index + 1)}>{$i18n.t('Image region unconfirmed. View the original page.')}</button>
	{:else if showImage}
		<button type="button" bind:this={hitTarget} class="material-image mx-auto flex max-h-[480px] items-center justify-center overflow-hidden rounded-lg border border-gray-100 bg-white dark:border-gray-850" class:material-selected={selected} style:width={imageWidth} style:aspect-ratio={imageAspect} aria-label={selectable ? label : $i18n.t('Locate in original')} aria-pressed={selectable ? selected : undefined} on:click={() => selectable ? onSelect?.() : onLocate(item.page_index + 1, item.bbox)}>
			{#if image}<img src={image} alt={label} class="h-full w-full object-contain" decoding="async" />
			{:else if imageError}<span class="block p-5 text-xs text-gray-500">{$i18n.t('Failed to load file')}</span>
			{:else}<div class="h-full w-full animate-pulse bg-gray-50 dark:bg-gray-850"></div>{/if}
		</button>
	{:else if content}
		<!-- The heading button provides keyboard access while the body supports native selection. -->
		<!-- svelte-ignore a11y-click-events-have-key-events a11y-no-static-element-interactions -->
		<div bind:this={hitTarget} class="material-text overflow-x-auto rounded-lg bg-gray-50 p-3 dark:bg-gray-850" class:algorithm={item.kind === 'algorithm'} class:material-selectable={selectable} class:material-selected={selected} on:click={selectTextMaterial}>
			{#await import('$lib/components/chat/Messages/Markdown.svelte')}<p class="whitespace-pre-wrap">{content}</p>{:then module}<svelte:component this={module.default} content={renderText(item.kind === 'formula' ? formula : content)} preview={true} />{/await}
		</div>
		{#if item.kind === 'formula'}<details class="text-xs text-gray-500"><summary class="cursor-pointer">{$i18n.t('LaTeX')}</summary><pre class="mt-2 overflow-x-auto whitespace-pre-wrap rounded-lg bg-gray-50 p-3 dark:bg-gray-850"><code>{item.text}</code></pre></details>{/if}
	{/if}
	{#if selected && onAsk && hitTarget}
		<div class="material-toolbar" role="toolbar" tabindex="-1" aria-label={label} use:floatAtMaterial>
			<LibraryMaterialActions {label} page={item.page_index + 1} busy={asking} disabled={askDisabled} {onAsk} />
		</div>
	{/if}
	{#if caption}
		<figcaption class="space-y-2">
			<div class="leading-6">{#await import('$lib/components/chat/Messages/Markdown.svelte')}<p>{caption}</p>{:then module}<svelte:component this={module.default} content={normalizeMath(caption)} preview={true} />{/await}</div>
		</figcaption>
	{/if}
</figure>

<style>
	.material-action { display: inline-flex; align-items: center; gap: 5px; padding: 4px 6px; border-radius: 7px; white-space: nowrap; }
	.material-action:hover:not(:disabled) { background: rgb(128 128 128 / .12); }
	.material-action:disabled { opacity: .4; }
	.material-action:focus-visible { outline: 2px solid #6b7280; outline-offset: 2px; }
	.material-selectable { cursor: pointer; }
	.material-selected { outline: 2px solid rgb(96 165 250 / .75); outline-offset: 2px; }
	.material-toolbar { position: fixed; z-index: 20; max-width: calc(100vw - 16px); visibility: hidden; padding: 4px; border: 1px solid rgb(128 128 128 / .2); border-radius: 10px; background: rgb(255 255 255 / .94); box-shadow: 0 4px 18px #0002; }
	:global(.dark) .material-toolbar { background: rgb(32 32 35 / .94); }
	.material-text :global(table) { display: block; max-width: 100%; overflow-x: auto; }
	.algorithm :global(p) { white-space: pre-wrap; }
</style>
