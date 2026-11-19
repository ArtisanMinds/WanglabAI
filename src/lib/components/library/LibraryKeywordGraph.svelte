<script lang="ts">
	import { getContext, onMount } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import type { EChartsType } from 'echarts/core';
	import type { LibraryGroupStats } from '$lib/apis/library';

	export let keywords: LibraryGroupStats['keywords'];
	export let edges: NonNullable<LibraryGroupStats['keyword_edges']>;
	const i18n = getContext<Writable<I18n>>('i18n');
	let element: HTMLDivElement;
	let chart: EChartsType | undefined;
	let width = 0;
	$: height = Math.max(130, Math.ceil(keywords.length / 2) * 28);
	$: nodes = keywords.map((keyword, index) => {
		const right = index % 2 === 1;
		const name = ($i18n.language.startsWith('zh') && keyword.translation) || keyword.name;
		return { id: keyword.name, name, value: keyword.count, x: right ? width * .36 : 0, y: Math.floor(index / 2) * 28,
			symbolSize: 7 + Math.min(7, Math.sqrt(keyword.count)),
			label: { position: right ? 'right' : 'left', width: Math.max(40, width * .31 - 12) } };
	});
	$: if (chart && width && height) {
		chart.resize({ width, height });
		chart.setOption({
			animation: false, tooltip: { trigger: 'item', renderMode: 'richText', confine: true },
			series: [{ type: 'graph', layout: 'none', left: '32%', right: '32%', top: 14, bottom: 14,
				data: nodes, links: edges.map((edge) => ({ ...edge, value: edge.count,
					lineStyle: { width: Math.min(4, 1 + Math.log2(edge.count)) } })),
				itemStyle: { color: '#479a98' }, lineStyle: { color: '#86afbb', opacity: .55, curveness: .12 },
				label: { show: true, overflow: 'truncate', fontSize: 11, color: getComputedStyle(element).color },
				emphasis: { focus: 'adjacency', lineStyle: { opacity: 1 } }
			}]
		}, true);
	}
	onMount(() => {
		let active = true;
		void import('$lib/utils/echarts').then((core) => {
				if (!active) return;
				chart = core.init(element);
			});
		return () => { active = false; chart?.dispose(); };
	});
</script>

<div class="min-h-0 flex-1 overflow-y-auto">
	<div bind:this={element} bind:clientWidth={width} style:height={`${height}px`} class="w-full text-gray-700 dark:text-gray-300"
		role="img" aria-label={`${$i18n.t('Keyword co-occurrence')} · ${nodes.map((node) => node.name).join(', ')}`}></div>
</div>
