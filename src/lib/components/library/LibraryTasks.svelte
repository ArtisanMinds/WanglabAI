<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext, onDestroy, onMount } from 'svelte';
	import { toast } from 'svelte-sonner';
	import dayjs from 'dayjs';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';
	import { cancelLibraryJob, listLibraryJobs, type LibraryJob } from '$lib/apis/library';
	import { libraryTaskError } from '$lib/utils/library';
	import { libraryGuideGraphBatches, libraryGuideStageLabel } from '$lib/utils/libraryGuide';
	import { formatCredit } from '$lib/utils/subscription';
	const i18n = getContext<Writable<I18n>>('i18n');
	const kinds: Record<string, string> = { translate: 'Translation', parse: 'Text extraction', recognize: 'Text recognition', embed: 'Search preparation', index: 'Knowledge index', render: 'PDF export', layout: 'Layout analysis', metadata: 'Paper details lookup', enrich: 'AI completion', guide: 'AI guide' };
	const statuses: Record<string, string> = { queued: 'Queued', running: 'Running', completed: 'Completed', failed: 'Failed', cancelled: 'Cancelled' };
	let jobs: LibraryJob[] = [];
	let activeOnly = true;
	let loading = true;
	let timer: ReturnType<typeof setTimeout> | null = null;
	let disposed = false;
	let generation = 0;
	async function load() {
		if (timer) clearTimeout(timer);
		const current = ++generation;
		try { const items = (await listLibraryJobs(localStorage.token, activeOnly)).items; if (current === generation) jobs = items; }
		catch (reason) { toast.error(String(reason)); }
		finally {
			if (current === generation) {
				loading = false;
				if (!disposed && jobs.some((job) => ['queued', 'running'].includes(job.status))) timer = setTimeout(load, 3000);
			}
		}
	}
	async function cancel(job: LibraryJob) {
		try { await cancelLibraryJob(localStorage.token, job.id); await load(); } catch (reason) { toast.error(String(reason)); }
	}
	onMount(load);
	onDestroy(() => { disposed = true; if (timer) clearTimeout(timer); });
</script>

<!-- One fixed height for both lists, so switching between them never resizes the dialog. -->
<div class="flex h-[min(32rem,70dvh)] flex-col gap-3 p-4 text-sm">
	<div class="shrink-0"><SegmentedControl><button aria-pressed={activeOnly} on:click={() => { if (!activeOnly) { activeOnly = true; loading = true; void load(); } }}>{$i18n.t('In progress')}</button><button aria-pressed={!activeOnly} on:click={() => { if (activeOnly) { activeOnly = false; loading = true; void load(); } }}>{$i18n.t('Recent')}</button></SegmentedControl></div>
	<div class="min-h-0 flex-1 overflow-y-auto">
	{#if loading}<div class="flex justify-center py-8"><Spinner /></div>
	{:else}
		{#each jobs as job (job.id)}
			{@const done = job.result?.done}
			{@const completed = Array.isArray(done) ? done.length : Number(job.result?.completed ?? 0)}
			{@const total = Number(job.result?.total ?? (Array.isArray(job.result?.pages) ? job.result.pages.length : 0))}
			{@const showCount = total > 0 && ['queued', 'running'].includes(job.status) && (job.kind !== 'guide' || job.result?.stage === 'pages')}
			{@const graphBatches = job.status === 'running' ? libraryGuideGraphBatches(job.result) : null}
			{@const cost = Number(job.result?.cost ?? 0)}
			<div class="flex items-center gap-3 border-b border-gray-100 py-2.5 dark:border-gray-850">
				<div class="min-w-0 flex-1">
					<a class="block truncate font-medium hover:underline" href={`/library/papers/${encodeURIComponent(job.paper_id)}`}>{job.paper_title}</a>
					<div class="mt-0.5 flex flex-wrap gap-x-3 text-xs text-gray-500"><span>{$i18n.t(kinds[job.kind] ?? job.kind)}</span><span class={job.status === 'failed' ? 'text-red-500' : ''}>{$i18n.t(job.kind === 'guide' && job.status === 'running' ? libraryGuideStageLabel(job.result?.stage) : statuses[job.status] ?? job.status)}</span>{#if showCount}<span class="tabular-nums">{completed}/{total}</span>{:else if graphBatches}<span class="tabular-nums">{$i18n.t('Extracted {{done}} of {{total}} batches', graphBatches)}</span>{/if}{#if cost > 0}<span class="tabular-nums">{$i18n.t('Cost')} {formatCredit(cost, 4)}</span>{/if}<span>{dayjs((job.updated_at ?? job.created_at) * 1000).format('MM-DD HH:mm')}</span></div>
					{#if job.status === 'failed' && job.error}<p class="mt-0.5 truncate text-xs text-gray-500" title={$i18n.t(libraryTaskError(job.error))}>{$i18n.t(libraryTaskError(job.error))}</p>{/if}
					{#if showCount}<div class="mt-1.5 h-1 overflow-hidden rounded-full bg-gray-100 dark:bg-gray-800"><div class="h-full rounded-full bg-gray-400" style:width={`${Math.round(completed / total * 100)}%`}></div></div>{/if}
				</div>
				{#if ['queued', 'running'].includes(job.status)}<button class="shrink-0 rounded-lg px-2.5 py-1 text-xs hover:bg-gray-100 dark:hover:bg-gray-850" on:click={() => cancel(job)}>{$i18n.t('Cancel')}</button>{/if}
			</div>
		{:else}<p class="py-8 text-center text-xs text-gray-500">{$i18n.t(activeOnly ? 'No tasks are running' : 'No recent tasks')}</p>{/each}
	{/if}
	</div>
</div>
