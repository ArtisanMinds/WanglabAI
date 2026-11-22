<script lang="ts">
	import { getContext, onMount, tick } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { user } from '$lib/stores';
	import Trash2 from 'lucide-svelte/icons/trash-2';
	import X from 'lucide-svelte/icons/x';
	import * as api from '$lib/apis/library/writing';
	import Spinner from '$lib/components/common/Spinner.svelte';

	export let projectId: string;
	export let path: string;
	export let revision: number;
	export let editable: boolean;
	export let quote: string;
	export let create: (content: string) => Promise<api.WritingAnnotation>;
	export let locate: (item: api.WritingAnnotation) => void;
	export let close: () => void;
	export let active = '';
	export let line: (item: api.WritingAnnotation) => number | null;
	export let onItems: (path: string, items: api.WritingAnnotation[]) => void;

	const i18n = getContext<Writable<I18n>>('i18n');
	let items: api.WritingAnnotation[] = [];
	let text = '', error = '', pending = false, loading = true;
	let requestNumber = 0, input: HTMLTextAreaElement, list: HTMLElement;
	$: time = new Intl.DateTimeFormat($i18n.language, { timeZone: 'Asia/Shanghai', dateStyle: 'short', timeStyle: 'short' });
	$: ordered = items.map((item) => ({ item, line: line(item) }))
		.sort((a, b) => (a.line ?? Infinity) - (b.line ?? Infinity) || a.item.start - b.item.start || a.item.created_at - b.item.created_at);
	$: if (active && list) void tick().then(() => list?.querySelector(`[data-annotation-item="${CSS.escape(active)}"]`)?.scrollIntoView({ block: 'nearest' }));
	async function refresh() {
		const request = ++requestNumber;
		try {
			const result = await api.writingAnnotations(localStorage.token, projectId, path);
			if (request === requestNumber) {
				items = result.items;
				onItems(path, items);
				error = '';
			}
		} catch (reason) {
			if (request === requestNumber) error = api.writingErrorMessage(reason, $i18n);
		} finally {
			if (request === requestNumber) loading = false;
		}
	}
	onMount(() => {
		void refresh();
		if (quote && editable) input?.focus();
		return () => { requestNumber++; };
	});
	async function mutate(item?: api.WritingAnnotation) {
		if (pending) return;
		pending = true;
		try {
			if (item) {
				await api.deleteWritingAnnotation(localStorage.token, projectId, item.id);
			} else {
				await create(text.trim());
				text = '';
			}
			await refresh();
		} catch (reason) {
			error = api.writingErrorMessage(reason, $i18n);
		} finally {
			pending = false;
		}
	}
</script>

<svelte:window on:focus={refresh} />
<section id="writing-annotations" aria-label={$i18n.t('Annotations')}
	class="max-h-[40%] shrink-0 overflow-y-auto border-t border-gray-200 bg-white px-2 py-1 text-sm text-gray-900 dark:border-gray-800 dark:bg-gray-900 dark:text-gray-100">
	<header class="sticky top-0 flex items-center justify-between bg-white dark:bg-gray-900">
		<h2 class="font-medium">{$i18n.t('Annotations')}{#if items.length}<span class="ms-1.5 text-xs font-normal text-gray-500 dark:text-gray-400">{items.length}</span>{/if}</h2>
		<button type="button" aria-label={$i18n.t('Close')} title={$i18n.t('Close')}
			class="rounded-md p-1.5 hover:bg-gray-100 dark:hover:bg-gray-800" on:click={close}><X size={15} /></button>
	</header>
	{#if editable}
		<form class="space-y-1.5 pb-2" on:submit|preventDefault={() => mutate()}>
			{#if quote}<blockquote class="line-clamp-2 break-words border-l-2 border-amber-500 pl-2 text-xs text-gray-600 dark:border-amber-400 dark:text-gray-300">{quote}</blockquote>{/if}
			<textarea bind:this={input} bind:value={text} rows="2"
				on:keydown={(event) => { if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) { event.preventDefault(); if (quote && text.trim()) void mutate(); } }} class="block w-full resize-y rounded-lg border border-gray-300 bg-transparent px-2 py-1 text-sm placeholder:text-gray-500 dark:border-gray-700 dark:placeholder:text-gray-400"
				aria-label={$i18n.t('Annotation text')} placeholder={$i18n.t(quote ? 'Annotation text' : 'Select source text to annotate')} disabled={!quote || pending}></textarea>
			<div class="flex justify-end"><button type="submit" disabled={!quote || !text.trim() || pending}
				class="rounded-md bg-gray-100 px-2.5 py-1 text-xs font-medium hover:bg-gray-200 disabled:opacity-50 dark:bg-gray-800 dark:hover:bg-gray-700">{$i18n.t('Save')}</button></div>
		</form>
	{/if}
	{#if error}<p role="alert" class="py-1 text-xs text-red-700 dark:text-red-300">{error}</p>{/if}
	{#if loading}<Spinner className="my-2 size-4" />
	{:else if items.length}
		<ul bind:this={list} class="divide-y divide-gray-100 dark:divide-gray-800">
			{#each ordered as { item, line: at } (item.id)}
				<li data-annotation-item={item.id} class="-mx-2 px-2 py-2 {item.id === active ? 'bg-amber-50 dark:bg-amber-500/10' : ''}">
					<div class="flex items-center gap-2 text-xs text-gray-600 dark:text-gray-400">
						{#if at !== null}<span class="shrink-0 tabular-nums text-gray-400">{at}</span>{/if}
						<span class="min-w-0 flex-1 truncate">{item.user_name || $i18n.t('Unknown user')}</span>
						{#if item.created_at}<time class="shrink-0" datetime={new Date(item.created_at * 1000).toISOString()}>{time.format(item.created_at * 1000)}</time>{/if}
						{#if editable && item.user_id === $user?.id}
							<button type="button" aria-label={$i18n.t('Delete annotation')} title={$i18n.t('Delete annotation')} disabled={pending}
								class="rounded-md p-1 hover:bg-gray-100 dark:hover:bg-gray-800" on:click={() => mutate(item)}><Trash2 size={15} /></button>
						{/if}
					</div>
					<button type="button" title={$i18n.t('Selected text')} on:click={() => locate(item)}
						class="my-1 line-clamp-2 w-full break-words border-l-2 border-amber-500 pl-2 text-left text-xs text-gray-600 hover:underline dark:border-amber-400 dark:text-gray-300">{item.quote}</button>
					{#if at === null}<p class="mb-1 text-xs text-gray-500 dark:text-gray-400">{$i18n.t('This text is no longer in the current version')}</p>{/if}
					<p class="whitespace-pre-wrap break-words">{item.content}</p>
				</li>
			{/each}
		</ul>
	{:else if !error}<p class="py-1 text-xs text-gray-500 dark:text-gray-400">{$i18n.t('No annotations yet')}</p>{/if}
</section>
