<script lang="ts">
	import { getContext, createEventDispatcher } from 'svelte';
	import { List, ListTree } from 'lucide-svelte';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	const i18n = getContext<Writable<I18n>>('i18n');
	export let view: 'list' | 'timeline' = 'list';
	const dispatch = createEventDispatcher<{ change: typeof view }>();
	function select(value: typeof view) {
		if (view === value) return;
		view = value;
		dispatch('change', value);
	}
</script>
<SegmentedControl>
	{#each ['list', 'timeline'] as value}
		{@const label = $i18n.t(value === 'list' ? 'List view' : 'Timeline')}
		<Tooltip content={label}><button type="button" aria-label={label} aria-pressed={view === value} on:click={() => select(value === 'list' ? 'list' : 'timeline')}>
			<svelte:component this={value === 'list' ? List : ListTree} size={15} />
		</button></Tooltip>
	{/each}
</SegmentedControl>
