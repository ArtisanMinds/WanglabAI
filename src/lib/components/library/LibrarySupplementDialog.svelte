<script lang="ts">
	import { getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import Modal from '$lib/components/common/Modal.svelte';
	import X from '$lib/components/icons/XMark.svelte';
	import { countsOf } from './LibrarySupplementTabs.svelte';
	import LibrarySupplements from './LibrarySupplements.svelte';
	import { listSupplements, type LibrarySupplement, type LibrarySupplementOwner, type LibrarySupplementSummary } from '$lib/apis/library';
	const i18n = getContext<Writable<I18n>>('i18n');
	export let show = false;
	export let owner: LibrarySupplementOwner;
	export let title: string;
	export let summary: LibrarySupplementSummary | null | undefined;
	export let onChange: (items: LibrarySupplement[]) => void;
	let revision = 0;
	async function changed(items: LibrarySupplement[]) {
		const current = ++revision;
		onChange(items);
		if (!items.some(item => item.kind === 'pdf' && item.processing === 'index' && !item.state)) return;
		// Reconcile the catalogue's index badge after edits only.
		const target = owner;
		const result = await listSupplements(localStorage.token, target).catch(() => null);
		if (result && current === revision && JSON.stringify(target) === JSON.stringify(owner)) onChange(result.items);
	}
</script>

<Modal bind:show={show} size="md">
	<div class="flex max-h-[min(80dvh,720px)] flex-col p-5 text-sm">
		<div class="flex shrink-0 items-start justify-between gap-3">
			<div class="min-w-0"><h2 class="text-base font-medium">{$i18n.t('Supplementary materials')}</h2><p class="truncate text-xs text-gray-500" title={title}>{title}</p></div>
			<button type="button" class="rounded-lg p-1 hover:bg-gray-100 dark:hover:bg-gray-850" aria-label={$i18n.t('Close')} on:click={() => show = false}><X className="size-4" /></button>
		</div>
		<div class="mt-3 min-h-0 flex-1 overflow-y-auto [scrollbar-gutter:stable]">
			{#if show}
				<LibrarySupplements {owner} initialCounts={countsOf(summary)} onChange={changed} />
			{/if}
		</div>
	</div>
</Modal>
