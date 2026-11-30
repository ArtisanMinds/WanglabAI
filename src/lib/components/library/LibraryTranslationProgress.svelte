<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext } from 'svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import type { LibraryTranslationProgress, LibraryWorkItem } from '$lib/apis/library';
	import { libraryTaskError } from '$lib/utils/library';
	import { libraryGuideGraphBatches, libraryGuideRetry, libraryGuideStageLabel } from '$lib/utils/libraryGuide';
	const i18n = getContext<Writable<I18n>>('i18n');
	export let progress: LibraryTranslationProgress | null | undefined = undefined;
	export let work: LibraryWorkItem | null | undefined = undefined;
	export let pageCount: number | null = null;
	export let retrying = false;
	export let onRetry: ((jobId: string) => void) | undefined = undefined;
	export let activeOnly = false;
	const labels: Record<string, string> = { guide: 'AI guide', translate: 'Translating', parse: 'Processing PDF', recognize: 'Recognizing text', embed: 'Preparing search', index: 'Knowledge index', render: 'Exporting PDF', layout: 'Layout analysis', metadata:'Paper details lookup', enrich:'AI completion' };
	$: job = work ?? progress?.active_job;
	$: graphBatches = job?.status === 'running' ? libraryGuideGraphBatches(job) : null;
	$: retry = job?.retry_job ? libraryGuideRetry(job.retry_job, pageCount) : null;
	$: pageTotal = job?.total ?? (job?.kind === 'guide' ? pageCount : null);
	$: percent = progress?.total ? Math.round(progress.completed / progress.total * 100) : 0;
</script>

{#if job?.status === 'failed'}
	<div class="mt-0.5 flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-xs">
		<span class="text-red-600 dark:text-red-400" role="status">{$i18n.t(retry?.message ?? libraryTaskError(job.error))}</span>
		{#if pageTotal && job.completed != null}<span class="tabular-nums text-gray-500">{job.completed}/{pageTotal}</span>{/if}
		{#if job.failed_pages?.length}<span class="text-gray-500">{$i18n.t('Pages {{pages}} are not finished', { pages: job.failed_pages.map(index => index + 1).join(', ') })}</span>{/if}
		{#if retry && job.retry_job && onRetry}
			{@const retryJob = job.retry_job}
			<button type="button" class="flex items-center gap-1 rounded-md px-1.5 py-0.5 text-gray-700 hover:bg-gray-100 disabled:opacity-50 dark:text-gray-200 dark:hover:bg-gray-850"
				disabled={retrying} on:click={() => onRetry?.(retryJob.id)}>{#if retrying}<Spinner className="size-3" />{/if}{$i18n.t(retry.label)}</button>
		{/if}
	</div>
{:else if job}
	<span class="flex min-w-0 flex-wrap items-center gap-1.5 text-xs text-gray-500" role="status">
		{#if job.status === 'queued'}{$i18n.t('Queued')} · {$i18n.t(labels[job.kind] ?? 'Processing PDF')}
		{:else}<Spinner className="size-3" />{$i18n.t(job.kind === 'guide' || job.stage === 'graph' ? libraryGuideStageLabel(job.stage) : labels[job.kind] ?? 'Processing PDF')}
		{/if}
		{#if graphBatches}<span class="tabular-nums">{$i18n.t('Extracted {{done}} of {{total}} batches', graphBatches)}</span>{/if}
		{#if pageTotal && (!job.stage || job.stage === 'pages')}
			<span class="tabular-nums" title={job.reused_pages ? $i18n.t('{{count}} reused free', { count: job.reused_pages }) : undefined}>
				{#if job.requested_total && job.retry_done != null}
					{$i18n.t('{{done}}/{{total}}, retry {{retryDone}}/{{retryTotal}}', { done: job.completed ?? 0, total: pageTotal, retryDone: job.retry_done, retryTotal: job.requested_total })}
				{:else}{job.completed ?? 0}/{pageTotal}{/if}
			</span>
		{/if}
	</span>
{:else if !activeOnly && progress?.not_required}
	<span class="text-xs text-gray-500">{$i18n.t('Original')}</span>
{:else if !activeOnly && progress?.total && progress.completed}
	<span class="flex shrink-0 items-center gap-1.5 text-xs text-gray-500" title={$i18n.t('{{completed}} of {{total}} passages translated', { completed: progress.completed, total: progress.total })}>
		<span class="h-1 w-10 overflow-hidden rounded-full bg-gray-100 dark:bg-gray-800"><span class="block h-full rounded-full {percent >= 100 ? 'bg-emerald-500' : 'bg-gray-400'}" style:width={`${percent}%`}></span></span>
		<span class="tabular-nums">{percent >= 100 ? $i18n.t('Translated') : `${$i18n.t('Translated')} ${percent}%`}</span>
	</span>
{/if}
