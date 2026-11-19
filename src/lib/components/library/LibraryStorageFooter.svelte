<script lang="ts">
	import { getContext, onDestroy, onMount } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getLibraryStorage, type LibraryFolder, type LibraryGroup, type LibraryStorage } from '$lib/apis/library';
	import { formatFileSize } from '$lib/utils';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';

	export let group: LibraryGroup | null = null;
	export let folders: LibraryFolder[] = [];
	const i18n = getContext<Writable<I18n>>('i18n');
	let usage: LibraryStorage | null = null;
	let failed = false;
	let mounted = false;
	let controller: AbortController | undefined;
	onMount(() => { mounted = true; });
	onDestroy(() => controller?.abort());
	$: if (mounted) void load(group, folders);
	async function load(currentGroup: LibraryGroup | null, currentFolders: LibraryFolder[]) {
		controller?.abort();
		failed = false;
		if (currentGroup || !currentFolders.some(folder => folder.is_default)) { usage = null; return; }
		const current = new AbortController();
		controller = current;
		try {
			const result = await getLibraryStorage(localStorage.token, current.signal);
			if (!current.signal.aborted) usage = result;
		} catch {
			if (!current.signal.aborted) { usage = null; failed = true; }
		}
	}
	$: quota = group?.storage_limit ?? usage?.quota_bytes ?? 0;
	$: used = group?.storage_used ?? (usage ? (usage.library_counted === false ? 0 : usage.library_bytes) + usage.other_bytes : 0);
	// Without a quota there is nothing to fill, so the bar stays empty instead of looking full.
	$: barScale = quota ? Math.max(quota, used, 1) : Infinity;
	// Tooltip content is HTML text; the rows are plain labels and sizes.
	$: breakdownText = usage ? [[usage.library_counted === false ? 'Library folder (not counted)' : 'Library folder', usage.library_bytes], ['Other files', usage.other_bytes], ['Free space', usage.available_bytes]]
		.map(([label, bytes]) => `<div style="display:flex;justify-content:space-between;gap:1rem"><span>${$i18n.t(String(label))}</span><span>${bytes === null ? $i18n.t('Unlimited') : formatFileSize(Number(bytes))}</span></div>`).join('') : '';
</script>

<!-- The shared space and my storage look alike; my storage lists its parts on hover. -->
<Tooltip content={group || !usage ? '' : breakdownText} placement="top-start" className="block shrink-0">
	<section class="space-y-1.5 border-t border-gray-100 px-3 py-2.5 text-xs text-gray-500 dark:border-gray-850" aria-label={$i18n.t(group ? 'Shared space' : 'Storage')}>
		<div class="flex items-center justify-between gap-1">
			<span>{$i18n.t(group ? 'Shared space' : 'Storage')}</span>
			{#if group || usage}
				<span class="tabular-nums">{formatFileSize(used)}{#if quota} / {formatFileSize(quota)}{/if}</span>
			{:else if failed}
				<button type="button" class="rounded px-1 text-blue-600 hover:underline" on:click={() => load(group, folders)}>{$i18n.t('Retry')}</button>
			{:else}<Spinner className="size-3" />{/if}
		</div>
		<div class="flex h-1 overflow-hidden rounded-full bg-gray-100 dark:bg-gray-800" aria-hidden="true">
			{#if group || usage}<span class="bg-gray-400" style:width={`${100 * used / barScale}%`}></span>{/if}
		</div>
	</section>
</Tooltip>
