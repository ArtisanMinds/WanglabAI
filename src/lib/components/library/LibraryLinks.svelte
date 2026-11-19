<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext, onDestroy } from 'svelte';
	import { toast } from 'svelte-sonner';
	import dayjs from 'dayjs';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import Modal from '$lib/components/common/Modal.svelte';
	import Link from '$lib/components/icons/Link.svelte';
	import Trash from '$lib/components/icons/GarbageBin.svelte';
	import Sparkles from '$lib/components/icons/Sparkles.svelte';
	import BookOpen from '$lib/components/icons/BookOpen.svelte';
	import X from '$lib/components/icons/XMark.svelte';
	import {
		addPaperLink, cleanupLinkArticle, deletePaperLink, getPaper, getSavedLinkArticle, savedArticleImage,
		type LibraryLinkArticle, type LibrarySavedLink
	} from '$lib/apis/library';
	import { formatCredit } from '$lib/utils/subscription';
	const i18n = getContext<Writable<I18n>>('i18n');

	export let paperId: string;
	export let doi: string | null | undefined = undefined;
	let links: LibrarySavedLink[] = [];
	let linkUrl = '';
	let busy = '';
	let reading: { link: LibrarySavedLink; article: LibraryLinkArticle; justAdded: boolean; cost: number | null } | null = null;
	let showReader = false;
	let loadedFor = '';
	let imageUrls: Record<string, string> = {};
	let imageController: AbortController | null = null;
	$: articleMarkdown = Object.entries(imageUrls).reduce((text, [name, url]) =>
		text.split(`/api/v1/library/papers/${encodeURIComponent(paperId)}/links/${encodeURIComponent(reading?.link.id ?? '')}/images/${name}`).join(url),
		reading?.article.markdown || reading?.article.text || '');

	$: if (paperId !== loadedFor) void load();
	$: if (!showReader) { reading = null; clearImages(); }
	const matches = (link: LibrarySavedLink) => doi && link.dois?.length ? link.dois.includes(doi.toLowerCase()) : null;
	const message = (reason: unknown) => $i18n.t(reason instanceof Error ? reason.message : String(reason));

	async function load() {
		loadedFor = paperId;
		try { links = ((await getPaper(localStorage.token, paperId)).metadata?.links ?? []) as LibrarySavedLink[]; }
		catch (reason) { toast.error(message(reason)); }
	}
	async function run(name: string, work: () => Promise<void>) {
		if (busy) return;
		busy = name;
		try { await work(); } catch (reason) { toast.error(message(reason)); } finally { busy = ''; }
	}
	const addLink = () => run('link', async () => {
		const result = await addPaperLink(localStorage.token, paperId, linkUrl.trim());
		links = result.links as LibrarySavedLink[]; linkUrl = '';
		const link = result.link as LibrarySavedLink;
		if (doi && link.dois?.length && !link.dois.includes(doi.toLowerCase())) toast.info($i18n.t('The article mentions a different DOI from this paper. Check that it is the right article.'));
		if (link.kind === 'wechat') await open(link, true);
	});
	const removeLink = (link: LibrarySavedLink) => run('remove', async () => {
		links = (await deletePaperLink(localStorage.token, paperId, link.id)).links as LibrarySavedLink[];
	});
	async function open(link: LibrarySavedLink, justAdded = false) {
		const article = await getSavedLinkArticle(localStorage.token, paperId, link.id);
		reading = { link, article, justAdded, cost: null }; showReader = true;
		void loadImages(link.id, article.images ?? []);
	}
	function clearImages() {
		imageController?.abort(); imageController = null;
		Object.values(imageUrls).forEach((url) => URL.revokeObjectURL(url)); imageUrls = {};
	}
	async function loadImages(linkId: string, names: string[]) {
		clearImages(); const request = new AbortController(); imageController = request;
		const pending = [...new Set(names)];
		await Promise.all(Array.from({ length: Math.min(4, pending.length) }, async () => {
			while (pending.length && !request.signal.aborted) {
				const name = pending.shift()!;
				try {
					const url = await savedArticleImage(localStorage.token, paperId, linkId, name, request.signal);
					if (request.signal.aborted || reading?.link.id !== linkId) URL.revokeObjectURL(url);
					else imageUrls = { ...imageUrls, [name]: url };
				} catch { /* The stored article remains readable if one image is unavailable. */ }
			}
		}));
	}
	onDestroy(clearImages);
	const read = (link: LibrarySavedLink) => run('read', () => open(link));
	const cleanup = (restore = false) => run('cleanup', async () => {
		if (!reading) return;
		const result = await cleanupLinkArticle(localStorage.token, paperId, reading.link.id, restore);
		links = result.links;
		const link = links.find((item) => item.id === reading?.link.id) ?? reading.link;
		reading = { link, article: { ...reading.article, markdown: result.markdown, cleaned: result.cleaned, removed: result.removed },
			justAdded: false, cost: restore ? null : result.cost };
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
				<div class="mt-0.5 flex flex-wrap gap-x-2 text-xs text-gray-500">
					{#if link.kind === 'wechat'}<span>{$i18n.t('WeChat article')}</span>{/if}
					{#if link.account}<span>{link.account}</span>{/if}
					{#if link.published_at}<span>{dayjs(link.published_at * 1000).format('YYYY-MM-DD')}</span>{/if}
					{#if link.images}<span>{$i18n.t('{{count}} pictures', { count: link.images })}</span>{/if}
					{#if link.cleaned}<span>{$i18n.t('Ads removed')}</span>{/if}
					{#if matches(link) === true}<span class="text-emerald-600">{$i18n.t('DOI matches this paper')}</span>{:else if matches(link) === false}<span class="text-amber-600">{$i18n.t('Different DOI')}</span>{/if}
				</div>
			</div>
			{#if link.kind === 'wechat'}<button class="flex shrink-0 items-center gap-1 rounded-lg px-2 py-1 text-xs hover:bg-gray-100 disabled:opacity-50 dark:hover:bg-gray-850" disabled={Boolean(busy)} on:click={() => read(link)}>{#if busy === 'read'}<Spinner className="size-3" />{:else}<BookOpen className="size-3.5" />{/if}{$i18n.t('Read now')}</button>{/if}
			<Tooltip content={$i18n.t('Remove link')}><button class="shrink-0 rounded-lg p-1 text-gray-400 hover:bg-gray-100 dark:hover:bg-gray-850" aria-label={$i18n.t('Remove link')} disabled={Boolean(busy)} on:click={() => removeLink(link)}><Trash className="size-3.5" /></button></Tooltip>
		</div>
	{/each}
	<form class="flex items-center gap-2" on:submit|preventDefault={addLink}>
		<input class="{field} text-xs" bind:value={linkUrl} type="url" placeholder={$i18n.t('Paste a WeChat article or web link')} aria-label={$i18n.t('Paste a WeChat article or web link')} />
		<button class="flex shrink-0 items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs hover:bg-gray-100 disabled:opacity-50 dark:hover:bg-gray-850" disabled={Boolean(busy) || !linkUrl.trim()}>{#if busy === 'link'}<Spinner className="size-3" />{/if}{$i18n.t('Add')}</button>
	</form>
	{#if busy === 'link' && /mp\.weixin\.qq\.com/.test(linkUrl)}<p class="text-xs text-gray-400" aria-live="polite">{$i18n.t('Saving the article and its pictures…')}</p>{/if}
</section>

<Modal bind:show={showReader} size="lg">
	{#if reading}
		<article class="flex max-h-[85vh] flex-col">
			<header class="flex items-start gap-3 px-5 pb-3 pt-5">
				<div class="min-w-0 flex-1">
					<h2 class="text-base font-medium leading-snug">{reading.link.title}</h2>
					<p class="mt-1 flex flex-wrap gap-x-2 text-xs text-gray-500">{#if reading.link.account}<span>{reading.link.account}</span>{/if}{#if reading.link.published_at}<span>{dayjs(reading.link.published_at * 1000).format('YYYY-MM-DD')}</span>{/if}<a class="hover:underline" href={reading.link.url} target="_blank" rel="noopener noreferrer">{$i18n.t('Original page')}</a></p>
				</div>
				<button class="rounded-lg p-1.5 hover:bg-gray-100 dark:hover:bg-gray-850" aria-label={$i18n.t('Close')} on:click={() => showReader = false}><X className="size-4" /></button>
			</header>
			<div class="mx-5 mb-3 flex flex-wrap items-center gap-2 rounded-xl bg-gray-50 px-3 py-2 text-xs dark:bg-gray-850" aria-live="polite">
				{#if reading.article.cleaned}
					<span class="text-gray-600 dark:text-gray-300">{$i18n.t('{{count}} ad or boilerplate paragraphs removed', { count: reading.article.removed ?? 0 })}{#if reading.cost !== null} · {$i18n.t('Cost')} {formatCredit(reading.cost, 4)} {$i18n.t('Credit')}{/if}</span>
					<button class="ml-auto rounded-lg px-2 py-1 hover:bg-gray-100 disabled:opacity-50 dark:hover:bg-gray-800" disabled={Boolean(busy)} on:click={() => cleanup(true)}>{$i18n.t('Show as fetched')}</button>
				{:else}
					<span class="text-gray-600 dark:text-gray-300">{$i18n.t(reading.justAdded ? 'Saved with its pictures. Remove ads, follow prompts and unrelated footers with AI?' : 'Remove ads, follow prompts and unrelated footers with AI. Uses your credits.')}</span>
					<button class="ml-auto flex items-center gap-1.5 rounded-lg bg-gray-900 px-2.5 py-1 text-white disabled:opacity-50 dark:bg-white dark:text-gray-900" disabled={Boolean(busy)} on:click={() => cleanup()}>{#if busy === 'cleanup'}<Spinner className="size-3" />{:else}<Sparkles className="size-3.5" />{/if}{$i18n.t('Remove ads')}</button>
				{/if}
			</div>
			<div class="link-article min-h-0 flex-1 overflow-y-auto px-5 pb-5 text-sm leading-7">
				{#await import('$lib/components/chat/Messages/Markdown.svelte')}<Spinner className="size-4" />{:then module}<svelte:component this={module.default} id={`link-article-${reading.link.id}`} content={articleMarkdown} preview={true} />{/await}
			</div>
		</article>
	{/if}
</Modal>

<style>
	.link-article :global(img) { max-width: 100%; height: auto; margin: 0 auto; }
</style>
