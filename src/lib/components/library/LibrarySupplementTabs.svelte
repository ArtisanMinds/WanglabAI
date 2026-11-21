<script context="module" lang="ts">
	import type { LibrarySupplement, LibrarySupplementCounts, LibrarySupplementSummary } from '$lib/apis/library';

	export const categories = [
		{ id: 'data', label: 'Files', empty: 'No supplementary data' },
		{ id: 'videos', label: 'Videos', empty: 'No supplementary videos' },
		{ id: 'wechat', label: 'WeChat', empty: 'No WeChat articles' }
	] as const;
	export type SupplementTab = (typeof categories)[number]['id'];
	export const tabForItem = (item: LibrarySupplement): SupplementTab =>
		item.category === 'wechat' ? 'wechat' : item.kind === 'video' || item.kind === 'audio' ? 'videos' : 'data';
	export function countTabs(tabs: SupplementTab[]): LibrarySupplementCounts {
		const counts = { data: 0, videos: 0, wechat: 0 };
		for (const tab of tabs) counts[tab]++;
		return counts;
	}
	export function groupItems(items: LibrarySupplement[]): Record<SupplementTab, LibrarySupplement[]> {
		const groups: Record<SupplementTab, LibrarySupplement[]> = { data: [], videos: [], wechat: [] };
		for (const item of items) groups[tabForItem(item)].push(item);
		return groups;
	}
	export const countsOf = (summary: LibrarySupplementSummary | null | undefined) =>
		summary === null ? countTabs([]) : summary?.tabs;
	export const isMediaFile = (file: File) => /^(video|audio)\//.test(file.type) ||
		/\.(mp4|webm|mov|m4v|ogv|mkv|avi|wmv|flv|mpg|mpeg|mp3|m4a|wav|ogg|oga|opus|aac|flac|weba)$/i.test(file.name);
</script>

<script lang="ts">
	import { getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';

	export let value: SupplementTab;
	export let counts: LibrarySupplementCounts | undefined;
	export let onSelect: (tab: SupplementTab) => void = () => {};
	export let loading = false;
	const i18n = getContext<Writable<I18n>>('i18n');
</script>

<SegmentedControl busy={loading && !counts}>
	{#each categories as category (category.id)}
		<button type="button" aria-pressed={value === category.id} on:click={() => { value = category.id; onSelect(value); }}>
			{$i18n.t(category.label)} <span class="tabular-nums">{counts?.[category.id] ?? '…'}</span>
		</button>
	{/each}
</SegmentedControl>
