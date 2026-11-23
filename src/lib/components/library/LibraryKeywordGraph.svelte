<script lang="ts">
	import { getContext, onMount } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import type { EChartsType } from 'echarts/core';
	import type { LibraryGroupStats } from '$lib/apis/library';
	import X from 'lucide-svelte/icons/x';

	export let keywords: LibraryGroupStats['keywords'];
	export let edges: NonNullable<LibraryGroupStats['keyword_edges']>;
	const i18n = getContext<Writable<I18n>>('i18n');
	let graph: HTMLDivElement;
	let element: HTMLDivElement;
	let chart: EChartsType | undefined;
	let width = 0;
	let locked = '';
	let dark = false;
	$: if (locked && !keywords.some(keyword => keyword.name === locked)) locked = '';
	$: neighbors = new Set(edges.filter(edge => edge.source === locked || edge.target === locked).flatMap(edge => [edge.source, edge.target]));
	$: selectedKeyword = keywords.find(keyword => keyword.name === locked);
	$: height = Math.max(130, Math.ceil(keywords.length / 2) * 28);
	$: if (chart && width) chart.resize({ width, height });
	$: nodes = keywords.map((keyword, index) => {
		const right = index % 2 === 1;
		const name = ($i18n.language.startsWith('zh') && keyword.translation) || keyword.name;
		const selected = locked === keyword.name;
		const active = !locked || selected || neighbors.has(keyword.name);
		const opacity = active ? 1 : .22;
		return { id: keyword.name, name, value: keyword.count, x: right ? width * .36 : 0, y: Math.floor(index / 2) * 28,
			symbolSize: 7 + Math.min(7, Math.sqrt(keyword.count)) + (selected ? 3 : 0),
			itemStyle:{ opacity, borderWidth: selected ? 2 : 0, borderColor: dark ? '#93c5fd' : '#3b82f6' },
			label: { opacity, fontWeight: selected ? 'bold' : 'normal', position: right ? 'right' : 'left', width: Math.max(40, width * .31 - 12) } };
	});
	$: if (chart && width && height) {
		chart.setOption({
			animation: false,
			series: [{ type: 'graph', layout: 'none', left: '32%', right: '32%', top: 14, bottom: 14,
				data: nodes, links: edges.map((edge) => ({ ...edge, value: edge.count,
					lineStyle: { width: Math.min(4, 1 + Math.log2(edge.count)), opacity: !locked ? .45 : edge.source === locked || edge.target === locked ? .9 : .05 } })),
				itemStyle: { color: dark ? '#60a5fa' : '#3b82f6' }, lineStyle: { color: dark ? '#94a3b8' : '#cbd5e1', opacity: .45, curveness: .12 },
				label: { show: true, overflow: 'truncate', fontSize: 11, color: getComputedStyle(element).color },
				cursor: 'pointer', emphasis: { disabled: !!locked, focus: 'adjacency', lineStyle: { opacity: 1 } }
			}]
		});
	}
	onMount(() => {
		let active = true;
		const updateTheme = () => { dark = document.documentElement.classList.contains('dark'); };
		updateTheme();
		const observer = new MutationObserver(updateTheme);
		observer.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
		void import('$lib/utils/echarts').then((core) => {
			if (!active) return;
			chart = core.init(element);
			chart.on('click', event => {
				const key = event.dataType === 'node' ? keywords[event.dataIndex]?.name : '';
				locked = key && key !== locked ? key : '';
			});
			chart.getZr().on('click', event => { if (!event.target) locked = ''; });
		});
		return () => { active = false; observer.disconnect(); chart?.dispose(); };
	});
</script>

<svelte:window on:keydown={(event) => { if (locked && event.key === 'Escape') locked = ''; }}
	on:pointerdown={(event) => { if (locked && !event.composedPath().includes(graph)) locked = ''; }} />
<div bind:this={graph} class="relative min-h-0 flex-1 overflow-y-auto">
	{#if selectedKeyword}
		<div class="sticky top-0 z-10 flex h-0 justify-end pr-1">
			<button type="button" aria-label={$i18n.t('Clear selection')}
				class="inline-flex h-6 max-w-[70%] items-center gap-1 rounded-md border border-gray-200 bg-white px-1.5 text-xs dark:border-gray-700 dark:bg-gray-850"
				on:click={() => locked = ''}>
				<span class="truncate">{($i18n.language.startsWith('zh') && selectedKeyword.translation) || selectedKeyword.name} · {selectedKeyword.count}</span><X size={13} />
			</button>
		</div>
	{/if}
	<div bind:this={element} bind:clientWidth={width} style:height={`${height}px`} class="w-full text-gray-700 dark:text-gray-300"
		role="img" aria-label={`${$i18n.t('Keyword co-occurrence')} · ${nodes.map((node) => node.name).join(', ')}`}></div>
</div>
