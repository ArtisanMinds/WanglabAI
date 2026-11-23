<script lang="ts">
	import { getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import dayjs from 'dayjs';
	import isoWeek from 'dayjs/plugin/isoWeek';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';
	import type { WeekPeriod } from '$lib/apis/library';
	const i18n = getContext<Writable<I18n>>('i18n');
	dayjs.extend(isoWeek);
	export let period: WeekPeriod = '1w';
	export let customStart = '', customEnd = '', rangeStart = '', rangeEnd = '';
	export let busy = false;
	const periods = [['1w', 'This week'], ['last_week', 'Last week'], ['4w', 'Last 4 weeks'], ['all', 'All time'], ['custom_weeks', 'Custom period']] as const;
	function weekValue(date: string) {
		const day = dayjs(date);
		return `${day.isoWeekYear()}-W${String(day.isoWeek()).padStart(2, '0')}`;
	}

	function choosePeriod(value: WeekPeriod) {
		// A custom range starts from the dates on screen.
		if (value === 'custom_weeks' && !customStart) {
			const today = new Date(Date.now() + 8 * 3600_000).toISOString().slice(0, 10);
			customStart = weekValue(rangeStart || today);
			customEnd = weekValue(rangeEnd || today);
		}
		period = value;
	}

</script>
<SegmentedControl busy={busy}>
	{#each periods as [value, label] (value)}
		<button type="button" aria-pressed={period === value} on:click={() => choosePeriod(value)}>{$i18n.t(label)}</button>
	{/each}
</SegmentedControl>
{#if period === 'custom_weeks' || (rangeStart && rangeEnd)}
<div class="flex items-center gap-1.5 text-xs text-gray-500 tabular-nums">
	{#if period === 'custom_weeks'}
		<input type="week" bind:value={customStart} max={customEnd || undefined} aria-label={$i18n.t('Start week')} class="w-32 rounded-lg bg-gray-50 px-2 py-1 text-gray-700 outline-none dark:bg-gray-850 dark:text-gray-200" />
		<span>–</span>
		<input type="week" bind:value={customEnd} min={customStart || undefined} aria-label={$i18n.t('End week')} class="w-32 rounded-lg bg-gray-50 px-2 py-1 text-gray-700 outline-none dark:bg-gray-850 dark:text-gray-200" />
	{:else if rangeStart && rangeEnd}
		<input type="date" value={rangeStart} disabled aria-label={$i18n.t('From')} class="w-32 rounded-lg bg-transparent px-2 py-1 text-gray-500" />
		<span>–</span>
		<input type="date" value={rangeEnd} disabled aria-label={$i18n.t('To')} class="w-32 rounded-lg bg-transparent px-2 py-1 text-gray-500" />
	{/if}
</div>
{/if}
