<script lang="ts">
	import { getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { formatFileSize } from '$lib/utils';
	import Spinner from './Spinner.svelte';

	export let label: string;
	export let used: number | null;
	export let quota: number | null;
	export let available: number | null;
	export let failed = false;
	export let retry: () => void;

	const i18n = getContext<Writable<I18n>>('i18n');
	$: percent = used !== null && quota ? Math.max(0, Math.min(100, used / quota * 100)) : 0;
</script>

<section class="shrink-0 space-y-1.5 border-t border-gray-100 px-3 py-2.5 text-xs text-gray-500 dark:border-gray-850" aria-label={label} aria-busy={used === null && !failed}>
	<div class="flex items-center justify-between gap-2">
		<span>{label}</span>
		{#if failed}
			<button type="button" class="rounded px-1 hover:underline" on:click={retry}>{$i18n.t('Retry')}</button>
		{:else if used === null}
			<Spinner className="size-3" />
		{:else}
			<span class="tabular-nums">{quota ? formatFileSize(quota) : $i18n.t('Unlimited')}</span>
		{/if}
	</div>
	<div class="h-1 overflow-hidden rounded-full bg-gray-100 dark:bg-gray-800" aria-hidden="true">
		<div class="h-full rounded-full bg-gray-400" style:width={`${percent}%`}></div>
	</div>
	{#if used !== null}
		<div class="flex flex-wrap justify-between gap-x-2 tabular-nums">
			<span>{$i18n.t('{{size}} used', { size: formatFileSize(used) })}</span>
			{#if available !== null && quota}<span>{$i18n.t('{{size}} available', { size: formatFileSize(available) })}</span>{/if}
		</div>
	{/if}
</section>
