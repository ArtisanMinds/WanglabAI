<script lang="ts">
	import { getContext, onMount, tick } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { v4 as uuidv4 } from 'uuid';
	import ChevronRight from '$lib/components/icons/ChevronRight.svelte';

	type TimelineDay = { day: string; count: number };
	type TimelineMonth = { key: string; count: number; days: (TimelineDay & { start: number })[] };

	const i18n = getContext<Writable<I18n>>('i18n');
	const timelineId = `library-timeline-${uuidv4()}`;
	export let days: TimelineDay[] = [];
	export let onSeek: (day: string, offset: number) => Promise<void>;
	export let onLoadMore: () => void;
	export let canLoadMore = false;
	export let busy = false;
	let content: HTMLElement;
	let rail: HTMLElement;
	let active = '';
	let monthExpanded: Record<string, boolean> = {};
	let generation = 0;
	let pinnedDay = '';
	let pinnedAt: number | null = null;
	let marks: HTMLElement[] = [];
	function groupDays(items: TimelineDay[]) {
		const groups: TimelineMonth[] = [];
		let offset = 0;
		for (const item of items) {
			const key = item.day.slice(0, 7);
			let month = groups.at(-1);
			if (month?.key !== key) {
				month = { key, count: 0, days: [] };
				groups.push(month);
			}
			month.days.push({ ...item, start: offset });
			month.count += item.count;
			offset += item.count;
		}
		return groups;
	}
	$: months = groupDays(days);
	$: monthFormat = new Intl.DateTimeFormat($i18n.language || 'zh-CN', {month:'short', timeZone:'Asia/Shanghai'});
	$: monthLabelFormat = new Intl.DateTimeFormat($i18n.language || 'zh-CN', {month:'short', year:'numeric', timeZone:'Asia/Shanghai'});
	$: yearFormat = new Intl.DateTimeFormat($i18n.language || 'zh-CN', {year:'numeric', timeZone:'Asia/Shanghai'});
	$: dayFormat = new Intl.DateTimeFormat($i18n.language || 'zh-CN', {day:'numeric', timeZone:'Asia/Shanghai'});
	$: activeMonth = months.find(month => active.startsWith(month.key))?.key ?? months[0]?.key;
	$: if (activeMonth && monthExpanded[activeMonth] === undefined)
		monthExpanded = { ...monthExpanded, [activeMonth]: true };

	function dateOf(day: string) { return new Date(day + 'T12:00:00+08:00'); }
	function synchronize() {
		if (pinnedDay && (pinnedAt === null || (Math.abs(content.scrollTop - pinnedAt) < 2 && marks.some(mark => mark.dataset.libraryDay === pinnedDay)))) return;
		pinnedDay = '';
		const top = content.getBoundingClientRect().top + 4;
		let day = marks[0]?.dataset.libraryDay;
		for (const mark of marks) {
			if (mark.getBoundingClientRect().top > top) break;
			day = mark.dataset.libraryDay;
		}
		if (day === active) return;
		setActive(day ?? '');
	}
	function setActive(day: string) {
		active = day;
		if (day) void tick().then(() => { if (day === active) reveal(day); });
	}
	function reveal(day: string) {
		const button = rail?.querySelector<HTMLElement>(`[data-date="${day}"]`);
		if (button && (button.offsetTop < rail.scrollTop || button.offsetTop + button.offsetHeight > rail.scrollTop + rail.clientHeight))
			rail.scrollTop = Math.max(0, button.offsetTop - rail.clientHeight / 2);
	}
	async function jump(day: string, offset: number) {
		const request = ++generation;
		pinnedDay = day;
		pinnedAt = null;
		try {
			await onSeek(day, offset);
			await tick();
			if (request !== generation) return;
			const mark = content.querySelector<HTMLElement>(`[data-library-day="${day}"]`);
			if (!mark) return;
			content.scrollTop += mark.getBoundingClientRect().top - content.getBoundingClientRect().top;
			pinnedAt = content.scrollTop;
			setActive(day);
		} finally {
			if (request === generation && pinnedAt === null) {
				pinnedDay = '';
				synchronize();
			}
		}
	}
	function observeMore(node: HTMLElement) {
		const observer = new IntersectionObserver(entries => {
			if (entries.some(entry => entry.isIntersecting) && canLoadMore && !busy) onLoadMore();
		}, { root: content, rootMargin: '0px 0px 100px' });
		observer.observe(node);
		return { destroy: () => observer.disconnect() };
	}
	onMount(() => {
		const measure = () => { marks = Array.from(content.querySelectorAll<HTMLElement>('[data-library-day]')); synchronize(); };
		const observer = new MutationObserver(measure);
		observer.observe(content, {childList:true, subtree:true});
		measure();
		return () => observer.disconnect();
	});
</script>
<div class="timeline">
	<nav bind:this={rail} aria-label={$i18n.t('Timeline')} class="relative min-h-0 overflow-y-auto overscroll-contain border-r border-gray-100 pr-2 dark:border-gray-850">
		{#each months as month, i (month.key)}
			{@const monthDate = dateOf(month.days[0].day)}
			{@const isExpanded = monthExpanded[month.key] === true}
			{@const datesId = `${timelineId}-${month.key}`}
			{#if !i || months[i-1].key.slice(0,4) !== month.key.slice(0,4)}
				<div class="px-2 pb-1 pt-3 text-xs font-semibold">{yearFormat.format(monthDate)}</div>
			{/if}
			<button type="button" aria-expanded={isExpanded} aria-controls={datesId} aria-label={monthLabelFormat.format(monthDate)}
				aria-description={$i18n.t('{{count}} papers',{count:month.count})}
				class="month flex w-full items-center gap-1 rounded-md px-1.5 py-1 text-left text-xs font-medium hover:bg-gray-50 focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 dark:hover:bg-gray-850"
				on:click={() => { monthExpanded = { ...monthExpanded, [month.key]: !isExpanded }; }}>
				<span class="min-w-0 flex-1 truncate">{monthFormat.format(monthDate)}</span>
				<span class="shrink-0 font-normal tabular-nums text-gray-500 dark:text-gray-400">{month.count}</span>
				<ChevronRight className="size-3 shrink-0 {isExpanded ? 'rotate-90' : ''}" />
			</button>
			<div id={datesId} hidden={!isExpanded}>
				{#if isExpanded}
					{#each month.days as item (item.day)}
						<button type="button" data-date={item.day} aria-label={item.day + ' · ' + $i18n.t('{{count}} papers',{count:item.count})} aria-current={active === item.day ? 'date' : undefined}
							class="date flex w-full items-center justify-between gap-1 rounded-lg px-2 py-1.5 text-xs tabular-nums text-gray-500 hover:bg-gray-50 dark:hover:bg-gray-850"
							on:click={() => jump(item.day,item.start)}><time datetime={item.day}>{dayFormat.format(dateOf(item.day))}</time><span>{item.count}</span></button>
					{/each}
				{/if}
			</div>
		{/each}
	</nav>
	<section aria-label={$i18n.t('Papers')} class="min-h-0 min-w-0 overflow-y-auto overscroll-contain pb-3" bind:this={content} on:scroll={synchronize}>
		<slot />
		{#if canLoadMore && !busy}<button use:observeMore type="button" class="mt-2 rounded-md p-2 text-xs text-gray-500 hover:underline" on:click={onLoadMore}>{$i18n.t('Load more')}</button>{/if}
	</section>
</div>
<style>
	.timeline { display: grid; grid-template-columns: clamp(5.75rem,12%,8rem) minmax(0,1fr); gap: clamp(8px,2%,24px); min-height: 0; height: 100%; flex: 1; }
	@media (max-width: 767px), (pointer: coarse) {
		.month { min-height: 44px; }
	}
	.date { position: relative; padding-left: 13px; }
	.date::before { content: ''; position: absolute; left: 4px; top: 0; bottom: 0; border-left: 1px solid rgb(128 128 128 / .27); }
	.date[aria-current='date']::after { content: ''; position: absolute; left: 2px; top: calc(50% - 2px); width: 5px; height: 5px; border-radius: 50%; background: currentColor; }
	.date[aria-current='date'] { color: inherit; background: rgb(128 128 128 / .12); font-weight: 600; }
</style>
