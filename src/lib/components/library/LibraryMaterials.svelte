<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext, onDestroy } from 'svelte';
	import { listMaterials, type LibraryMaterial } from '$lib/apis/library';
	import LibraryMaterialCard from './LibraryMaterialCard.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';

	export let paperId: string;
	export let revision = '';
	export let onJump: (page: number, bbox?: number[]) => void = () => {};
	export let onStartGuide: () => void = () => {};
	const i18n = getContext<Writable<I18n>>('i18n');
	const kinds = ['all', 'figure', 'table', 'formula', 'algorithm'] as const;
	const kindLabels = { all: 'All', figure: 'Figures', table: 'Tables', formula: 'Equations', algorithm: 'Algorithms' };
	let items: LibraryMaterial[] = [];
	let loading = true;
	let failed = '';
	let filter: (typeof kinds)[number] = 'all';
	const controller = new AbortController();
	let loadedRevision: string | null = null;

	$: shown = filter === 'all' ? items : items.filter((item) => item.kind === filter);
	$: counts = Object.fromEntries(kinds.map((kind) => [kind, kind === 'all' ? items.length : items.filter((item) => item.kind === kind).length]));
	$: if (revision !== loadedRevision) void load();

	async function load() {
		loadedRevision = revision;
		try { items = (await listMaterials(localStorage.token, paperId, controller.signal)).items; failed = ''; }
		catch (reason) { if (!controller.signal.aborted) failed = reason instanceof Error ? reason.message : String(reason); }
		finally { loading = false; }
	}
	onDestroy(() => controller.abort());
</script>

<div class="text-sm">
	{#if loading}<div class="flex justify-center py-10"><Spinner className="size-5" /></div>
	{:else if failed}<p class="p-4 text-xs text-red-500" role="alert">{failed}</p>
	{:else if !items.length}
		<div class="space-y-3 p-4 text-xs text-gray-500"><p>{$i18n.t('Figures, tables, equations and algorithms appear here in reading order after AI guide.')}</p>
			<button class="rounded-lg bg-gray-100 px-3 py-1.5 text-gray-900 dark:bg-gray-850 dark:text-gray-100" on:click={onStartGuide}>{$i18n.t('AI guide')}</button></div>
	{:else}
		<div class="sticky top-0 z-10 bg-white px-4 pb-2 dark:bg-gray-900">
			<SegmentedControl>{#each kinds as kind}{#if counts[kind]}<button aria-pressed={filter === kind} on:click={() => filter = kind}>{$i18n.t(kindLabels[kind])} {counts[kind]}</button>{/if}{/each}</SegmentedControl>
		</div>
		{#each shown as item (item.index)}
			<div class="border-t border-gray-100 px-4 py-4 dark:border-gray-850"><LibraryMaterialCard {paperId} {item} onLocate={onJump} /></div>
		{/each}
	{/if}
</div>

