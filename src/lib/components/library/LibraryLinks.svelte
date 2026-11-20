<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext } from 'svelte';
	import { toast } from 'svelte-sonner';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import Link from '$lib/components/icons/Link.svelte';
	import Trash from '$lib/components/icons/GarbageBin.svelte';
	import { addPaperLink, deletePaperLink, getPaper, type LibraryLink } from '$lib/apis/library';
	const i18n = getContext<Writable<I18n>>('i18n');

	export let paperId: string;
	let links: LibraryLink[] = [];
	let linkUrl = '';
	let busy = '';
	let loadedFor = '';
	$: if (paperId !== loadedFor) void load();
	const message = (reason: unknown) => $i18n.t(reason instanceof Error ? reason.message : String(reason));

	async function load() {
		loadedFor = paperId;
		try { links = ((await getPaper(localStorage.token, paperId)).metadata?.links ?? []) as LibraryLink[]; }
		catch (reason) { toast.error(message(reason)); }
	}
	async function run(name: string, work: () => Promise<void>) {
		if (busy) return;
		busy = name;
		try { await work(); } catch (reason) { toast.error(message(reason)); } finally { busy = ''; }
	}
	const addLink = () => run('link', async () => {
		const result = await addPaperLink(localStorage.token, paperId, linkUrl.trim());
		links = result.links; linkUrl = '';
	});
	const removeLink = (link: LibraryLink) => run('remove', async () => {
		links = (await deletePaperLink(localStorage.token, paperId, link.id)).links as LibraryLink[];
	});
	const field = 'w-full rounded-lg bg-gray-50 px-3 py-1.5 text-sm outline-none dark:bg-gray-850';
</script>

<section class="mt-5 space-y-2 border-t border-gray-100 pt-4 text-sm dark:border-gray-850">
	<div class="text-xs font-medium text-gray-500">{$i18n.t('Related links')}</div>
	{#each links as link (link.id)}
		<div class="flex items-start gap-2 rounded-lg border border-gray-100 p-2.5 dark:border-gray-850">
			<Link className="mt-0.5 size-3.5 shrink-0 text-gray-400" />
			<div class="min-w-0 flex-1">
				<a class="line-clamp-2 text-sm hover:underline" href={link.url} target="_blank" rel="noopener noreferrer">{link.title}</a>
			</div>

			<Tooltip content={$i18n.t('Remove link')}><button class="shrink-0 rounded-lg p-1 text-gray-400 hover:bg-gray-100 dark:hover:bg-gray-850" aria-label={$i18n.t('Remove link')} disabled={Boolean(busy)} on:click={() => removeLink(link)}><Trash className="size-3.5" /></button></Tooltip>
		</div>
	{/each}
	<form class="flex items-center gap-2" on:submit|preventDefault={addLink}>
		<input class="{field} text-xs" bind:value={linkUrl} type="url" placeholder={$i18n.t('URL')} aria-label={$i18n.t('URL')} />
		<button class="flex shrink-0 items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs hover:bg-gray-100 disabled:opacity-50 dark:hover:bg-gray-850" disabled={Boolean(busy) || !linkUrl.trim()}>{#if busy === 'link'}<Spinner className="size-3" />{/if}{$i18n.t('Add')}</button>
	</form>
</section>
