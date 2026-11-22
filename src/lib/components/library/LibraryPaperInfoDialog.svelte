<script lang="ts">
	import { getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import Modal from '$lib/components/common/Modal.svelte';
	import X from '$lib/components/icons/XMark.svelte';
	import LibraryPaperInfo from './LibraryPaperInfo.svelte';
	import type { LibraryGroupShare, LibraryPaper } from '$lib/apis/library';

	export let show = false;
	export let paperId = '';
	export let shareId = '';
	export let onSaved: (paper: LibraryPaper) => void = () => {};
	export let onShareSaved: (share: LibraryGroupShare) => void = () => {};
	const i18n = getContext<Writable<I18n>>('i18n');
</script>

<Modal bind:show size="md">
	<div class="flex max-h-[85dvh] flex-col">
		<div class="flex shrink-0 items-center justify-between gap-3 border-b border-gray-100 px-4 py-3 dark:border-gray-850">
			<h2 class="truncate text-sm font-medium">{$i18n.t('Paper information')}</h2>
			<button class="rounded-lg p-1 hover:bg-gray-100 dark:hover:bg-gray-850" aria-label={$i18n.t('Close')} on:click={() => show = false}><X className="size-4" /></button>
		</div>
		<div class="min-h-0 overflow-y-auto">{#if show && (paperId || shareId)}{#key paperId + ':' + shareId}<LibraryPaperInfo {paperId} {shareId} compact {onSaved} {onShareSaved} />{/key}{/if}</div>
	</div>
</Modal>
