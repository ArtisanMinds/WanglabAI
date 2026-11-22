<script lang="ts">
	import { getContext, onMount } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { ArrowLeft, ChevronRight, Download, FileCode2, Files, Search } from 'lucide-svelte';
	import { saveDownload } from '$lib/apis/files';
	import { toast } from 'svelte-sonner';
	import { WEBUI_NAME } from '$lib/stores';
	import * as api from '$lib/apis/library/writing';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import LibraryWorkspaceHeading from '../LibraryWorkspaceHeading.svelte';

	export let group = '';
	export let previewId = '';

	const i18n = getContext<Writable<I18n>>('i18n');
	const libraryPath = '/library/tex/templates';
	const actionClass = 'inline-flex items-center gap-1.5 rounded-lg px-3 py-2 text-sm font-medium';
	const secondaryActionClass = actionClass + ' bg-gray-100 hover:bg-gray-200 disabled:opacity-50 dark:bg-gray-850 dark:hover:bg-gray-800';
	const categories = [
		{ id: '', name: 'All' },
		{ id: 'journal', name: 'Journal' },
		{ id: 'conference', name: 'Conference' }
	];
	let catalog: ReturnType<typeof api.templates> | null = null;
	let category = '';
	let query = '';
	let downloading = '';

	$: libraryHref = libraryPath + (group ? '?' + new URLSearchParams({ group }) : '');
	$: terms = query.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean);

	function loadCatalog() {
		catalog = api.templates(localStorage.token);
	}

	onMount(loadCatalog);

	function downloadName(item: api.WritingTemplate) {
		return $i18n.t('Download source files for {{name}}', { name: $i18n.t(item.name) });
	}

	async function download(item: api.WritingTemplate) {
		downloading = item.id;
		try {
			const archive = await api.downloadTemplate(localStorage.token, item.id);
			await saveDownload(archive, item.name + '.zip');
		} catch (reason) {
			toast.error($i18n.t(reason instanceof Error ? reason.message : String(reason)));
		} finally {
			downloading = '';
		}
	}
</script>

<svelte:head>
	<title>{$i18n.t('Template library')} • {$WEBUI_NAME}</title>
</svelte:head>

{#snippet heading(item: api.WritingTemplate | undefined)}
	<LibraryWorkspaceHeading title={$i18n.t(item?.name ?? 'Template library')} titleTooltip={item ? $i18n.t(item.name) : undefined}
		subtitle={item?.updated_at ? `${$i18n.t('Updated on')} ${item.updated_at}` : ''} level="h1" standalone>
		<svelte:fragment slot="icon">
			{#if previewId}
				<a class="flex size-full items-center justify-center rounded-lg hover:bg-gray-200 dark:hover:bg-gray-800"
					href={libraryHref} title={$i18n.t('Back to template library')} aria-label={$i18n.t('Back to template library')}>
					<ArrowLeft size={18} aria-hidden="true" />
				</a>
			{:else}
				<Files size={18} aria-hidden="true" />
			{/if}
		</svelte:fragment>
	</LibraryWorkspaceHeading>
{/snippet}

<section class="flex min-h-0 min-w-0 flex-1 flex-col overflow-auto">
	{#if previewId && catalog}
		{#await catalog}
			{@render heading(undefined)}
		{:then { items }}
			{@render heading(items.find((item) => item.id === previewId))}
		{:catch}
			{@render heading(undefined)}
		{/await}
	{:else}
		{@render heading(undefined)}
	{/if}
		<div class="min-h-0 flex-1 overflow-auto px-4 pb-6 md:px-6">
			{#if !previewId}
				<div class="mb-3 flex flex-wrap items-center gap-3">
					<label class="flex min-w-0 flex-1 basis-56 items-center gap-2 rounded-lg border border-gray-200 px-3 text-gray-500 focus-within:ring-1 focus-within:ring-gray-400 dark:border-gray-800 dark:text-gray-400">
						<Search size={16} class="shrink-0" aria-hidden="true" />
						<input type="search" bind:value={query} class="min-w-0 flex-1 bg-transparent py-2 text-sm text-gray-900 outline-none dark:text-gray-100"
							aria-label={$i18n.t('Search journals or conferences')} placeholder={$i18n.t('Search journals or conferences')} />
					</label>
					<span id="writing-template-type" class="sr-only">{$i18n.t('Template type')}</span>
					<SegmentedControl labelledby="writing-template-type">
						{#each categories as option (option.id)}
							<button type="button" aria-pressed={category === option.id} on:click={() => (category = option.id)}>
								{$i18n.t(option.name)}
							</button>
						{/each}
					</SegmentedControl>
				</div>
			{/if}

			{#if catalog}
				{#await catalog}
					<div class="flex items-center gap-2 py-3 text-sm text-gray-500" role="status">
						<Spinner className="size-4" />{$i18n.t('Loading')}
					</div>
				{:then { items }}
					{#if previewId}
						{@const item = items.find((item) => item.id === previewId)}
						{#if item}
							<div class="mb-3 flex flex-wrap gap-2">
									<button type="button" class={secondaryActionClass} on:click={() => download(item)} disabled={!!downloading}>
										{#if downloading === item.id}<Spinner className="size-4" />{:else}<Download size={16} aria-hidden="true" />{/if}
										{$i18n.t('Download source files')} (ZIP)
									</button>
									<a class={actionClass + ' bg-gray-900 text-white hover:bg-gray-700 dark:bg-gray-100 dark:text-gray-900 dark:hover:bg-gray-300'}
										href={'/library/tex?' + new URLSearchParams({ ...(group ? { group } : {}), template: item.id })}>
										{$i18n.t('Use this template')}
									</a>
							</div>
							{#await api.previewTemplate(localStorage.token, previewId)}
								<div class="flex items-center gap-2 py-3 text-sm text-gray-500" role="status">
									<Spinner className="size-4" />{$i18n.t('Loading')}
								</div>
							{:then source}
								<div class="overflow-hidden rounded-lg border border-gray-200 dark:border-gray-800">
									<h2 class="flex items-center gap-2 border-b border-gray-200 px-3 py-2 font-mono text-xs font-medium dark:border-gray-800">
										<FileCode2 size={16} aria-hidden="true" />{source.path}
									</h2>
									<!-- svelte-ignore a11y_no_noninteractive_tabindex (Keyboard users need to scroll the source pane.) -->
									<div class="max-h-[65dvh] overflow-auto bg-gray-50 p-3 dark:bg-gray-900"
										role="region" tabindex="0" aria-label={$i18n.t('TeX source')}>
										<pre class="font-mono text-xs leading-relaxed"><code>{source.content}</code></pre>
									</div>
								</div>
							{:catch reason}
								<p class="py-3 text-sm text-red-700 dark:text-red-300" role="alert">{$i18n.t(reason.message)}</p>
							{/await}
						{:else}
							<p class="py-3 text-sm text-gray-500" role="status">{$i18n.t('Template not found')}</p>
						{/if}
					{:else}
						{@const visible = items.filter((item) => {
							if (item.group === 'blank' || (category && category !== item.group)) return false;
							const keywords = [$i18n.t(item.name), item.name, item.id, ...(item.keywords ?? [])].join(' ').toLocaleLowerCase();
							return terms.every((term) => keywords.includes(term));
						})}
						<ul class="divide-y divide-gray-100 border-y border-gray-100 dark:divide-gray-850 dark:border-gray-850">
							{#each visible as item (item.id)}
								<li class="flex items-center gap-1">
									<a class="flex min-w-0 flex-1 items-center gap-3 rounded-lg px-2 py-2.5 hover:bg-gray-50 dark:hover:bg-gray-850"
										href={libraryPath + '?' + new URLSearchParams({ ...(group ? { group } : {}), preview: item.id })}
										title={$i18n.t('View TeX source')}>
										<FileCode2 size={17} class="shrink-0 text-gray-500" aria-hidden="true" />
										<div class="min-w-0 flex-1">
											<h2 class="break-words text-sm font-medium">{$i18n.t(item.name)}</h2>
											<p class="flex flex-wrap gap-x-2 text-xs text-gray-500 dark:text-gray-400">
												{$i18n.t(item.group === 'conference' ? 'Conference' : 'Journal')}
												{#if item.updated_at}
													<time datetime={item.updated_at}>{item.updated_at}</time>
												{/if}
											</p>
										</div>
										<ChevronRight size={15} class="shrink-0 text-gray-500" aria-hidden="true" />
									</a>
									<button type="button" class="shrink-0 rounded-lg p-2 hover:bg-gray-100 disabled:opacity-50 dark:hover:bg-gray-850"
										disabled={!!downloading} aria-label={downloadName(item)} title={downloadName(item)} on:click={() => download(item)}>
										{#if downloading === item.id}<Spinner className="size-4" />{:else}<Download size={16} aria-hidden="true" />{/if}
									</button>
								</li>
							{:else}
								<li class="py-4 text-sm text-gray-500 dark:text-gray-400" role="status">{$i18n.t('No templates match your search')}</li>
							{/each}
						</ul>
					{/if}
				{:catch reason}
					<div class="flex flex-wrap items-center gap-2 py-3 text-sm">
						<p class="text-red-700 dark:text-red-300" role="alert">{$i18n.t(reason.message)}</p>
						<button type="button" class={secondaryActionClass} on:click={loadCatalog}>{$i18n.t('Retry')}</button>
					</div>
				{/await}
			{/if}
		</div>
</section>

