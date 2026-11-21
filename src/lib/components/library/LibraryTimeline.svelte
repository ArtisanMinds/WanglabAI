<script lang="ts">
	import { getContext, onMount, tick } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	const i18n = getContext<Writable<I18n>>('i18n');
	export let days: { day: string; count: number }[] = [];
	export let onSeek: (day: string, offset: number) => Promise<void>;
	export let onLoadMore: () => void;
	export let canLoadMore = false;
	export let busy = false;
	let content: HTMLElement;
	let rail: HTMLElement;
	let active = '';
	let generation = 0;
	let pinnedDay = '';
	let pinnedAt = -1;
	let marks: HTMLElement[] = [];
	function offsets(items: typeof days) {
		let offset = 0;
		return items.map(item => {
			const start = offset;
			offset += item.count;
			return { ...item, start };
		});
	}
	$: dates = offsets(days);
	$: monthFormat = new Intl.DateTimeFormat($i18n.language || 'zh-CN', {month:'short', timeZone:'Asia/Shanghai'});
	$: yearFormat = new Intl.DateTimeFormat($i18n.language || 'zh-CN', {year:'numeric', timeZone:'Asia/Shanghai'});
	$: dayFormat = new Intl.DateTimeFormat($i18n.language || 'zh-CN', {day:'numeric', timeZone:'Asia/Shanghai'});
	$: activeMonth = (active || dates[0]?.day || '').slice(0, 7);
	function dateOf(day: string) { return new Date(day + 'T12:00:00+08:00'); }
	function synchronize() {
		if (pinnedDay && Math.abs(content.scrollTop - pinnedAt) < 2 && marks.some(mark => mark.dataset.libraryDay === pinnedDay)) return;
		pinnedDay = '';
		const top = content.getBoundingClientRect().top + 4;
		let day = marks[0]?.dataset.libraryDay;
		for (const mark of marks) {
			if (mark.getBoundingClientRect().top > top) break;
			day = mark.dataset.libraryDay;
		}
		if (!day || day === active) return;
		active = day;
		void tick().then(() => reveal(day));
	}
	function reveal(day: string) {
		const button = rail?.querySelector<HTMLElement>(`[data-date="${day}"]`);
		if (button && (button.offsetTop < rail.scrollTop || button.offsetTop + button.offsetHeight > rail.scrollTop + rail.clientHeight))
			rail.scrollTop = Math.max(0, button.offsetTop - rail.clientHeight / 2);
	}
	async function jump(day: string, offset: number) {
		const request = ++generation;
		pinnedDay = day;
		await onSeek(day, offset);
		await tick();
		if (request !== generation) return;
		const mark = content.querySelector<HTMLElement>(`[data-library-day="${day}"]`);
		if (!mark) { pinnedDay = ''; synchronize(); return; }
		content.scrollTop += mark.getBoundingClientRect().top - content.getBoundingClientRect().top;
		pinnedDay = day;
		pinnedAt = content.scrollTop;
		active = day;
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
		{#each dates as item, i (item.day)}
			{#if !i || dates[i-1].day.slice(0,4) !== item.day.slice(0,4)}<div class="px-2 pb-1 pt-3 text-xs font-semibold">{yearFormat.format(dateOf(item.day))}</div>{/if}
			{#if !i || dates[i-1].day.slice(0,7) !== item.day.slice(0,7)}
				<button type="button" aria-expanded={activeMonth === item.day.slice(0,7)} aria-label={item.day.slice(0,7)}
					class="w-full rounded-md px-2 py-1 text-left text-xs font-medium hover:bg-gray-50 dark:hover:bg-gray-850"
					on:click={() => jump(item.day,item.start)}>{monthFormat.format(dateOf(item.day))}</button>
			{/if}
			{#if activeMonth === item.day.slice(0,7)}
			<button type="button" data-date={item.day} aria-label={item.day + ' · ' + $i18n.t('{{count}} papers',{count:item.count})} aria-current={active === item.day ? 'date' : undefined}
				class="date flex w-full items-center justify-between gap-1 rounded-lg px-2 py-1.5 text-xs tabular-nums text-gray-500 hover:bg-gray-50 dark:hover:bg-gray-850"
				on:click={() => jump(item.day,item.start)}><time datetime={item.day}>{dayFormat.format(dateOf(item.day))}</time><span>{item.count}</span></button>
			{/if}
		{/each}
	</nav>
	<section aria-label={$i18n.t('Papers')} class="min-h-0 min-w-0 overflow-y-auto overscroll-contain pb-3" bind:this={content} on:scroll={synchronize}>
		<slot />
		{#if canLoadMore && !busy}<button use:observeMore type="button" class="mt-2 rounded-md p-2 text-xs text-gray-500 hover:underline" on:click={onLoadMore}>{$i18n.t('Load more')}</button>{/if}
	</section>
</div>
<style>
	.timeline { display: grid; grid-template-columns: clamp(5.25rem,12%,8rem) minmax(0,1fr); gap: clamp(8px,2%,24px); min-height: 0; height: 100%; flex: 1; }
	.date { position: relative; padding-left: 13px; }
	.date::before { content: ''; position: absolute; left: 4px; top: 0; bottom: 0; border-left: 1px solid rgb(128 128 128 / .27); }
	.date[aria-current='date']::after { content: ''; position: absolute; left: 2px; top: calc(50% - 2px); width: 5px; height: 5px; border-radius: 50%; background: currentColor; }
	.date[aria-current='date'] { color: inherit; background: rgb(128 128 128 / .12); font-weight: 600; }
</style>
