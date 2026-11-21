<script context="module" lang="ts">
	import type { LibrarySupplement } from '$lib/apis/library';
	import { formatFileSize } from '$lib/utils';
	import { clock } from './LibraryVideoPlayer.svelte';

	export function supplementFacts(item: LibrarySupplement) {
		return [formatFileSize(item.size), item.duration ? clock(item.duration) : ''].filter(Boolean).join(' · ');
	}
</script>

<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext, onMount } from 'svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import Download from '$lib/components/icons/ArrowDownTray.svelte';
	import X from '$lib/components/icons/XMark.svelte';
	import { supplementUrl, type LibrarySupplementOwner } from '$lib/apis/library';
	import { user } from '$lib/stores';
	import LibraryVideoPlayer from './LibraryVideoPlayer.svelte';

	export let owner: LibrarySupplementOwner;
	export let item: LibrarySupplement;
	export let page = 1;
	export let inline = false;
	export let onClose: () => void;

	const i18n = getContext<Writable<I18n>>('i18n');
	let closeButton: HTMLButtonElement;
	$: media = item.preview === 'video' || item.preview === 'audio';
	onMount(() => { if (inline) closeButton.focus({ preventScroll: true }); });
</script>

<section aria-label={item.name} class="flex flex-col gap-3 p-3 sm:p-4 {inline ? 'h-full min-h-0' : media ? '' : 'h-[min(86dvh,820px)]'}">
	<div class="flex h-8 shrink-0 items-center gap-2">
		<div class="min-w-0 flex-1">
			<h2 class="truncate text-sm font-medium" title={item.name}>{item.name}</h2>
			<p class="text-xs tabular-nums text-gray-500">{supplementFacts(item)}</p>
		</div>
		<Tooltip content={$i18n.t('Download')}>
			<a class="preview-icon" href={supplementUrl(owner, item.id, true)} download={item.name} aria-label={$i18n.t('Download')}><Download className="size-4" /></a>
		</Tooltip>
		<Tooltip content={$i18n.t(inline ? 'Close supplementary material' : 'Close')}>
			<button bind:this={closeButton} type="button" class="preview-icon" aria-label={$i18n.t(inline ? 'Close supplementary material' : 'Close')} on:click={onClose}><X className="size-4" /></button>
		</Tooltip>
	</div>
	{#if media}
		<div class={inline ? 'min-h-0 flex-1 overflow-y-auto' : ''}>
			<LibraryVideoPlayer src={supplementUrl(owner, item.id)} downloadUrl={supplementUrl(owner, item.id, true)}
				name={item.name} kind={item.preview === 'audio' ? 'audio' : 'video'} positionKey={`${$user?.id ?? ''}:${item.id}`} fill={inline} />
		</div>
	{:else if item.preview === 'image'}
		<div class="flex min-h-0 flex-1 items-center justify-center overflow-hidden rounded-xl bg-black"><img src={supplementUrl(owner, item.id)} alt={item.name} class="size-full object-contain" /></div>
	{:else if item.preview === 'pdf'}
		<div class="min-h-0 flex-1 overflow-hidden rounded-xl border border-gray-100 dark:border-gray-850">
			{#await import('$lib/components/common/PDFViewer.svelte') then viewer}
				<svelte:component this={viewer.default} url={supplementUrl(owner, item.id)} documentId={`supplement:${item.id}`} initialPage={page} className="h-full w-full" />
			{:catch error}<p role="alert">{String(error)}</p>{/await}
		</div>
	{/if}
</section>

<style>
	.preview-icon { display:flex; width:28px; height:28px; flex-shrink:0; align-items:center; justify-content:center; border-radius:8px; color:rgb(107 114 128); }
	.preview-icon:hover { background:rgb(128 128 128 / .12); color:inherit; }
</style>
