<script lang="ts">
	import { getContext, onMount, onDestroy, tick } from 'svelte';
	import type { EChartsType } from 'echarts/core';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import { BILLING_CHART_COLORS } from '$lib/utils/billingStyle';
	import { formatTokenCount } from '$lib/utils/tokenEstimation';
	import { formatCredit, usageDailySeries, usageModelSlices, usageTokenParts, type UsageMetric } from '$lib/utils/subscription';

	export let usageWindow: any;
	export let now = Date.now() / 1000;
	export let selectedDay: number | null = null;
	export let usageMetric: UsageMetric = 'cost';
	const i18n = getContext<any>('i18n');
	$: periodDays = Math.max(1, (Math.min(now, Number(usageWindow?.end ?? 0)) - Number(usageWindow?.start ?? 0)) / 86400);
	$: dailyAverage = Number(usageWindow?.total_cost ?? 0) / periodDays;
	let echarts: typeof import('echarts/core') | null = null;
	let trendEl: HTMLDivElement;
	let modelEl: HTMLDivElement;
	let trendChart: EChartsType | null = null;
	let modelChart: EChartsType | null = null;
	let resizeObserver: ResizeObserver | null = null;
	let destroyed = false;

	// A clicked trend bar narrows the model split to that day; null shows the whole window.

	$: selectedDayData = selectedDay === null ? null : (usageWindow?.by_day?.[selectedDay] ?? null);
	$: usageDetail = selectedDayData ?? usageWindow;
	$: modelSlices = usageModelSlices(
		usageMetric === 'cost' ? usageDetail?.by_model : usageDetail?.by_model_metrics?.[usageMetric],
		$i18n.t('Other'),
		usageMetric
	);
	$: dailySeries = usageDailySeries(usageWindow?.by_day);
	$: trendValues = dailySeries[usageMetric === 'cost' ? 'costs' : usageMetric];
	$: metricLabel = $i18n.t(
		usageMetric === 'cost' ? 'Spend' : usageMetric === 'tokens' ? 'Billed tokens' : 'Requests'
	);
	$: tokenParts = usageTokenParts(usageDetail, {
		uncached_input_tokens: $i18n.t('Uncached input'),
		cache_read_tokens: $i18n.t('Cache reads'),
		output_tokens: $i18n.t('Output')
	});
	$: toolRows = usageDetail?.by_tool ?? [];
	$: toolCost = toolRows.reduce((sum: number, tool: any) => sum + Number(tool.cost ?? 0), 0);
	$: activeDays = Number(usageWindow?.active_days ?? 0);
	$: tokensPerRequest =
		Number(usageDetail?.token_requests ?? 0) > 0
			? Math.round(
					Number(usageDetail?.token_request_tokens ?? 0) / Number(usageDetail.token_requests)
				)
			: null;
	$: usageHasData = Number(usageWindow?.requests ?? 0) > 0;

	const selectDay = (index: number | null) => {
		selectedDay = index;
	};

	const formatUsageCost = (value: unknown): string => formatCredit(value, 4);
	const formatMetric = (value: unknown): string =>
		usageMetric === 'cost' ? formatUsageCost(value) : usageMetric === 'tokens' ? formatTokenCount(value) : count(value);
	const toolLabels: Record<string, string> = {
		web_search: 'Search',
		web_fetch: 'Fetch',
		web_research: 'Professional search',
		image: 'Image generation'
	};
	const toolLabel = (id: string): string => $i18n.t(toolLabels[id] ?? id);
	// Tooltips render text nodes so receipt-provided model names cannot become HTML.
	const chartTooltip = (lines: string[]) => {
		const element = document.createElement('div');
		for (const line of lines) {
			const row = document.createElement('div');
			row.textContent = line;
			element.appendChild(row);
		}
		return element;
	};
	const count = (value: unknown): string => Number(value ?? 0).toLocaleString($i18n.language);
	const formatUsagePercent = (value: unknown): string => {
		if (value === null || value === undefined) return '—';
		const percent = Number(value);
		return Number.isFinite(percent) ? `${(percent * 100).toFixed(1)}%` : '—';
	};
	const tokenBreakdown = (window: any): string =>
		`${formatTokenCount(window?.input_tokens)} / ${formatTokenCount(window?.output_tokens)}`;
	const dayTokens = (day: any): number =>
		Number(
			day?.tokens ??
				(day?.by_model ?? []).reduce(
					(total: number, model: any) => total + Number(model.tokens ?? 0),
					0
				)
		);
	const trendColor = BILLING_CHART_COLORS[0];

	const isDarkMode = (): boolean =>
		typeof document !== 'undefined' && document.documentElement.classList.contains('dark');

	const ensureChart = (element: HTMLDivElement | undefined, chart: EChartsType | null) => {
		if (chart && (!element || chart.getDom() !== element)) {
			chart.dispose();
			chart = null;
		}
		if (!echarts || !element) return chart;
		return chart ?? echarts.init(element);
	};

	const onTrendClick = (params: any) => {
		const index = Number(params?.dataIndex);
		if (Number.isInteger(index)) selectDay(selectedDay === index ? null : index);
	};

	const onTrendBackgroundClick = (event: any) => {
		if (!event?.target && selectedDay !== null) selectDay(null);
	};

	const drawUsageCharts = () => {
		if (!echarts || destroyed) return;
		const textColor = isDarkMode() ? '#9CA3AF' : '#6B7280';
		const borderColor = isDarkMode() ? '#374151' : '#F3F4F6';

		trendChart = ensureChart(trendEl, trendChart);
		modelChart = ensureChart(modelEl, modelChart);

		trendChart?.setOption(
			{
				animation: false,
				backgroundColor: 'transparent',
				color: BILLING_CHART_COLORS,
				tooltip: {
					trigger: 'axis',
					triggerOn: 'mousemove|click',
					axisPointer: { type: 'shadow' },
					formatter: (params: any) => {
						const item = Array.isArray(params) ? params[0] : params;
						const index = Number(item?.dataIndex ?? 0);
						const day = usageWindow?.by_day?.[index];
						return chartTooltip([
							day?.date ?? '',
							`${$i18n.t('Spend')}: ${formatUsageCost(day?.cost)}`,
							`${$i18n.t('Requests')}: ${count(day?.requests)}`,
							`${$i18n.t('Billed tokens')}: ${formatTokenCount(dayTokens(day))}`,
							`${$i18n.t('Input / output')}: ${tokenBreakdown(day)}`,
							`${$i18n.t('Cache hit rate')}: ${formatUsagePercent(day?.cache_hit_rate)}`
						]);
					}
				},
				grid: { left: 44, right: 12, top: 16, bottom: 28 },
				xAxis: {
					type: 'category',
					data: dailySeries.labels,
					axisLine: { lineStyle: { color: borderColor } },
					axisTick: { show: false },
					axisLabel: { fontSize: 10, color: textColor }
				},
				yAxis: {
					type: 'value',
					axisLine: { show: false },
					axisTick: { show: false },
					splitLine: { lineStyle: { color: borderColor, type: 'dashed' } },
					axisLabel: { fontSize: 10, color: textColor, formatter: usageMetric === 'tokens' ? formatTokenCount : undefined }
				},
				series: [
					{
						type: 'bar',
						data: trendValues.map((value, index) => ({
							value,
							itemStyle: { opacity: selectedDay === null || selectedDay === index ? 1 : 0.35 }
						})),
						barMaxWidth: 18,
						itemStyle: { borderRadius: [4, 4, 0, 0], color: trendColor }
					}
				]
			},
			true
		);
		trendChart?.off('click', onTrendClick);
		trendChart?.on('click', onTrendClick);
		trendChart?.getZr().off('click', onTrendBackgroundClick);
		trendChart?.getZr().on('click', onTrendBackgroundClick);
		trendChart?.resize();

		modelChart?.setOption(
			{
				animation: false,
				backgroundColor: 'transparent',
				color: BILLING_CHART_COLORS,
				tooltip: {
					trigger: 'item',
					formatter: (item: any) =>
						chartTooltip([
							item.name,
							`${metricLabel}: ${formatMetric(item.value)} (${item.percent}%)`,
							`${$i18n.t('Spend')}: ${formatUsageCost(item.data?.cost)}`,
							`${$i18n.t('Requests')}: ${count(item.data?.requests)}`,
							`${$i18n.t('Billed tokens')}: ${formatTokenCount(item.data?.tokens)}`,
							`${$i18n.t('Input / output')}: ${tokenBreakdown(item.data)}`,
							`${$i18n.t('Cache hit rate')}: ${formatUsagePercent(item.data?.cache_hit_rate)}`
						])
				},
				legend: {
					type: 'scroll',
					bottom: 0,
					left: 'center',
					textStyle: { fontSize: 11, color: textColor }
				},
				series: [
					{
						type: 'pie',
						data: modelSlices,
						radius: ['40%', '65%'],
						center: ['50%', '42%'],
						label: { show: false },
						itemStyle: { borderRadius: 6, borderColor, borderWidth: 2 }
					}
				]
			},
			true
		);
		modelChart?.resize();
	};

	$: if (echarts) {
		usageWindow;
		trendColor;
		usageHasData;
		modelSlices;
		dailySeries;
		trendValues;
		metricLabel;
		selectedDay;
		tick().then(drawUsageCharts);
	}

	const loadEcharts = async () => {
		const [core, charts, components, renderers] = await Promise.all([
			import('echarts/core'),
			import('echarts/charts'),
			import('echarts/components'),
			import('echarts/renderers')
		]);
		if (destroyed) return;
		core.use([
			charts.BarChart,
			charts.PieChart,
			components.TooltipComponent,
			components.GridComponent,
			components.LegendComponent,
			renderers.CanvasRenderer
		]);
		echarts = core;
		if (typeof ResizeObserver !== 'undefined') {
			resizeObserver = new ResizeObserver(() => {
				trendChart?.resize();
				modelChart?.resize();
			});
		}
	};

	$: if (resizeObserver && trendEl) resizeObserver.observe(trendEl);
	$: if (resizeObserver && modelEl) resizeObserver.observe(modelEl);

	onMount(() => { void loadEcharts().catch((error) => console.error(error)); });
	onDestroy(() => {
		destroyed = true;
		resizeObserver?.disconnect();
		trendChart?.dispose();
		modelChart?.dispose();
	});
</script>

<div class="space-y-3">
					<div class="grid grid-cols-2 md:grid-cols-3 gap-3">
						<div class="rounded-lg bg-gray-50/50 dark:bg-gray-850/30 p-2.5">
							<div class="text-xs text-gray-500 mb-1">{$i18n.t('Spend')}</div>
							<div class="text-base font-semibold text-gray-900 dark:text-gray-100">
								{formatUsageCost(usageWindow.total_cost)}
							</div>
						</div>
						<div class="rounded-lg bg-gray-50/50 dark:bg-gray-850/30 p-2.5">
							<div class="text-xs text-gray-500 mb-1">{$i18n.t('Requests')}</div>
							<div class="text-base font-semibold text-gray-900 dark:text-gray-100">
								{Number(usageWindow.requests ?? 0).toLocaleString($i18n.language)}
							</div>
						</div>
						<div class="rounded-lg bg-gray-50/50 dark:bg-gray-850/30 p-2.5 min-w-0">
							<div class="text-xs text-gray-500 mb-1">{$i18n.t('Daily average')}</div>
							<div class="text-base font-semibold text-gray-900 dark:text-gray-100 tabular-nums">
								{formatUsageCost(dailyAverage)}
							</div>
						</div>
						<div class="rounded-lg bg-gray-50/50 dark:bg-gray-850/30 p-2.5 min-w-0">
							<div class="text-xs text-gray-500 mb-1">{$i18n.t('Total toks / images')}</div>
							<div
								class="text-base font-semibold text-gray-900 dark:text-gray-100 tabular-nums truncate"
								title={formatTokenCount(usageWindow.tokens) +
									' / ' +
									(usageWindow.images === null || usageWindow.images === undefined
										? '—'
										: count(usageWindow.images))}
							>
								{formatTokenCount(usageWindow.tokens)} / {usageWindow.images === null ||
								usageWindow.images === undefined
									? '—'
									: count(usageWindow.images)}
							</div>
						</div>
						<div class="rounded-lg bg-gray-50/50 dark:bg-gray-850/30 p-2.5 min-w-0">
							<Tooltip
								content={$i18n.t('Settled token buckets from your billing records.')}
								className="w-fit"
							>
								<div class="text-xs text-gray-500 mb-1">{$i18n.t('Input / output')}</div>
							</Tooltip>
							<div
								class="text-base font-semibold text-gray-900 dark:text-gray-100 tabular-nums truncate"
								title={tokenBreakdown(usageWindow)}
							>
								{tokenBreakdown(usageWindow)}
							</div>
						</div>
						<div class="rounded-lg bg-gray-50/50 dark:bg-gray-850/30 p-2.5 min-w-0">
							<Tooltip
								content={$i18n.t(
									'Cache reads divided by billed input tokens. Unavailable when records do not report cache reads.'
								)}
								className="w-fit"
							>
								<div class="text-xs text-gray-500 mb-1">{$i18n.t('Cache hit rate')}</div>
							</Tooltip>
							<div class="text-base font-semibold text-gray-900 dark:text-gray-100 tabular-nums">
								{formatUsagePercent(usageWindow.cache_hit_rate)}
							</div>
						</div>
					</div>

					<div class="flex flex-wrap items-center justify-between gap-2">
						<div id="usage-metric-label" class="text-xs text-gray-500">
							{$i18n.t('Chart metric')}
						</div>
						<SegmentedControl labelledby="usage-metric-label">
							<button
								type="button"
								aria-pressed={usageMetric === 'cost'}
								on:click={() => (usageMetric = 'cost')}>{$i18n.t('Spend')}</button
							>
							<button
								type="button"
								aria-pressed={usageMetric === 'tokens'}
								on:click={() => (usageMetric = 'tokens')}>{$i18n.t('Billed tokens')}</button
							>
							<button
								type="button"
								aria-pressed={usageMetric === 'requests'}
								on:click={() => (usageMetric = 'requests')}>{$i18n.t('Requests')}</button
							>
						</SegmentedControl>
					</div>

					<div class="grid grid-cols-1 md:grid-cols-5 gap-3" data-usage-charts>
						<div class="md:col-span-3 min-w-0">
							<div class="text-xs text-gray-500 h-6 flex items-center">
								{$i18n.t('Daily trend')} · {metricLabel}
							</div>
							<div
								class="h-20 overflow-hidden text-xs leading-5 tabular-nums"
								data-day-detail
								aria-live="polite"
							>
								{#if selectedDayData}
									<div class="truncate text-gray-500" title={selectedDayData.date}>
										{selectedDayData.date}
									</div>
									<div
										class="truncate text-gray-700 dark:text-gray-300"
										title={`${$i18n.t('Spend')} ${formatUsageCost(selectedDayData.cost)} · ${$i18n.t('Requests')} ${count(selectedDayData.requests)}`}
									>
										{$i18n.t('Spend')}
										{formatUsageCost(selectedDayData.cost)} · {$i18n.t('Requests')}
										{count(selectedDayData.requests)}
									</div>
									<div
										class="truncate text-gray-700 dark:text-gray-300"
										title={`${$i18n.t('Billed tokens')} ${formatTokenCount(dayTokens(selectedDayData))} · ${$i18n.t('Input / output')} ${tokenBreakdown(selectedDayData)}`}
									>
										{$i18n.t('Billed tokens')}
										{formatTokenCount(dayTokens(selectedDayData))} · {$i18n.t('Input / output')}
										{tokenBreakdown(selectedDayData)}
									</div>
									<div
										class="truncate text-gray-700 dark:text-gray-300"
										title={`${$i18n.t('Cache hit rate')} ${formatUsagePercent(selectedDayData.cache_hit_rate)}`}
									>
										{$i18n.t('Cache hit rate')}
										{formatUsagePercent(selectedDayData.cache_hit_rate)}
									</div>
								{/if}
							</div>
							<div
								bind:this={trendEl}
								class="h-44 w-full"
								role="img"
								aria-label={`${$i18n.t('Daily trend')} · ${metricLabel}`}
							></div>
						</div>
						<div class="md:col-span-2 min-w-0">
							<div class="text-xs text-gray-500 h-6 flex items-center truncate">
								{$i18n.t('Model distribution')}
							</div>
							<div
								class="h-20 overflow-hidden text-xs text-gray-500 leading-5"
								data-model-detail
								aria-live="polite"
							>
								<div class="truncate">{selectedDayData?.date ?? $i18n.t('Whole period')}</div>
								{#if modelSlices.length > 0}
									<div
										class="truncate text-gray-700 dark:text-gray-300"
										title={modelSlices[0].name}
									>
										{modelSlices[0].name} · {formatMetric(modelSlices[0].value)}
										({formatUsagePercent(
											modelSlices[0].value /
												modelSlices.reduce((sum, model) => sum + model.value, 0)
										)})
									</div>
								{:else}
									<div>{$i18n.t('No records')}</div>
								{/if}
								<div class="truncate">
									{$i18n.t('Active days')}: {selectedDayData
										? Number(selectedDayData.requests ?? 0) > 0
											? 1
											: 0
										: count(activeDays)}
								</div>
								<Tooltip
									content={$i18n.t(
										'Average across billed model requests that report tokens; tool calls are excluded.'
									)}
									className="w-fit max-w-full"
								>
									<div class="truncate">
										{$i18n.t('Tokens per request')}: {tokensPerRequest === null
											? '—'
											: formatTokenCount(tokensPerRequest)}
									</div>
								</Tooltip>
							</div>
							<div
								bind:this={modelEl}
								class="h-44 w-full"
								role="img"
								aria-label={`${$i18n.t('Model distribution')} · ${metricLabel}`}
							></div>
						</div>
					</div>
					<div
						class="grid grid-cols-1 md:grid-cols-2 gap-4 border-t border-gray-100 dark:border-gray-800 pt-3"
						data-usage-composition
					>
						<div class="min-w-0">
							<Tooltip
								content={$i18n.t(
									'Shares among uncached input, cache reads and output. Unavailable when any billed input lacks cache details.'
								)}
								className="w-fit"
							>
								<div class="text-xs text-gray-500 mb-2">{$i18n.t('Token composition')}</div>
							</Tooltip>
							{#if tokenParts.length > 0}
								<div
									class="flex h-2 overflow-hidden rounded-full bg-gray-100 dark:bg-gray-800"
									aria-hidden="true"
								>
									{#each tokenParts as part, index}
										<span
											style:width={`${part.share * 100}%`}
											style:background-color={BILLING_CHART_COLORS[index]}
										></span>
									{/each}
								</div>
								<div class="mt-2 space-y-1 text-xs tabular-nums">
									{#each tokenParts as part, index}
										<div class="flex min-w-0 items-center gap-1.5 text-gray-700 dark:text-gray-300">
											<span
												class="size-1.5 rounded-full shrink-0"
												style:background-color={BILLING_CHART_COLORS[index]}
											></span>
											<span class="truncate">{part.name}</span>
											<span class="ml-auto whitespace-nowrap"
												>{formatTokenCount(part.value)}
												<span class="text-gray-400">{formatUsagePercent(part.share)}</span></span
											>
										</div>
									{/each}
								</div>
							{:else}
								<div class="text-xs text-gray-400">
									{$i18n.t(
										Number(usageDetail?.input_tokens ?? 0) > 0
											? 'Complete token breakdown unavailable'
											: 'No token usage'
									)}
								</div>
							{/if}
						</div>
						<div class="min-w-0">
							<Tooltip
								content={$i18n.t(
									'Calls are settled tool requests, including requests with no charge; image counts are shown separately. Costs use the prices on each bill.'
								)}
								className="w-fit"
							>
								<div class="text-xs text-gray-500 mb-2">{$i18n.t('Tool usage')}</div>
							</Tooltip>
							{#if toolRows.length > 0}
								<div class="space-y-2 text-xs tabular-nums">
									{#each toolRows as tool}
										<div>
											<div class="flex min-w-0 items-center gap-2 text-gray-700 dark:text-gray-300">
												<span class="truncate">{toolLabel(tool.id)}</span>
												<span class="ml-auto whitespace-nowrap"
													>{$i18n.t('{{count}} calls', { count: count(tool.requests) })} · {formatUsageCost(
														tool.cost
													)}</span
												>
											</div>
											<Tooltip
												content={`${$i18n.t('Share of tool spending')}: ${formatUsagePercent(toolCost > 0 ? Number(tool.cost) / toolCost : null)}`}
											>
												<div
													class="h-1 mt-1 rounded-full bg-gray-100 dark:bg-gray-800 overflow-hidden"
												>
													<div
														class="h-full rounded-full"
														style:width={`${toolCost > 0 ? (Number(tool.cost) / toolCost) * 100 : 0}%`}
														style:background-color={trendColor}
													></div>
												</div>
											</Tooltip>
										</div>
									{/each}
								</div>
							{:else}
								<div class="text-xs text-gray-400">{$i18n.t('No billed tool usage')}</div>
							{/if}
						</div>
					</div>
</div>
