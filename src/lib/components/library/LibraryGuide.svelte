<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext, onDestroy } from 'svelte';
	import { toast } from 'svelte-sonner';
	import { getModels } from '$lib/apis';
	import {
		cancelLibraryJob, getGuideStatus,
		type LibraryGuideStatus, type LibraryJob, type LibrarySettings, type LibraryPaper
	} from '$lib/apis/library';
	import { libraryConversationReadiness } from '$lib/utils/libraryConversation';
	import { libraryTaskError } from '$lib/utils/library';
	import { libraryGuideRetry, libraryGuideText } from '$lib/utils/libraryGuide';
	import Modal from '$lib/components/common/Modal.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Sparkles from '$lib/components/icons/Sparkles.svelte';
	import LibraryBudgetDialog from './LibraryBudgetDialog.svelte';
	import LibraryGuideStartDialog from './LibraryGuideStartDialog.svelte';
	import LibraryUsage from './LibraryUsage.svelte';

	export let paperId: string;
	export let paper: LibraryPaper | null = null;
	$: readiness = libraryConversationReadiness(paper, jobs);
	export let settings: LibrarySettings | null = null;
	export let jobs: LibraryJob[] = [];
	export let onStarted: () => Promise<void> | void = () => {};
	export let onJump: (page: number) => void = () => {};
	export let retrying = false;
	export let onRetry: (jobId: string) => void;
	const i18n = getContext<Writable<I18n>>('i18n');

	let status: LibraryGuideStatus | null = null;
	let modelNames: Record<string, string> = {};
	let controller: AbortController | null = null;
	let showBudget = false;
	// Starting always goes through the dialog: model, language and term tables for this run.
	let showStart = false;
	let startPages: number[] | null = null;
	function openStart(pages: number[] | null = null) { startPages = pages; showStart = true; }
	async function started(value: LibrarySettings) { settings = value; await onStarted(); }

	$: running = jobs.find((job) => job.kind === 'guide' && ['queued', 'running'].includes(job.status)) ?? null;
	$: latest = jobs.find((job) => job.kind === 'guide') ?? status?.job;
	$: failed = latest?.status === 'failed' ? latest : null;
	$: retry = libraryGuideRetry(failed, paper?.page_count);
	$: graphRunning = jobs.find((job) => job.kind === 'index' && ['queued', 'running'].includes(job.status)) ?? null;
	$: progress = (running?.result ?? {}) as { stage?: string; done?: number[]; failed?: number[]; total?: number; cost?: number };
	$: revision = jobs.filter((job) => ['guide', 'index'].includes(job.kind)).map((job) => `${job.id}:${job.status}`).join('|');
	// A new PDF version is priced again once its text and page count are extracted.
	$: preparing = jobs.some((job) => ['parse', 'recognize'].includes(job.kind) && ['queued', 'running'].includes(job.status));
	$: void load(revision, paper?.source_version);
	$: guideModel = status?.guide?.model_id ?? '';
	$: guideModelLabel = modelNames[guideModel] ?? guideModel;
	$: displayUsage = running ? progress : status?.job?.result;
	$: current = Boolean(status?.guide && status.guide.source_version === paper?.source_version);

	getModels(localStorage.token).then((catalog) => {
		modelNames = Object.fromEntries(catalog.map((item) => [item.id, item.name || item.id]));
	}).catch(() => {});

	async function load(..._: unknown[]) {
		controller?.abort(); const request = new AbortController(); controller = request;
		try { status = await getGuideStatus(localStorage.token, paperId, null, request.signal); }
		catch (reason) { if (!request.signal.aborted) toast.error(reason instanceof Error ? reason.message : String(reason)); }
	}
	let warnedJob = '';
	$: if (status?.job?.status === 'failed' && status.job.error === 'insufficient_credit' && warnedJob !== status.job.id) {
		warnedJob = status.job.id; showBudget = true;
	}
	async function cancel() {
		if (!running) return;
		try { await cancelLibraryJob(localStorage.token, running.id); await onStarted(); }
		catch (reason) { toast.error(reason instanceof Error ? reason.message : String(reason)); }
	}
	const pageList = (pages: number[]) => pages.map((index) => index + 1).join(', ');
	onDestroy(() => controller?.abort());
</script>

<div class="space-y-4 p-4 text-sm">
	{#if running}
		<section class="space-y-3" aria-live="polite">
			<div class="flex items-center gap-2"><Spinner className="size-3.5" /><span class="font-medium">{$i18n.t(running.status === 'queued' ? 'Queued' : progress.stage === 'paper' ? 'Writing the record, summary and guide' : progress.stage === 'references' ? 'Collecting reference abstracts' : 'Reading and translating pages')}</span>
				<button class="ml-auto text-xs text-gray-500 hover:text-gray-900 dark:hover:text-gray-100" on:click={cancel}>{$i18n.t('Cancel')}</button></div>
			{#if progress.total}
				<div class="grid grid-cols-[repeat(auto-fill,minmax(18px,1fr))] gap-1" role="img" aria-label={$i18n.t('{{done}} of {{total}} pages done', { done: progress.done?.length ?? 0, total: progress.total })}>
					{#each Array.from({ length: progress.total }, (_, index) => index) as index}
						<span class="h-[18px] rounded-[4px] {progress.done?.includes(index) ? 'bg-emerald-500/80' : progress.failed?.includes(index) ? 'bg-red-400/80' : 'bg-gray-100 dark:bg-gray-800'}" title={$i18n.t('Reading page {{number}}', { number: index + 1 })}></span>
					{/each}
				</div>
				<div class="text-xs text-gray-500">{$i18n.t('{{done}} of {{total}} pages done', { done: progress.done?.length ?? 0, total: progress.total })}</div>
			{/if}
		</section>
	{:else if graphRunning}
		<p class="flex items-center gap-2 text-xs text-gray-500" aria-live="polite"><Spinner className="size-3" />{$i18n.t('Building the knowledge graph for research')}</p>
	{/if}

	{#if failed && retry && !running}
		<div class="flex flex-wrap items-center gap-2 text-xs">
			<p class="text-red-500" role="alert">{$i18n.t(retry.message)}</p>
			<button type="button" class="flex items-center gap-1.5 rounded-lg bg-gray-100 px-2.5 py-1 disabled:opacity-50 dark:bg-gray-850"
				disabled={preparing || retrying} on:click={() => onRetry(failed.id)}>
				{#if retrying}<Spinner className="size-3" />{/if}{$i18n.t(retry.label)}
			</button>
		</div>
	{/if}

	{#if status?.guide && !running}
		{#if !retry && status.guide.failed_pages?.length}
			<div class="flex flex-wrap items-center gap-2 text-xs text-gray-600 dark:text-gray-300"><span>{$i18n.t('Pages {{pages}} are not finished', { pages: pageList(status.guide.failed_pages) })}</span>
				<button class="rounded-lg bg-gray-100 px-2.5 py-1 dark:bg-gray-850" disabled={preparing} on:click={() => openStart(status?.guide?.failed_pages ?? null)}>{$i18n.t('Retry these pages')}</button></div>
		{/if}
		{#if status.summary}<section class="space-y-1.5"><h3 class="text-xs font-medium text-gray-500">{$i18n.t('Summary')}</h3><p class="leading-7">{@render guideText(status.summary)}</p></section>{/if}
		{#each status.guide.sections as section}
			<section class="space-y-1.5"><h3 class="text-xs font-medium text-gray-500">{section.title}</h3>
				<p class="whitespace-pre-wrap leading-7">{@render guideText(section.content)}</p></section>
		{/each}
	{/if}

	{#if !running && !retry}
		<section class="space-y-3">
			{#if !status?.guide}<p class="text-xs leading-relaxed text-gray-500">{$i18n.t('One run reads every page image, translates it, writes the paper information, a summary and a reading guide, lists figures, tables and references, and builds the knowledge graph.')}</p>{/if}
			<div class="flex min-w-0 items-center gap-3">
				{#if current}<button class="shrink-0 text-xs text-gray-500 hover:text-gray-900 disabled:opacity-50 dark:hover:text-gray-100" disabled={preparing} on:click={() => openStart()}>{$i18n.t('Run AI guide again')}</button>
				{:else}<button class="flex shrink-0 items-center gap-1.5 rounded-lg bg-gray-900 px-3 py-1.5 text-xs text-white transition hover:bg-gray-800 disabled:opacity-50 dark:bg-white dark:text-gray-900 dark:hover:bg-gray-100" disabled={preparing} on:click={() => openStart()}><Sparkles className="size-3.5" />{$i18n.t(status?.guide ? 'Run AI guide again' : 'Start AI guide')}</button>{/if}
				{#if preparing}<span class="flex items-center gap-1.5 text-xs text-gray-500"><Spinner className="size-3" />{$i18n.t('Extracting the PDF text. The AI guide can start when it finishes.')}</span>
				{:else if guideModelLabel}<span class="truncate text-xs text-gray-400" title={guideModelLabel}>{$i18n.t('By {{model}}', { model: guideModelLabel })}</span>{/if}
			</div>
		</section>
	{/if}
	{#if failed && !running && !retry}
		<div class="flex flex-wrap items-center gap-2 text-xs"><p class="text-red-500" role="alert">{$i18n.t(libraryTaskError(failed.error))}</p>
			<button class="rounded-lg bg-gray-100 px-2.5 py-1 dark:bg-gray-850" disabled={preparing} on:click={() => openStart()}>{$i18n.t('Retry')}</button></div>
	{/if}
	{#if paper?.parse_version}<section class="border-t border-gray-100 pt-3 dark:border-gray-800"><h3 class="mb-2 text-xs font-medium text-gray-500">{$i18n.t('Prepared data')}</h3><dl class="space-y-1.5 text-xs">{#each readiness as item}<div class="flex items-center justify-between gap-3"><dt class="text-gray-500">{$i18n.t(item.label)}</dt><dd class:text-emerald-600={item.state === 'ready'} class="tabular-nums">{$i18n.t(item.statusLabel)}{#if item.total !== undefined} · {item.completed ?? 0}/{item.total}{/if}</dd></div>{/each}</dl></section>{/if}
	{#if displayUsage}
		<div class="flex justify-end border-t border-gray-100 pt-2 dark:border-gray-800"><LibraryUsage result={displayUsage} model={running?.model_id ?? status?.job?.model_id ?? ''} /></div>
	{/if}
</div>
<LibraryBudgetDialog bind:show={showBudget} balance={status?.balance ?? null} />
<Modal bind:show={showStart} size="sm">{#if showStart}<LibraryGuideStartDialog paperIds={[paperId]} pageIndices={startPages}
	subtitle={startPages ? $i18n.t('Pages {{pages}} are not finished', { pages: pageList(startPages) }) : ''} onClose={() => showStart = false} onStarted={started} />{/if}</Modal>

{#snippet guideText(text: string)}{#each libraryGuideText(text, paper?.page_count ?? status?.estimate.pages) as part}{#if part.pages}<span class="mx-0.5 inline-flex flex-wrap items-baseline gap-x-1 align-baseline">{#each part.pages as page, index}{#if index}<span aria-hidden="true" class="text-gray-400">–</span>{/if}<button type="button" class="whitespace-nowrap text-blue-700 underline decoration-dotted underline-offset-2 hover:decoration-solid dark:text-blue-300" on:click={() => onJump(page)}>{$i18n.t('Reading page {{number}}', { number: page })}</button>{/each}</span>{:else}{part.text}{/if}{/each}{/snippet}
