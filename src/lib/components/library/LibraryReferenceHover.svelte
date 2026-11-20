<script context="module" lang="ts">
	import { getReferenceAbstracts, type LibraryReference } from '$lib/apis/library';
	const LOOKUP_TIMEOUT = 25_000;
	const abstractCache = new Map<string, { until: number; promise: ReturnType<typeof getReferenceAbstracts> }>();
	let cacheOwner = '';
	function cachedAbstracts(token: string, paperId: string, entries: LibraryReference[]) {
		if (cacheOwner !== token) { abstractCache.clear(); cacheOwner = token; }
		const indices = entries.map(item => item.index!);
		const key = JSON.stringify([paperId, entries.map(item => [item.index, item.doi || item.title || item.text])]);
		const now = Date.now();
		const cached = abstractCache.get(key);
		if (cached && cached.until > now) return cached.promise;
		const entry = { until: now + 12_000, promise: getReferenceAbstracts(token, paperId, indices, AbortSignal.timeout(12_000)) };
		const discard = () => { if (abstractCache.get(key) === entry) abstractCache.delete(key); };
		entry.promise.then(result => {
			if (result.retry_after) discard();
			else entry.until = Date.now() + (result.items.length === entries.length && result.items.every(item => item.abstract) ? 3_600_000 : 30_000);
		}, discard);
		abstractCache.set(key, entry);
		if (abstractCache.size > 256) abstractCache.delete(abstractCache.keys().next().value!);
		return entry.promise;
	}
</script>

<script lang="ts">
	import { getContext, onMount, tick } from 'svelte';
	import { v4 as uuidv4 } from 'uuid';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { cleanLibraryDoi } from '$lib/utils/library';
	import { normalizeMath } from '$lib/utils/libraryMath';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	export let anchor: HTMLElement;
	export let paperId = '';
	export let rect: DOMRect;
	export let items: LibraryReference[] = [];
	export let missing: number[] = [];
	export let onClose: () => void = () => {};
	const i18n = getContext<Writable<I18n>>('i18n');
	// Public indexes an abstract can come from; proper names, not translated.
	const abstractSources: Record<string, string> = { crossref: 'Crossref', openalex: 'OpenAlex', semanticscholar: 'Semantic Scholar', arxiv: 'arXiv', pubmed: 'PubMed', europe_pmc: 'Europe PMC', aps: 'APS' };
	const cardId = `library-reference-${uuidv4()}`;
	let closeTimer: ReturnType<typeof setTimeout>;
	let loadingIndices = new Set<number>();
	let expanded = new Set<number>();
	let clipped = new Set<number>();
	let updatePlacement: (() => void) | undefined;
	function measureAbstract(node: HTMLElement, index: number) {
		const measure = () => {
			if (expanded.has(index)) return;
			const overflows = node.scrollHeight > node.clientHeight + 1;
			if (overflows === clipped.has(index)) return;
			const next = new Set(clipped);
			if (overflows) next.add(index); else next.delete(index);
			clipped = next;
		};
		const resize = new ResizeObserver(measure);
		const content = new MutationObserver(measure);
		resize.observe(node);
		content.observe(node, { childList: true, subtree: true, characterData: true });
		return { destroy() { resize.disconnect(); content.disconnect(); } };
	}
	async function toggleAbstract(index: number) {
		const next = new Set(expanded);
		if (next.has(index)) next.delete(index); else next.add(index);
		expanded = next;
		await tick();
		updatePlacement?.();
	}
	const hostname = (url: string) => { try { return new URL(url).hostname.replace(/^www\./, ''); } catch { return url; } };
	const keepOpen = () => clearTimeout(closeTimer);
	const closeSoon = () => { clearTimeout(closeTimer); closeTimer = setTimeout(onClose, 180); };
	onMount(() => {
		let stopped = false, pollTimer: ReturnType<typeof setTimeout> | undefined;
		const pending = paperId ? items.filter(item => !item.abstract && Number.isInteger(item.index)) : [];
		const stop = () => { stopped = true; clearTimeout(pollTimer); loadingIndices = new Set(); };
		const deadline = pending.length ? setTimeout(stop, LOOKUP_TIMEOUT) : undefined;
		const load = async (batch: LibraryReference[]) => {
			let remaining: LibraryReference[] = [], wait = 0;
			try {
				const result = await cachedAbstracts(localStorage.token, paperId, batch);
				if (stopped) return;
				const found = new Map(result.items.map(item => [item.index, item]));
				items = items.map(item => found.get(item.index) ?? item);
				if (result.retry_after && result.retry_after > 0) {
					remaining = batch.filter(item => {
						const updated = found.get(item.index);
						return updated && !updated.abstract && updated.abstract_pending;
					});
					wait = result.retry_after * 1000 + 50;
				}
			} catch { if (stopped) return; }
			loadingIndices = new Set([...remaining, ...pending].map(item => item.index!));
			if (remaining.length) pollTimer = setTimeout(() => void load(remaining), wait);
			else if (pending.length) void load(pending.splice(0, 8));
			else clearTimeout(deadline);
		};
		if (pending.length) {
			loadingIndices = new Set(pending.map(item => item.index!));
			pollTimer = setTimeout(() => void load(pending.splice(0, 8)), 220);
		}
		anchor.addEventListener('pointerleave', closeSoon); anchor.addEventListener('pointerenter', keepOpen);
		return () => { stop(); clearTimeout(closeTimer); clearTimeout(deadline); anchor.removeEventListener('pointerleave', closeSoon); anchor.removeEventListener('pointerenter', keepOpen); };
	});
</script>

<svelte:window on:keydown={event => { if (event.key === 'Escape') onClose(); }} on:resize={onClose} on:pointermove={event => { if (event.target instanceof Element && event.target.closest('[data-library-reference-card]')) keepOpen(); else if (event.clientX >= rect.left - 3 && event.clientX <= rect.right + 3 && event.clientY >= rect.top - 3 && event.clientY <= rect.bottom + 3) keepOpen(); else closeSoon(); }} on:pointerdown={event => { const target = event.target; if (target instanceof Node && !anchor.contains(target) && !(target instanceof Element && target.closest('[data-library-reference-card]'))) onClose(); }} />
<Tooltip elementId={cardId} content={$i18n.t('References')} className="contents" placement="bottom-start" interactive={true} theme="library-reference" tippyOptions={{ trigger: 'manual', showOnCreate: true, maxWidth: 'none', appendTo: () => document.body, getReferenceClientRect: () => rect, onMount: instance => { updatePlacement = () => { void instance.popperInstance?.update(); }; }, popperOptions: { modifiers: [{ name: 'preventOverflow', options: { padding: 8, altAxis: true, tether: false } }] } }}>
	<span aria-hidden="true"></span>
	<div slot="tooltip" class="hidden">
		<!-- svelte-ignore a11y-no-static-element-interactions -->
		<div id={cardId} data-library-reference-card class="reference-card space-y-3" role="dialog" aria-label={$i18n.t('References')} on:pointerenter={keepOpen} on:pointerleave={closeSoon}>
			{#each items as item, index (item.label + index)}
				{@const doi = cleanLibraryDoi(item.doi)}
				{@const source = abstractSources[item.abstract_source ?? '']}
				{@const sourceUrl = item.abstract_source !== 'datapro' && item.abstract_url && /^https?:\/\//i.test(item.abstract_url) ? item.abstract_url : ''}
				<section class:reference-divider={index > 0}>
					<p class="reference-title text-sm font-medium leading-snug text-gray-900 dark:text-gray-100"><span class="reference-number">[{String(item.number ?? (item.label || index + 1)).replace(/^\[|\]$/g, '')}]</span>{' '}{item.title || $i18n.t('Reference {{numbers}}', { numbers: item.number ?? item.label })}</p>
					{#if item.authors}<p class="mt-2 leading-relaxed text-gray-600 dark:text-gray-300">{item.authors}</p>{/if}
					{#if item.venue || item.year}<p class="mt-1 text-gray-500">{[item.venue, item.year].filter(Boolean).join(' · ')}</p>{/if}
					{#if !item.title && item.text}<p class="mt-2 break-words leading-relaxed text-gray-600 dark:text-gray-300">{item.text}</p>{/if}
					{#if doi}<a class="mt-2 block break-all text-gray-500 underline underline-offset-2" href={`https://doi.org/${doi}`} target="_blank" rel="noreferrer">doi:{doi}</a>{/if}
					<div class="mt-3 border-t border-gray-100 pt-2 dark:border-gray-800"><p class="mb-1 font-medium text-gray-500">{$i18n.t('Abstract')}{#if item.abstract && sourceUrl}<span class="font-normal text-gray-400"> · <a class="underline underline-offset-2" href={sourceUrl} target="_blank" rel="noreferrer">{source || hostname(sourceUrl)}</a></span>{:else if item.abstract && source}<span class="font-normal text-gray-400"> · {source}</span>{/if}</p>
						{#if item.abstract}
							<div id={`${cardId}-abstract-${index}`} class="reference-abstract leading-relaxed text-gray-600 dark:text-gray-300" class:collapsed={!expanded.has(index)} use:measureAbstract={index}>{#await import('$lib/components/chat/Messages/Markdown.svelte')}<p>{item.abstract}</p>{:then module}<svelte:component this={module.default} content={normalizeMath(item.abstract)} preview={true} />{/await}</div>
							{#if clipped.has(index)}<button type="button" class="mt-1 text-gray-500 underline underline-offset-2 hover:text-gray-900 dark:hover:text-gray-100" aria-expanded={expanded.has(index)} aria-controls={`${cardId}-abstract-${index}`} on:click={() => toggleAbstract(index)}>{$i18n.t(expanded.has(index) ? 'Collapse' : 'Expand')}</button>{/if}
						{:else}<p class="leading-relaxed text-gray-500">{$i18n.t(item.index !== undefined && loadingIndices.has(item.index) ? 'Loading' : 'Abstract unavailable')}</p>{/if}
					</div>
				</section>
			{/each}
			{#if missing.length}<p class="text-gray-400">{$i18n.t('Reference {{numbers}} was not found in this paper', { numbers: missing.join(', ') })}</p>{/if}
		</div>
	</div>
</Tooltip>

<style>
	.reference-card { box-sizing: border-box; width: min(380px, calc(100vw - 24px)); max-height: min(420px, calc(100vh - 24px)); max-height: min(420px, calc(100dvh - 24px)); overflow-y: auto; overscroll-behavior: contain; border: 1px solid rgb(128 128 128 / .2); border-radius: 12px; background: #fff; padding: 14px; color: #374151; font-size: 12px; box-shadow: 0 4px 18px #0002; }
	.reference-divider { border-top: 1px solid rgb(128 128 128 / .16); padding-top: 12px; }
	.reference-number { white-space: nowrap; color: #6b7280; }
	.reference-abstract { overflow-wrap: anywhere; }
	.reference-abstract.collapsed { max-height: 4.875em; overflow: hidden; }
	.reference-abstract :global(.katex-display) { overflow-x: auto; overflow-y: hidden; }
	:global(.dark) .reference-card { background: #171717; color: #d1d5db; }
	:global(.tippy-box[data-theme='library-reference']) { background: transparent; }
	:global(.tippy-box[data-theme='library-reference'] .tippy-content) { padding: 0; }
</style>
