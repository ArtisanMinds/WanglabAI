<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext } from 'svelte';
	import Search from '$lib/components/icons/Search.svelte';
	import X from '$lib/components/icons/XMark.svelte';
	import ChevronUp from '$lib/components/icons/ChevronUp.svelte';
	import ChevronDown from '$lib/components/icons/ChevronDown.svelte';
	import LibraryTagFilter from './LibraryTagFilter.svelte';
	import LibraryViewToggle from './LibraryViewToggle.svelte';
	const i18n = getContext<Writable<I18n>>('i18n');

	export let query = '';
	export let placeholder: string;
	export let tags: { name: string; count?: number }[] = [];
	export let selectedTags: string[] = [];
	export let tagLabel = 'Tags';
	/** On wide screens the sidebar lists the tags, so the dropdown stays for narrow screens only. */
	export let sidebarTags = false;
	export let sortLabel = '';
	export let ascending = false;
	/** Hide the sort button on wide list views where the table headers sort. */
	export let compactSort = false;
	export let view: 'list' | 'timeline' = 'list';
	export let total = 0;
	export let onSearch: (value: string) => void;
	export let onSearchInput: ((value: string) => void) | undefined = undefined;
	export let onTags: (next: string[]) => void = () => {};
	export let onSort: () => void = () => {};
	export let onView: (value: 'list' | 'timeline') => void = () => {};
	$: sortHint = $i18n.t(ascending ? '{{label}}, oldest first' : '{{label}}, newest first', { label: sortLabel });
</script>

<div class="library-toolbar shrink-0 px-4 md:px-6">
	<div class="flex flex-wrap items-center gap-x-3 gap-y-2 py-3">
		<div class="hidden w-full min-w-0 shrink-0 has-[*]:block md:w-56"><slot name="heading" /></div>
		<form class="flex min-w-40 flex-1 items-center gap-2 rounded-xl bg-gray-50 px-3 dark:bg-gray-850" on:submit|preventDefault={() => onSearch(query.trim())}>
			<button type="submit" class="rounded py-2 text-gray-500 hover:text-gray-800 dark:text-gray-400 dark:hover:text-gray-100" aria-label={$i18n.t('Search')} title={$i18n.t('Search')}><Search className="size-4" /></button>
			<input class="min-w-0 flex-1 bg-transparent py-2 text-sm outline-none" bind:value={query} {placeholder} aria-label={placeholder}
				on:input={(event) => { const value = event.currentTarget.value; if (value) onSearchInput?.(value); else onSearch(''); }} />
			{#if query}<button type="button" class="rounded p-0.5 text-gray-400 hover:text-gray-600 dark:hover:text-gray-200" aria-label={$i18n.t('Clear')} on:click={() => { query = ''; onSearch(''); }}><X className="size-3.5" /></button>{/if}
		</form>
		<slot name="actions" />
	</div>
	{#if sortLabel}<div class="flex min-h-9 flex-wrap items-center gap-2 pb-2 text-xs text-gray-500">
		<LibraryTagFilter {tags} selected={selectedTags} label={tagLabel} className={`w-32 ${sidebarTags ? 'md:hidden' : ''}`} onChange={onTags} />
		<slot name="filters" />
		<div class="ml-auto flex shrink-0 items-center gap-2">
			<slot name="settings" />
			<button type="button" class="inline-flex shrink-0 items-center gap-1 rounded-md px-2 py-1 hover:bg-gray-100 dark:hover:bg-gray-850" class:compact-sort={compactSort && view === 'list'} aria-label={sortHint} title={sortHint} on:click={onSort}>{sortLabel}{#if ascending}<ChevronUp className="size-3" />{:else}<ChevronDown className="size-3" />{/if}</button>
			<LibraryViewToggle {view} on:change={(event) => onView(event.detail)} />
			<span class="min-w-12 shrink-0 text-right tabular-nums">{#if total}{$i18n.t('{{count}} papers', { count: total })}{/if}</span>
		</div>
	</div>{/if}
</div>

<style>
	.library-toolbar { container-type: inline-size; }
	@container (min-width: 861px) { .compact-sort { display: none; } }
	.library-toolbar :global(.library-action) {
		display: inline-flex; align-items: center; justify-content: center; gap: 4px; height: 28px; padding: 0 8px;
		border-radius: 12px; font-size: 12px; line-height: 16px; font-weight: 500; white-space: nowrap;
	}
</style>
