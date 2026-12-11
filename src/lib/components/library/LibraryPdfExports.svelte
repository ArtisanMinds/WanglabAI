<script lang="ts">
	import { getContext, onMount, onDestroy } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import Download from '$lib/components/icons/ArrowDownTray.svelte';
	import { toast } from 'svelte-sonner';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import { libraryTaskError } from '$lib/utils/library';
	import { listArtifacts, listSavedTranslations, paperContentUrl, artifactPdfUrl, createLibraryJob, type LibraryArtifact, type LibraryJob } from '$lib/apis/library';

	export let paperId: string;
	export let title = '';
	export let filename = '';
	export let busy = false;
	export let revision = '';
	export let jobs: LibraryJob[] = [];
	export let onTranslate: () => void = () => {};
	export let onStarted: () => Promise<void>;
	const i18n = getContext<Writable<I18n>>('i18n');
	let exports: LibraryArtifact[] = [];
	let preparing = false;
	let downloading = '';
	let pending: { id: string; mode: 'mono' | 'dual' } | null = null;
	let needsTranslation = false;
	let error = '';
	$: failed = jobs.find((job) => job.status === 'failed');
	let controller: AbortController | null = null;
	let mounted = false;
	let disposed = false;
	$: if (mounted && paperId && revision !== undefined) void refresh();
	async function refresh() {
		controller?.abort(); const request = new AbortController(); controller = request;
		try {
			const data = await listArtifacts(localStorage.token, paperId, 'pdf_export', undefined, request.signal, 0, true);
			if (!request.signal.aborted) { exports = data.items; needsTranslation = false; }
		} catch (reason) { if (!request.signal.aborted) toast.error(String(reason)); }
	}
	$: if (pending) {
		const job = jobs.find(job => job.id === pending?.id);
		if (job?.status === 'completed') {
			const mode = pending.mode;
			const key = mode === 'mono' ? 'mono_key' : 'dual_key';
			const file = job.result?.[key];
			const artifact = typeof file === 'string' && exports.find(item => item.data[key] === file);
			if (artifact) { pending = null; void download(artifact, mode); }
		} else if (job?.status === 'failed' || job?.status === 'cancelled') {
			pending = null;
			error = job.status === 'failed' ? libraryTaskError(job.error) : 'Cancelled';
		}
	}
	async function prepare(mode: 'mono' | 'dual') {
		preparing = true; error = ''; needsTranslation = false; pending = null;
		try {
			const artifacts = await listSavedTranslations(localStorage.token, paperId);
			if (!artifacts.length) { needsTranslation = true; return; }
			const byBlock = new Map<string, LibraryArtifact>();
			for (const artifact of artifacts) if (artifact.data.block_id && !byBlock.has(artifact.data.block_id)) byBlock.set(artifact.data.block_id, artifact);
			const job = await createLibraryJob(localStorage.token, paperId, 'render', null, { translation_artifact_ids: Array.from(byBlock.values(), (item) => item.id) });
			if (!disposed) { pending = { id: job.id, mode }; await onStarted(); }
		} catch (reason) { pending = null; error = reason instanceof Error ? reason.message : String(reason); }
		finally { preparing = false; }
	}
	async function download(artifact: LibraryArtifact | null, mode: 'mono' | 'dual' | 'original') {
		downloading = `${artifact?.id ?? paperId}:${mode}`;
		try {
			const response = await fetch(artifact && mode !== 'original' ? artifactPdfUrl(paperId, artifact.id, mode) : paperContentUrl(paperId), { headers: { Authorization: `Bearer ${localStorage.token}` } });
			if (!response.ok) throw new Error($i18n.t('Could not download PDF'));
			const url = URL.createObjectURL(await response.blob());
			const link = document.createElement('a'); link.href = url;
			link.download = mode === 'original' ? filename || `${title || 'paper'}.pdf` : `${title || 'paper'}-${mode}.pdf`; link.click();
			setTimeout(() => URL.revokeObjectURL(url), 1000);
		} catch (reason) { toast.error(reason instanceof Error ? reason.message : String(reason)); }
		finally { downloading = ''; }
	}
	onMount(() => { mounted = true; });
	onDestroy(() => { disposed = true; controller?.abort(); });
</script>

<div class="space-y-4 p-4 text-sm">
	<button class="flex items-center gap-2 rounded-xl bg-gray-100 px-3 py-2 disabled:opacity-50 dark:bg-gray-850" disabled={Boolean(downloading)} on:click={() => download(null, 'original')}><Download className="size-[15px]" />{$i18n.t('Download original')}</button>
	<div class="flex flex-wrap gap-2">{#each ['mono', 'dual'] as mode}<button class="flex items-center gap-2 rounded-xl bg-gray-900 px-3 py-2 text-white disabled:opacity-50 dark:bg-white dark:text-gray-900" disabled={busy || preparing || Boolean(downloading)} on:click={() => exports[0] ? download(exports[0], mode as 'mono' | 'dual') : prepare(mode as 'mono' | 'dual')}><Download  className="size-[15px]" />{$i18n.t(mode === 'mono' ? 'Translated PDF' : 'Bilingual PDF')}</button>{/each}</div>
	{#if busy || preparing}<div class="flex items-center gap-2 text-xs text-gray-500"><Spinner className="size-3.5" />{$i18n.t('Preparing your download')}</div>{/if}
	{#if needsTranslation}<div class="space-y-2"><p class="text-xs text-gray-500">{$i18n.t('Translate a page before exporting')}</p><button class="rounded-lg bg-gray-100 px-3 py-2 text-xs dark:bg-gray-850" on:click={onTranslate}>{$i18n.t('Translate')}</button></div>{/if}
	{#if error || (failed && !busy && !exports.length)}<p class="text-xs text-red-500" role="alert">{$i18n.t(error || libraryTaskError(failed?.error))}</p>{/if}
	{#if exports[0]?.data.status === 'partial'}<p class="text-xs text-gray-500">{$i18n.t('Some passages remain in the original language')}</p>{/if}
	{#if exports.length}<details class="space-y-3"><summary class="cursor-pointer text-xs text-gray-500">{$i18n.t('Saved PDFs')}</summary>{#each exports as artifact (artifact.id)}
		<div class="space-y-2 border-t border-gray-100 pt-3 dark:border-gray-850">
			<div class="flex items-center justify-between gap-2 text-xs text-gray-500"><time>{new Date(artifact.created_at * 1000).toLocaleString($i18n.language)}</time><span>{artifact.data.target_language === 'zh-CN' ? '简体中文' : artifact.data.target_language === 'en' ? 'English' : String(artifact.data.target_language ?? '')}</span></div>
			<div class="truncate text-xs text-gray-500">{artifact.model_id || String(artifact.data.model_id ?? '')}</div>
			<div class="flex flex-wrap gap-2">{#each ['mono', 'dual'] as mode}<button class="flex items-center gap-1.5 rounded-lg bg-gray-50 px-3 py-2 text-xs disabled:opacity-50 dark:bg-gray-850" disabled={Boolean(downloading)} on:click={() => download(artifact, mode as 'mono' | 'dual')}><Download  className="size-[14px]" />{$i18n.t(mode === 'mono' ? 'Translated PDF' : 'Bilingual PDF')}</button>{/each}</div>
		</div>
	{/each}<button disabled={busy || preparing} class="text-xs text-gray-500" on:click={() => prepare('dual')}>{$i18n.t('Update PDF with saved translations')}</button></details>{/if}
</div>

<style>
	button { transition: background-color .15s, filter .15s, opacity .15s; }
	button:hover:not(:disabled) { filter: brightness(.9); }
	button:active:not(:disabled) { filter: brightness(.82); }
	button:focus-visible { outline: 2px solid #6b7280; outline-offset: 2px; }
</style>
