<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext } from 'svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import type { LibraryTranslationProgress } from '$lib/apis/library';
	const i18n = getContext<Writable<I18n>>('i18n');
	export let progress: LibraryTranslationProgress | null | undefined;
	export let activeOnly = false;
	const labels: Record<string, string> = { guide: 'AI guide', translate: 'Translating', parse: 'Processing PDF', recognize: 'Recognizing text', embed: 'Preparing search', index: 'Knowledge index', render: 'Exporting PDF', layout: 'Layout analysis', metadata:'Paper details lookup', enrich:'AI completion' };
	const stages: Record<string,string> = { pages:'Reading and translating pages', references:'Collecting reference abstracts', saving_pages:'Saving...', paper:'Writing the record, summary and guide' };
	$: job = progress?.active_job;
	$: percent = progress?.total ? Math.round(progress.completed / progress.total * 100) : 0;
</script>

{#if job}
	<span class="flex min-w-0 flex-wrap items-center gap-1.5 text-xs text-gray-500">
		{#if job.status === 'queued'}{$i18n.t('Queued')} · {$i18n.t(labels[job.kind] ?? 'Processing PDF')}
		{:else}<Spinner className="size-3" />{$i18n.t(stages[job.stage ?? ''] ?? labels[job.kind] ?? 'Processing PDF')}
			{#if job.total && (!job.stage || job.stage === 'pages')}<span class="tabular-nums">{job.completed ?? 0}/{job.total}</span>{/if}
		{/if}
	</span>
{:else if !activeOnly && progress?.total && progress.completed}
	<span class="flex shrink-0 items-center gap-1.5 text-xs text-gray-500" title={$i18n.t('{{completed}} of {{total}} passages translated', { completed: progress.completed, total: progress.total })}>
		<span class="h-1 w-10 overflow-hidden rounded-full bg-gray-100 dark:bg-gray-800"><span class="block h-full rounded-full {percent >= 100 ? 'bg-emerald-500' : 'bg-gray-400'}" style:width={`${percent}%`}></span></span>
		<span class="tabular-nums">{percent >= 100 ? $i18n.t('Translated') : `${$i18n.t('Translated')} ${percent}%`}</span>
	</span>
{/if}
