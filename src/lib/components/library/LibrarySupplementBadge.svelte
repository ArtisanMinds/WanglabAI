<script context="module" lang="ts">
	import type { LibrarySupplement, LibrarySupplementKind, LibrarySupplementSummary } from '$lib/apis/library';
	import { tabForItem } from './LibrarySupplementTabs.svelte';
	import { formatFileSize } from '$lib/utils';
	/** In the server's order of kinds. */
	export const kindLabels: Record<LibrarySupplementKind, string> = {
		video: 'Videos', audio: 'Audio', image: 'Images', pdf: 'PDF', document: 'Documents',
		data: 'Data', archive: 'Archives', code: 'Code', other: 'Other'
	};
	/** Update counts and sizes from a successful file change. */
	export function summarize(items: LibrarySupplement[]): LibrarySupplementSummary | null {
		if (!items.length) return null;
		const tabs = { data: 0, videos: 0, wechat: 0 };
		const summary: LibrarySupplementSummary = { count: items.length, size: 0, tabs, kinds: {} };
		for (const item of items) {
			summary.size += item.size;
			tabs[tabForItem(item)]++;
			summary.kinds[item.kind] = (summary.kinds[item.kind] ?? 0) + 1;
		}
		return summary;
	}
	/** "Videos 2 · PDF 3 · Data 1 · 120 MB" */
	export const composition = (summary: Pick<LibrarySupplementSummary, 'kinds' | 'size'>, t: (key: string) => string) =>
		[...Object.entries(summary.kinds).map(([kind, count]) => `${t(kindLabels[kind as LibrarySupplementKind] ?? 'Other')} ${count}`),
			formatFileSize(summary.size)].join(' · ');
</script>

<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext } from 'svelte';
	import { Paperclip } from 'lucide-svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	const i18n = getContext<Writable<I18n>>('i18n');

	/** Attachment count with file composition on hover. */
	export let summary: LibrarySupplementSummary | null | undefined;
	export let onClick: (() => void) | undefined = undefined;
	$: label = summary ? composition(summary, $i18n.t) : '';
</script>

{#if summary?.count}
	{@const className = 'inline-flex h-5 shrink-0 items-center gap-1 rounded-md text-xs tabular-nums text-gray-400 hover:text-gray-700 dark:hover:text-gray-200'}
	<Tooltip content={label}>
		<button type="button" class={className} aria-label={`${$i18n.t('Supplementary materials')}: ${label}`} on:click={onClick}><Paperclip class="size-3" />{summary.count}</button>
	</Tooltip>
{/if}
