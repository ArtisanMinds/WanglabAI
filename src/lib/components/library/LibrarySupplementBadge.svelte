<script context="module" lang="ts">
	import type { LibrarySupplement, LibrarySupplementKind, LibrarySupplementSummary } from '$lib/apis/library';
	import { formatFileSize } from '$lib/utils';
	/** In the server's order of kinds. */
	export const kindLabels: Record<LibrarySupplementKind, string> = {
		video: 'Videos', audio: 'Audio', image: 'Images', pdf: 'PDF', document: 'Documents',
		data: 'Data', archive: 'Archives', code: 'Code', other: 'Other'
	};
	/** The server's summary of a list, kept current after changes (running if any runs, done when all are). */
	export function summarize(items: LibrarySupplement[]): LibrarySupplementSummary | null {
		if (!items.length) return null;
		const tracked = items.filter((item) => item.kind === 'pdf' && item.processing === 'index').map((item) => item.state);
		return {
			count: items.length, size: items.reduce((total, item) => total + item.size, 0),
			kinds: Object.fromEntries(Object.keys(kindLabels).map((kind) => [kind, items.filter((item) => item.kind === kind).length]).filter(([, count]) => count)),
			state: !tracked.length ? null : tracked.includes('running') ? 'running' : tracked.every((state) => state === 'done') ? 'done' : 'none'
		};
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
	const indexStyles: Record<string, readonly [string, string]> = {
		done: ['bg-emerald-500', 'Local index ready'],
		running: ['bg-amber-400', 'Indexing'],
		none: ['bg-gray-300 dark:bg-gray-600', 'Not indexed']
	};
	const i18n = getContext<Writable<I18n>>('i18n');

	/** Paperclip, count and one processing dot (space kept without one); nothing without supplementary materials. */
	export let summary: LibrarySupplementSummary | null | undefined;
	export let href: string | undefined = undefined;
	export let onClick: (() => void) | undefined = undefined;
	$: style = summary?.state ? indexStyles[summary.state] : null;
	$: label = summary ? [composition(summary, $i18n.t), style ? $i18n.t(style[1]) : ''].filter(Boolean).join(' · ') : '';
</script>

{#if summary?.count}
	{@const className = 'inline-flex h-5 shrink-0 items-center gap-1 rounded-md text-xs tabular-nums text-gray-400 hover:text-gray-700 dark:hover:text-gray-200'}
	<Tooltip content={label}>
		{#if href}<a {href} class={className} aria-label={`${$i18n.t('Supplementary materials')}: ${label}`}><Paperclip class="size-3" />{summary.count}<span class="size-1.5 rounded-full {style ? style[0] : 'invisible'}"></span></a>
		{:else}<button type="button" class={className} aria-label={`${$i18n.t('Supplementary materials')}: ${label}`} on:click={onClick}><Paperclip class="size-3" />{summary.count}<span class="size-1.5 rounded-full {style ? style[0] : 'invisible'}"></span></button>{/if}
	</Tooltip>
{/if}
