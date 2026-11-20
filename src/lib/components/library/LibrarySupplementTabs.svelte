<script context="module" lang="ts">
	import type { LibrarySupplement } from '$lib/apis/library';

	export const categories = [
		{ id: 'data', label: 'Files', empty: 'No supplementary data' },
		{ id: 'videos', label: 'Videos', empty: 'No supplementary videos' },
		{ id: 'wechat', label: 'WeChat', empty: 'No WeChat articles' }
	] as const;
	export type SupplementTab = (typeof categories)[number]['id'];
	export const tabForItem = (item: LibrarySupplement): SupplementTab =>
		item.category === 'wechat' ? 'wechat' : item.kind === 'video' || item.kind === 'audio' ? 'videos' : 'data';
	export const isMediaFile = (file: File) => /^(video|audio)\//.test(file.type) ||
		/\.(mp4|webm|mov|m4v|ogv|mkv|avi|wmv|flv|mpg|mpeg|mp3|m4a|wav|ogg|oga|opus|aac|flac|weba)$/i.test(file.name);
</script>

<script lang="ts">
	import { getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';

	export let value: SupplementTab;
	export let tabs: SupplementTab[];
	export let loading = false;
	const i18n = getContext<Writable<I18n>>('i18n');
</script>

<SegmentedControl busy={loading}>
	{#each categories as category (category.id)}
		<button type="button" aria-pressed={value === category.id} on:click={() => value = category.id}>
			{$i18n.t(category.label)} <span class="tabular-nums">{loading ? '…' : tabs.filter((tab) => tab === category.id).length}</span>
		</button>
	{/each}
</SegmentedControl>
