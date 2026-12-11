<script lang="ts">
	import { formatTokenCount } from '$lib/utils/tokenEstimation';
	import { getContext, onMount } from 'svelte';
	import { getCreditStats } from '$lib/apis/credit';
	import { toast } from 'svelte-sonner';
	import * as echarts from 'echarts';
	import type { EChartsType } from 'echarts';
	import { theme } from '$lib/stores';
	import flatpickr from 'flatpickr';
	import type { Instance } from 'flatpickr/dist/types/instance';
	import 'flatpickr/dist/flatpickr.css';
	import { Mandarin } from 'flatpickr/dist/l10n/zh.js';

	const maxDimensions = 20;
	const echartsTheme = $theme.includes('dark') ? 'dark' : 'light';
	const i18n = getContext('i18n');

	type ChartItem = {
		name: string;
		value: number;
	};

	type Data = {
		total_tokens: number;
		total_credit: number;
		model_cost_pie: Array<ChartItem>;
		model_token_pie: Array<ChartItem>;
		user_cost_pie: Array<ChartItem>;
		user_token_pie: Array<ChartItem>;
	};

	let modelTokenPie: HTMLDivElement;
	let modelTokenPieChart: EChartsType;
	let modelCostPie: HTMLDivElement;
	let modelCostPieChart: EChartsType;
	let userTokenPie: HTMLDivElement;
	let userTokenPieChart: EChartsType;
	let userCostPie: HTMLDivElement;
	let userCostPieChart: EChartsType;

	let statsData: Data = {
		total_tokens: 0,
		total_credit: 0,
		model_cost_pie: [],
		model_token_pie: [],
		user_cost_pie: [],
		user_token_pie: []
	};

	let endTime = new Date();
	let startTime = new Date();
	startTime.setDate(endTime.getDate() - 7);

	let dateRangeInput: HTMLInputElement;
	let query = '';

	const mergeData = (data: Array<ChartItem>) => {
		const sorted = [...data].sort((a, b) => b.value - a.value);
		const topItems = sorted.slice(0, maxDimensions);
		const rest = sorted.slice(maxDimensions);
		const restSum = rest.reduce((sum, item) => sum + item.value, 0);
		return [...topItems, ...(restSum > 0 ? [{ name: $i18n.t('Other'), value: restSum }] : [])];
	};

	const doQuery = async () => {
		const data = await getCreditStats(localStorage.token, {
			start_time: Math.round(startTime.getTime() / 1000),
			end_time: Math.round(endTime.getTime() / 1000),
			query
		}).catch((error) => {
			toast.error(`${error}`);
			return null;
		});

		if (data) {
			statsData = data;
			drawChart(data);
		}
	};

	$: if (query !== undefined) {
		doQuery();
	}

	const drawBarChart = (
		chart: EChartsType,
		title: string,
		data: Array<ChartItem>,
		formatValue?: (value: number) => string
	) => {
		const merged = mergeData(data);
		chart.setOption({
			title: {
				text: title,
				textStyle: {
					fontSize: 14,
					fontWeight: '400'
				}
			},
			tooltip: {
				show: true,
				trigger: 'axis',
				valueFormatter: formatValue
			},
			xAxis: {
				data: merged.map((item) => item.name),
				type: 'category',
				axisLabel: {
					interval: 0,
					rotate: 45,
					width: 80,
					margin: 24,
					overflow: 'truncate',
					align: 'center',
					verticalAlign: 'middle'
				}
			},
			yAxis: { axisLabel: { formatter: formatValue } },
			series: [
				{
					type: 'bar',
					data: merged.map((item) => item.value),
					barMaxWidth: 40,
					showBackground: true,
					backgroundStyle: {
						borderRadius: [5, 5, 0, 0]
					},
					itemStyle: {
						barBorderRadius: [5, 5, 0, 0]
					},
					colorBy: 'data',
					label: {
						show: true,
						position: 'top',
						formatter: formatValue ? (item: { value: number }) => formatValue(item.value) : undefined
					}
				}
			]
		});
	};

	const drawDonutChart = (
		chart: EChartsType,
		title: string,
		data: Array<ChartItem>,
		formatValue?: (value: number) => string
	) => {
		chart.setOption({
			title: {
				text: title,
				textStyle: {
					fontSize: 14,
					fontWeight: '400'
				}
			},
			legend: {
				type: 'scroll',
				bottom: '10px',
				left: '10px',
				right: '10px'
			},
			tooltip: {
				show: true,
				valueFormatter: formatValue
			},
			series: [
				{
					type: 'pie',
					data: mergeData(data),
					radius: ['40%', '60%'],
					label: {
						show: false
					}
				}
			]
		});
	};

	const drawChart = (data: Data) => {
		if (!modelTokenPieChart) {
			modelTokenPieChart = echarts.init(modelTokenPie, echartsTheme);
		}
		if (!modelCostPieChart) {
			modelCostPieChart = echarts.init(modelCostPie, echartsTheme);
		}
		if (!userTokenPieChart) {
			userTokenPieChart = echarts.init(userTokenPie, echartsTheme);
		}
		if (!userCostPieChart) {
			userCostPieChart = echarts.init(userCostPie, echartsTheme);
		}

		drawDonutChart(modelTokenPieChart, $i18n.t('Model Tokens Cost'), data.model_token_pie, formatTokenCount);
		drawDonutChart(modelCostPieChart, $i18n.t('Model Credit Cost'), data.model_cost_pie);
		drawBarChart(userTokenPieChart, $i18n.t('User Tokens Cost'), data.user_token_pie, formatTokenCount);
		drawBarChart(userCostPieChart, $i18n.t('User Credit Cost'), data.user_cost_pie);
	};

	onMount(() => {
		let destroyed = false;
		let fp: Instance | undefined;

		void (async () => {
			if (echartsTheme === 'dark') {
				await import('flatpickr/dist/themes/dark.css');
			}
			if (destroyed) return;

			const locale = document.documentElement.getAttribute('lang') === 'zh-CN' ? Mandarin : undefined;
			const minDays = new Date();
			minDays.setDate(endTime.getDate() - 180);
			const tomorrow = new Date();
			tomorrow.setDate(endTime.getDate() + 1);

			fp = flatpickr(dateRangeInput, {
				locale,
				mode: 'range',
				dateFormat: 'Y-m-d H:i:S',
				enableTime: true,
				animate: true,
				allowInput: true,
				defaultDate: [startTime, endTime],
				defaultHour: 0,
				maxDate: tomorrow,
				minDate: minDays,
				position: 'auto center',
				showMonths: 2,
				time_24hr: true,
				onChange: async (selectedDates) => {
					if (selectedDates.length === 2) {
						startTime = selectedDates[0];
						endTime = selectedDates[1];
						await doQuery();
					}
				}
			});
		})();

		return () => {
			destroyed = true;
			fp?.destroy();
		};
	});
</script>

<div class="mt-0.5 mb-2 gap-1 flex flex-col md:flex-row justify-between">
	<div class="flex md:self-center text-lg font-medium px-0.5">
		<div class="flex-shrink-0">{$i18n.t('Billing')}</div>
	</div>

	<div class="flex gap-1">
		<div class="flex w-full space-x-2">
			<div class="flex flex-1 w-full">
				<div class="self-center ml-1 mr-3">
					<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20" fill="currentColor" class="w-4 h-4">
						<path fill-rule="evenodd" d="M9 3.5a5.5 5.5 0 100 11 5.5 5.5 0 000-11zM2 9a7 7 0 1112.452 4.391l3.328 3.329a.75.75 0 11-1.06 1.06l-3.329-3.328A7 7 0 012 9z" clip-rule="evenodd" />
					</svg>
				</div>
				<input
					class="w-full text-sm pr-4 py-1 rounded-r-xl outline-hidden bg-transparent"
					bind:value={query}
					placeholder={$i18n.t('Search User')}
				/>
			</div>
		</div>
	</div>
</div>

<div class="mt-2 flex justify-around h-[48px] white">
	<input
		bind:this={dateRangeInput}
		type="text"
		class="w-full rounded-md bg-gray-50 dark:text-gray-300 dark:bg-gray-850 text-center font-medium"
		readonly
	/>
</div>

<div class="mt-2 flex justify-between items-center bg-gray-50 rounded-md dark:text-gray-300 dark:bg-gray-850">
	<div class="flex flex-col items-center w-full">
		<span class="text-gray-500 text-xs mb-1">{$i18n.t('Total Credit Cost')}</span>
		<div class="text-green-600 font-medium">{statsData.total_credit ?? 0}</div>
	</div>
	<div class="flex flex-col items-center border-l border-gray-200 w-full">
		<span class="text-gray-500 text-xs mb-1">{$i18n.t('Total Token Cost')}</span>
		<div class="text-purple-600 font-medium">{formatTokenCount(statsData.total_tokens)}</div>
	</div>
</div>

<div class="mt-2 bg-gray-50 rounded-md dark:text-gray-300 dark:bg-gray-850" bind:this={modelTokenPie} style="width: 100%; height: 300px;"></div>
<div class="mt-2 bg-gray-50 rounded-md dark:text-gray-300 dark:bg-gray-850" bind:this={modelCostPie} style="width: 100%; height: 300px;"></div>
<div class="mt-2 bg-gray-50 rounded-md dark:text-gray-300 dark:bg-gray-850" bind:this={userTokenPie} style="width: 100%; height: 300px;"></div>
<div class="mt-2 bg-gray-50 rounded-md dark:text-gray-300 dark:bg-gray-850" bind:this={userCostPie} style="width: 100%; height: 300px;"></div>
