<script lang="ts">
	import { getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	const i18n = getContext<Writable<I18n>>('i18n');
	export let tags: string[] = [];
	export let selected: string[] = [];
	export let limit = 4;
	export let onTag: (tag: string) => void;
	let expanded = false;
	$: names = [...new Set(tags)];
</script>

<div class="min-w-0 text-xs">
	<div class="flex flex-wrap gap-1" class:tag-list-expanded={expanded}>
		{#each expanded ? names : names.slice(0, limit) as tag (tag)}<button type="button" class="max-w-32 truncate rounded bg-gray-100 px-1.5 py-0.5 text-gray-500 hover:bg-gray-200 hover:text-gray-800 aria-pressed:bg-gray-200 aria-pressed:text-gray-800 dark:bg-gray-850 dark:text-gray-400 dark:hover:bg-gray-800 dark:hover:text-gray-200 dark:aria-pressed:bg-gray-800 dark:aria-pressed:text-gray-200" title={tag} aria-pressed={selected.includes(tag)} on:click={() => onTag(tag)}>{tag}</button>{/each}
		{#if !expanded && names.length > limit}<button type="button" class="rounded px-1.5 py-0.5 text-gray-500 hover:bg-gray-100 dark:hover:bg-gray-850" aria-expanded={false} aria-label={$i18n.t('Show all {{count}} tags', { count: names.length })} on:click={() => expanded = true}>+{names.length - limit}</button>{/if}
	</div>
	{#if expanded && names.length > limit}<button type="button" class="mt-1 rounded px-1.5 py-0.5 text-gray-500 hover:bg-gray-100 dark:hover:bg-gray-850" aria-expanded={true} on:click={() => expanded = false}>{$i18n.t('Show fewer tags')}</button>{/if}
</div>

<style>
	.tag-list-expanded { max-height: 8rem; overflow-y: auto; overscroll-behavior: contain; }
</style>
