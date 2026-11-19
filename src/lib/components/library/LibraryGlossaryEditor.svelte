<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext } from 'svelte';
	import Plus from '$lib/components/icons/Plus.svelte';
	import X from '$lib/components/icons/XMark.svelte';
	import Search from '$lib/components/icons/Search.svelte';
	const i18n = getContext<Writable<I18n>>('i18n');

	export let value: Record<string, string> = {};
	export let readonly = false;
	export let limit = 300;
	let rows = Object.entries(value).map(([source, target]) => ({ source, target }));
	let filter = '';
	$: value = Object.fromEntries(rows.filter((row) => row.source.trim() && row.target.trim()).map((row) => [row.source.trim(), row.target.trim()]));
	$: shown = filter.trim() ? rows.filter((row) => `${row.source}\n${row.target}`.toLowerCase().includes(filter.trim().toLowerCase())) : rows;

	function add() { if (rows.length < limit) rows = [...rows, { source: '', target: '' }]; }
	function remove(row: (typeof rows)[number]) { rows = rows.filter((item) => item !== row); }
	// Spreadsheet and two-column text pastes become rows; tab, comma or arrow separate the columns.
	function paste(event: ClipboardEvent, row: (typeof rows)[number]) {
		if (readonly) return;
		const text = event.clipboardData?.getData('text/plain') ?? '';
		if (!text.includes('\n') && !/[\t→]/.test(text)) return;
		const pasted = text.split(/\r?\n/).map((line) => line.split(/\t|\s*→\s*|\s*,\s*/)).filter((parts) => parts.length >= 2 && parts[0].trim() && parts[1].trim())
			.map(([source, target]) => ({ source: source.trim(), target: target.trim() }));
		if (!pasted.length) return;
		event.preventDefault();
		const existing = new Set(pasted.map((item) => item.source));
		rows = [...rows.filter((item) => item !== row && !existing.has(item.source.trim())), ...pasted].slice(0, limit);
	}
</script>

<div class="space-y-2">
	{#if rows.length > 8}
		<div class="flex items-center gap-2 rounded-lg bg-gray-50 px-2 dark:bg-gray-850"><Search className="size-3.5 shrink-0 text-gray-400" /><input class="min-w-0 flex-1 bg-transparent py-1.5 text-xs outline-none" bind:value={filter} placeholder={$i18n.t('Search terms')} aria-label={$i18n.t('Search terms')} /><span class="shrink-0 text-xs tabular-nums text-gray-400">{rows.length}</span></div>
	{/if}
	<div class="max-h-72 space-y-1 overflow-y-auto">
		{#each shown as row (row)}
			<div class="flex items-center gap-1.5">
				<input class="min-w-0 flex-1 rounded-lg bg-gray-50 px-2.5 py-1.5 text-xs outline-none dark:bg-gray-850" bind:value={row.source} readonly={readonly} maxlength="200" placeholder={$i18n.t('Term')} aria-label={$i18n.t('Term')} on:paste={(event) => paste(event, row)} />
				<input class="min-w-0 flex-1 rounded-lg bg-gray-50 px-2.5 py-1.5 text-xs outline-none dark:bg-gray-850" bind:value={row.target} readonly={readonly} maxlength="500" placeholder={$i18n.t('Preferred translation')} aria-label={$i18n.t('Preferred translation')} />
				{#if !readonly}<button type="button" class="rounded-lg p-1 text-gray-400 hover:bg-gray-100 dark:hover:bg-gray-850" aria-label={$i18n.t('Remove term')} on:click={() => remove(row)}><X className="size-3.5" /></button>{/if}
			</div>
		{:else}<p class="py-1 text-xs text-gray-400">{$i18n.t(readonly ? 'No terms yet' : 'Add a term, or paste two columns from a spreadsheet')}</p>{/each}
	</div>
	{#if !readonly}<button type="button" class="flex items-center gap-1.5 rounded-lg px-2 py-1 text-xs text-gray-500 hover:bg-gray-100 disabled:opacity-50 dark:hover:bg-gray-850" disabled={rows.length >= limit} on:click={add}><Plus className="size-3.5" />{$i18n.t('Add term')}</button>{/if}
</div>
