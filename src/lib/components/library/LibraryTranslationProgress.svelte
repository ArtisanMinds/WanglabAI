<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext } from 'svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import type { LibraryTranslationProgress } from '$lib/apis/library';
	const i18n = getContext<Writable<I18n>>('i18n');
	export let progress: LibraryTranslationProgress | null | undefined;
	const labels: Record<string, string> = { translate: 'Translating', parse: 'Processing PDF', recognize: 'Recognizing text', embed: 'Preparing search', index: 'Preparing research', render: 'Exporting PDF', layout: 'Processing PDF' };
	$: job = progress?.active_job;
	$: percent = progress?.total ? Math.round(progress.completed / progress.total * 100) : 0;
</script>

{#if job}
	<span class="flex shrink-0 items-center gap-1.5 text-xs text-gray-500"><Spinner className="size-3" />{$i18n.t(labels[job.kind] ?? 'Processing PDF')}{#if job.total} {job.completed ?? 0}/{job.total}{/if}</span>
{:else if progress?.total && progress.completed}
	<span class="flex shrink-0 items-center gap-1.5 text-xs text-gray-500" title={$i18n.t('{{completed}} of {{total}} passages translated', { completed: progress.completed, total: progress.total })}>
		<span class="h-1 w-10 overflow-hidden rounded-full bg-gray-100 dark:bg-gray-800"><span class="block h-full rounded-full {percent >= 100 ? 'bg-emerald-500' : 'bg-gray-400'}" style:width={`${percent}%`}></span></span>
		<span class="tabular-nums">{percent >= 100 ? $i18n.t('Translated') : `${$i18n.t('Translated')} ${percent}%`}</span>
	</span>
{/if}
