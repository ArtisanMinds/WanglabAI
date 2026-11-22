<script lang="ts" generics="Usage extends WorkspaceQuota">
	import { getContext, onMount } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import type { WorkspaceQuota } from '$lib/apis/projects';
	import { formatFileSize } from '$lib/utils';
	import Spinner from './Spinner.svelte';
	import Tooltip from './Tooltip.svelte';

	export let label: string;
	export let load: (token: string, signal: AbortSignal) => Promise<Usage>;
	export let refresh: number | object = 0;
	export let onLoaded: (usage: Usage) => void = () => {};
	export let details: ((usage: Usage) => string) | undefined = undefined;

	const i18n = getContext<Writable<I18n>>('i18n');
	let usage: Usage | null = null;
	let failed = false;
	let mounted = false;
	let controller: AbortController | undefined;
	onMount(() => {
		mounted = true;
		return () => controller?.abort();
	});
	$: if (mounted) void read(load, refresh);
	$: percent = usage?.quota_bytes ? Math.max(0, Math.min(100, usage.quota_used_bytes / usage.quota_bytes * 100)) : 0;

	async function read(loader: typeof load, _refresh?: typeof refresh) {
		controller?.abort();
		usage = null;
		failed = false;
		const current = new AbortController();
		controller = current;
		let result: Usage;
		try {
			result = await loader(localStorage.token, current.signal);
		} catch {
			if (!current.signal.aborted) failed = true;
			return;
		}
		if (current.signal.aborted) return;
		usage = result;
		onLoaded(result);
	}
</script>

<Tooltip content={usage ? details?.(usage) ?? '' : ''} placement="top-start" className="block shrink-0"
	tippyOptions={{ appendTo: (reference) => reference.closest('dialog') ?? document.body }}>
	<section class="shrink-0 space-y-1.5 border-t border-gray-100 px-3 py-2.5 text-xs text-gray-500 dark:border-gray-850" aria-label={label} aria-busy={usage === null && !failed}>
		<div class="flex items-center justify-between gap-2">
			<span>{label}</span>
			{#if failed}
				<button type="button" class="rounded px-1 hover:underline" on:click={() => read(load)}>{$i18n.t('Retry')}</button>
			{:else if usage === null}
				<Spinner className="size-3" />
			{:else}
				<span class="tabular-nums">{usage.quota_bytes ? formatFileSize(usage.quota_bytes) : $i18n.t('Unlimited')}</span>
			{/if}
		</div>
		{#if failed}
			<p role="status">{$i18n.t('Storage usage unavailable')}</p>
		{:else if usage}
			{#if usage.quota_bytes}
				<div class="h-1 overflow-hidden rounded-full bg-gray-100 dark:bg-gray-800" aria-hidden="true">
					<div class="h-full rounded-full bg-gray-400" style:width={`${percent}%`}></div>
				</div>
			{/if}
			<div class="flex flex-wrap justify-between gap-x-2 tabular-nums">
				<span>{$i18n.t('{{size}} used', { size: formatFileSize(usage.quota_used_bytes) })}</span>
				{#if usage.available_bytes !== null && usage.quota_bytes}
					<span>{$i18n.t('{{size}} available', { size: formatFileSize(usage.available_bytes) })}</span>
				{/if}
			</div>
		{/if}
	</section>
</Tooltip>
