<script lang="ts">
	import { getContext, onMount, tick } from 'svelte';
	import { getCreditStats } from '$lib/apis/credit';
	import { getSubscriptionStats } from '$lib/apis/subscriptions';
	import { getAllUsers } from '$lib/apis/users';
	import { toast } from 'svelte-sonner';
	import type { EChartsType } from 'echarts/core';
	import { theme } from '$lib/stores';
	import 'flatpickr/dist/flatpickr.css';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import ArrowPath from '$lib/components/icons/ArrowPath.svelte';

	const maxDimensions = 20;
	const echartsTheme = $theme.includes('dark') ? 'dark' : 'light';

	type EChartsModule = typeof import('echarts/core');

	let echarts: EChartsModule | null = null;
	let flatpickr: typeof import('flatpickr').default | null = null;

	let modelTokenPie: HTMLDivElement;
	let modelTokenPieChart: EChartsType | null = null;

	let modelCostPie: HTMLDivElement;
	let modelCostPieChart: EChartsType | null = null;

	let userTokenPie: HTMLDivElement;
	let userTokenPieChart: EChartsType | null = null;

	let userCostPie: HTMLDivElement;
	let userCostPieChart: EChartsType | null = null;

	const i18n = getContext<any>('i18n');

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

	type AdminLookupUser = {
		id: string;
		name?: string;
		email?: string;
		aliases?: string;
		user_tags?: string;
	};

	type AdminLookupResponse = {
		users?: AdminLookupUser[];
		total?: number;
	};

	const EMPTY_STATS: Data = {
		total_tokens: 0,
		total_credit: 0,
		model_cost_pie: [],
		model_token_pie: [],
		user_cost_pie: [],
		user_token_pie: []
	};

	const EMPTY_SUBSCRIPTION_STATS = {
		status_counts: { active: 0, trial: 0, pending: 0, expired: 0, none: 0 },
		soon_expire_7d_count: 0,
		soon_expire_15d_count: 0
	};

	let statsData: Data = { ...EMPTY_STATS };
	let subscriptionStats: any = { ...EMPTY_SUBSCRIPTION_STATS };
	let loading = true;
	let subscriptionLoading = true;
	let queryController: AbortController | null = null;
	let allUsers: AdminLookupUser[] = [];
	let searchSuggestions: string[] = [];
	let usersLoaded = false;
	let usersLoadingPromise: Promise<void> | null = null;

	let endTime = new Date();
	let liveRange = true;
	let startTime = new Date();
	startTime.setDate(endTime.getDate() - 30);

	const mergeData = (data: Array<ChartItem>) => {
		const sorted = [...(data || [])].sort((a, b) => b.value - a.value);
		const topItems = sorted.slice(0, maxDimensions);
		const rest = sorted.slice(maxDimensions);
		const restSum = rest.reduce((sum, item) => sum + item.value, 0);
		return [...topItems, ...(restSum > 0 ? [{ name: $i18n.t('Other'), value: restSum }] : [])];
	};

	let dateRangeInput: HTMLInputElement;
	let fp: any;

	let query = '';
	let queryDebounceTimeout: ReturnType<typeof setTimeout> | null = null;
	let requestSeq = 0;

	const splitSuggestionTokens = (value: string | null | undefined): string[] => {
		return String(value || '')
			.split(/[\n,，;；/|]+/)
			.map((item) => item.trim())
			.filter(Boolean);
	};

	$: {
		const values = new Set<string>();
		for (const item of allUsers) {
			for (const value of [item.name, item.email, item.aliases, item.user_tags]) {
				for (const token of splitSuggestionTokens(value)) {
					values.add(token);
				}
			}
		}
		searchSuggestions = Array.from(values);
	}

	const formatTokensM = (value: number): string => {
		return value < 1_000_000
			? value.toLocaleString($i18n.language)
			: (value / 1_000_000).toLocaleString($i18n.language, { maximumFractionDigits: 6 }) + ' M';
	};

	const formatCost = (value: number): string => {
		return value.toLocaleString($i18n.language, {
			style: 'currency',
			currency: 'CNY',
			maximumFractionDigits: 12
		});
	};

	const hasChartData = (data: Array<ChartItem> | undefined): boolean => {
		return Array.isArray(data) && data.length > 0;
	};

	const disposeCharts = () => {
		modelTokenPieChart?.dispose();
		modelCostPieChart?.dispose();
		userTokenPieChart?.dispose();
		userCostPieChart?.dispose();
		modelTokenPieChart = null;
		modelCostPieChart = null;
		userTokenPieChart = null;
		userCostPieChart = null;
	};

	const ensureChart = (
		element: HTMLDivElement | undefined,
		chart: EChartsType | null
	): EChartsType | null => {
		if (!echarts || !element) return chart;

		if (chart && chart.getDom() !== element) {
			chart.dispose();
			chart = null;
		}

		if (!chart) {
			chart = echarts.init(element, echartsTheme);
		}

		return chart;
	};

	const drawChart = (data: Data) => {
		if (!echarts) return;

		const isDark = echartsTheme === 'dark';

		const colors = [
			'#3B82F6',
			'#10B981',
			'#F59E0B',
			'#EF4444',
			'#8B5CF6',
			'#EC4899',
			'#06B6D4',
			'#84CC16',
			'#F97316',
			'#6366F1'
		];

		const textColor = isDark ? '#9CA3AF' : '#6B7280';
		const borderColor = isDark ? '#374151' : '#F3F4F6';

		modelTokenPieChart = ensureChart(modelTokenPie, modelTokenPieChart);
		modelCostPieChart = ensureChart(modelCostPie, modelCostPieChart);
		userTokenPieChart = ensureChart(userTokenPie, userTokenPieChart);
		userCostPieChart = ensureChart(userCostPie, userCostPieChart);

		if (modelTokenPieChart) {
			modelTokenPieChart.setOption(
				{
					color: colors,
					title: {
						text: $i18n.t('Model Tokens Cost'),
						left: 'center',
						textStyle: { fontSize: 13, fontWeight: '500', color: textColor }
					},
					legend: {
						type: 'scroll',
						bottom: 0,
						left: 'center',
						textStyle: { fontSize: 11, color: textColor }
					},
					tooltip: {
						trigger: 'item',
						valueFormatter: (value: number) => value.toLocaleString($i18n.language)
					},
					series: [
						{
							type: 'pie',
							data: mergeData(data.model_token_pie),
							radius: ['40%', '65%'],
							center: ['50%', '45%'],
							label: { show: false },
							itemStyle: { borderRadius: 6, borderColor: borderColor, borderWidth: 2 },
							emphasis: { itemStyle: { shadowBlur: 10, shadowColor: 'rgba(0,0,0,0.2)' } }
						}
					]
				},
				true
			);
			modelTokenPieChart.resize();
		}

		if (modelCostPieChart) {
			modelCostPieChart.setOption(
				{
					color: colors,
					title: {
						text: $i18n.t('Model Credit Cost'),
						left: 'center',
						textStyle: { fontSize: 13, fontWeight: '500', color: textColor }
					},
					legend: {
						type: 'scroll',
						bottom: 0,
						left: 'center',
						textStyle: { fontSize: 11, color: textColor }
					},
					tooltip: { trigger: 'item', valueFormatter: formatCost },
					series: [
						{
							type: 'pie',
							data: mergeData(data.model_cost_pie),
							radius: ['40%', '65%'],
							center: ['50%', '45%'],
							label: { show: false },
							itemStyle: { borderRadius: 6, borderColor: borderColor, borderWidth: 2 },
							emphasis: { itemStyle: { shadowBlur: 10, shadowColor: 'rgba(0,0,0,0.2)' } }
						}
					]
				},
				true
			);
			modelCostPieChart.resize();
		}

		if (userTokenPieChart) {
			const mergedData = mergeData(data.user_token_pie);
			userTokenPieChart.setOption(
				{
					color: colors,
					title: {
						text: $i18n.t('User Tokens Cost'),
						left: 'center',
						textStyle: { fontSize: 13, fontWeight: '500', color: textColor }
					},
					tooltip: {
						trigger: 'axis',
						axisPointer: { type: 'shadow' },
						valueFormatter: (value: number) => value.toLocaleString($i18n.language)
					},
					grid: { left: 50, right: 20, bottom: 70, top: 50 },
					xAxis: {
						data: mergedData.map((item) => item.name),
						type: 'category',
						axisLine: { lineStyle: { color: borderColor } },
						axisLabel: {
							interval: 0,
							rotate: 40,
							fontSize: 10,
							color: textColor,
							margin: 8
						}
					},
					yAxis: {
						axisLine: { show: false },
						axisTick: { show: false },
						splitLine: { lineStyle: { color: borderColor, type: 'dashed' } },
						axisLabel: { color: textColor, fontSize: 10, formatter: formatTokensM }
					},
					series: [
						{
							type: 'bar',
							data: mergedData.map((item) => item.value),
							barMaxWidth: 28,
							itemStyle: { borderRadius: [4, 4, 0, 0] },
							colorBy: 'data'
						}
					]
				},
				true
			);
			userTokenPieChart.resize();
		}

		if (userCostPieChart) {
			const mergedData = mergeData(data.user_cost_pie);
			userCostPieChart.setOption(
				{
					color: colors,
					title: {
						text: $i18n.t('User Credit Cost'),
						left: 'center',
						textStyle: { fontSize: 13, fontWeight: '500', color: textColor }
					},
					tooltip: {
						trigger: 'axis',
						axisPointer: { type: 'shadow' },
						valueFormatter: formatCost
					},
					grid: { left: 50, right: 20, bottom: 70, top: 50 },
					xAxis: {
						data: mergedData.map((item) => item.name),
						type: 'category',
						axisLine: { lineStyle: { color: borderColor } },
						axisLabel: {
							interval: 0,
							rotate: 40,
							fontSize: 10,
							color: textColor,
							margin: 8
						}
					},
					yAxis: {
						axisLine: { show: false },
						axisTick: { show: false },
						splitLine: { lineStyle: { color: borderColor, type: 'dashed' } },
						axisLabel: { color: textColor, fontSize: 10 }
					},
					series: [
						{
							type: 'bar',
							data: mergedData.map((item) => item.value),
							barMaxWidth: 28,
							itemStyle: { borderRadius: [4, 4, 0, 0] },
							colorBy: 'data'
						}
					]
				},
				true
			);
			userCostPieChart.resize();
		}
	};

	const doQuery = async (silent = false) => {
		if (silent && queryController) return;
		queryController?.abort();
		const controller = new AbortController();
		queryController = controller;
		const currentSeq = ++requestSeq;
		const isCurrent = () => currentSeq === requestSeq && !controller.signal.aborted;
		if (!silent) {
			loading = true;
			subscriptionLoading = true;
		}
		if (liveRange) {
			endTime = new Date();
			fp?.setDate([startTime, endTime], false);
		}
		const start_time = Math.floor(startTime.getTime() / 1000);
		const end_time = Math.floor(endTime.getTime() / 1000) + 1;
		const filters = { start_time, end_time, query: query || undefined };

		await Promise.all([
			getCreditStats(localStorage.token, filters, controller.signal)
				.then(async (data) => {
					if (!isCurrent() || !data) return;
					statsData = data;
					loading = false;
					await tick();
					if (isCurrent()) drawChart(statsData);
				})
				.catch((error) => {
					if (isCurrent() && !silent) toast.error(`${error}`);
				})
				.finally(() => {
					if (isCurrent()) loading = false;
				}),
			getSubscriptionStats(localStorage.token, filters, controller.signal)
				.then((data) => {
					if (isCurrent() && data) subscriptionStats = data;
				})
				.catch((error) => {
					if (isCurrent() && !silent) toast.error(`${error}`);
				})
				.finally(() => {
					if (isCurrent()) subscriptionLoading = false;
				})
		]);
		if (isCurrent()) queryController = null;
	};

	const queryInputHandler = () => {
		queryController?.abort();
		requestSeq += 1;
		if (queryDebounceTimeout) clearTimeout(queryDebounceTimeout);
		queryDebounceTimeout = setTimeout(() => {
			doQuery();
		}, 250);
	};

	const loadAllUsers = async () => {
		const res: AdminLookupResponse | null = await getAllUsers(localStorage.token).catch(() => null);
		allUsers = Array.isArray(res?.users) ? res.users : [];
	};

	const ensureAllUsersLoaded = async () => {
		if (usersLoaded) return;
		if (usersLoadingPromise) {
			await usersLoadingPromise;
			return;
		}

		usersLoadingPromise = (async () => {
			try {
				await loadAllUsers();
				usersLoaded = true;
			} finally {
				usersLoadingPromise = null;
			}
		})();
		await usersLoadingPromise;
	};

	onMount(() => {
		let destroyed = false;
		void doQuery();
		const refresh = () => {
			if (!document.hidden && !loading && liveRange) void doQuery(true);
		};
		const refreshTimer = setInterval(refresh, 30_000);
		document.addEventListener('visibilitychange', refresh);

		(async () => {
			const [echartsCore, echartsCharts, echartsComponents, echartsRenderers, flatpickrMod] =
				await Promise.all([
					import('echarts/core'),
					import('echarts/charts'),
					import('echarts/components'),
					import('echarts/renderers'),
					import('flatpickr')
				]);

			if (destroyed) return;

			echartsCore.use([
				echartsCharts.PieChart,
				echartsCharts.BarChart,
				echartsComponents.TitleComponent,
				echartsComponents.TooltipComponent,
				echartsComponents.LegendComponent,
				echartsComponents.GridComponent,
				echartsRenderers.CanvasRenderer
			]);

			echarts = echartsCore;
			flatpickr = flatpickrMod.default;

			if (echartsTheme === 'dark') {
				await import('flatpickr/dist/themes/dark.css');
			}

			let locale = null;
			const lang = ($i18n.language || '').toLowerCase();
			if (lang.startsWith('zh')) {
				const zh = await import('flatpickr/dist/l10n/zh.js');
				locale = zh.Mandarin;
			}

			const minDays = new Date();
			minDays.setDate(endTime.getDate() - 180);
			const tomorrow = new Date();
			tomorrow.setDate(endTime.getDate() + 1);

			if (destroyed) return;

			if (flatpickr) {
				fp = flatpickr(dateRangeInput, {
					locale: locale || undefined,
					mode: 'range',
					dateFormat: 'Y-m-d H:i:S',
					enableSeconds: true,
					enableTime: true,
					time_24hr: true,
					defaultDate: [startTime, endTime],
					defaultHour: 0,
					maxDate: tomorrow,
					minDate: minDays,
					position: 'auto center',
					showMonths: 2,
					onChange: async (selectedDates: Date[]) => {
						if (selectedDates.length === 2) {
							startTime = selectedDates[0];
							endTime = selectedDates[1];
							liveRange = false;
							await doQuery();
						}
					}
				});
			}

			if (!loading) {
				await tick();
				drawChart(statsData);
			}
		})();

		return () => {
			destroyed = true;
			queryController?.abort();
			requestSeq += 1;
			clearInterval(refreshTimer);
			document.removeEventListener('visibilitychange', refresh);
			if (queryDebounceTimeout) clearTimeout(queryDebounceTimeout);
			fp?.destroy();
			disposeCharts();
		};
	});
</script>

<div
	class="mt-0.5 mb-2 gap-1 flex flex-col md:flex-row md:min-h-11 md:items-center justify-between"
>
	<div class="flex items-center px-0.5 shrink-0">
		<div class="text-xl leading-7 font-medium">{$i18n.t('Billing')}</div>
	</div>
	<div class="flex items-center gap-2">
		<Tooltip content={$i18n.t('Refresh')}>
			<button
				type="button"
				aria-label={$i18n.t('Refresh')}
				disabled={queryController !== null}
				class="p-1.5 rounded-md hover:bg-gray-100 dark:hover:bg-gray-800 disabled:opacity-40"
				on:click={() => doQuery()}
			>
				<ArrowPath className="size-4" />
			</button>
		</Tooltip>
		<div class="flex items-center">
			<svg
				xmlns="http://www.w3.org/2000/svg"
				viewBox="0 0 20 20"
				fill="currentColor"
				class="w-4 h-4 mr-2 text-gray-400"
			>
				<path
					fill-rule="evenodd"
					d="M9 3.5a5.5 5.5 0 100 11 5.5 5.5 0 000-11zM2 9a7 7 0 1112.452 4.391l3.328 3.329a.75.75 0 11-1.06 1.06l-3.329-3.328A7 7 0 012 9z"
					clip-rule="evenodd"
				/>
			</svg>
			<input
				class="text-sm py-1 outline-hidden bg-transparent w-32"
				bind:value={query}
				on:input={queryInputHandler}
				on:focus={() => void ensureAllUsersLoaded()}
				placeholder={$i18n.t('Search User / Group')}
				list="billing-user-list"
			/>
			<datalist id="billing-user-list">
				{#each searchSuggestions as item (item)}
					<option value={item}></option>
				{/each}
			</datalist>
		</div>
	</div>
</div>

<div class="mb-2">
	<input
		bind:this={dateRangeInput}
		type="text"
		class="w-full rounded-xl bg-gray-50 dark:bg-gray-850 text-center text-sm py-2.5 px-3 font-medium outline-hidden border border-gray-100 dark:border-gray-800"
		readonly
	/>
</div>

<div class="relative space-y-3">
	<div
		class="relative bg-gray-50 dark:bg-gray-850 rounded-lg mb-3 px-4 py-3"
		aria-busy={subscriptionLoading}
	>
		{#if subscriptionLoading}
			<div
				class="absolute inset-0 z-10 flex items-center justify-center rounded-lg bg-white/70 dark:bg-gray-900/70"
			>
				<Spinner className="size-5" />
			</div>
		{/if}
		<div class="text-xs text-gray-500 mb-2 text-center">
			{$i18n.t('Subscription Status Overview')}
		</div>
		<div class="grid grid-cols-3 sm:grid-cols-5 gap-3">
			<div class="flex flex-col items-center">
				<span class="text-lg font-semibold text-gray-900 dark:text-white"
					>{subscriptionStats?.status_counts?.active ?? 0}</span
				>
				<span class="text-xs text-gray-500">{$i18n.t('Subscription Active')}</span>
			</div>
			<div class="flex flex-col items-center">
				<span class="text-lg font-semibold text-gray-900 dark:text-white"
					>{subscriptionStats?.status_counts?.trial ?? 0}</span
				>
				<span class="text-xs text-gray-500">{$i18n.t('Trialing')}</span>
			</div>
			<div class="flex flex-col items-center">
				<span class="text-lg font-semibold text-gray-900 dark:text-white"
					>{subscriptionStats?.status_counts?.expired ?? 0}</span
				>
				<span class="text-xs text-gray-500">{$i18n.t('Subscription Expired')}</span>
			</div>
			<div class="flex flex-col items-center">
				<span class="text-lg font-semibold text-gray-900 dark:text-white"
					>{subscriptionStats?.soon_expire_7d_count ?? 0}</span
				>
				<span class="text-xs text-gray-500">{$i18n.t('Due in 7 Days')}</span>
			</div>
			<div class="flex flex-col items-center">
				<span class="text-lg font-semibold text-gray-900 dark:text-white"
					>{subscriptionStats?.soon_expire_15d_count ?? 0}</span
				>
				<span class="text-xs text-gray-500">{$i18n.t('Due in 15 Days')}</span>
			</div>
		</div>
	</div>

	<div class="relative space-y-3" aria-busy={loading}>
		{#if loading}
			<div
				class="absolute inset-0 z-10 flex items-center justify-center rounded-lg bg-white/70 dark:bg-gray-900/70"
			>
				<Spinner className="size-5" />
			</div>
		{/if}
		<div class="flex justify-between items-center bg-gray-50 dark:bg-gray-850 rounded-lg mb-3">
			<div class="flex flex-col items-center w-full py-3">
				<span class="text-gray-500 text-xs mb-1">{$i18n.t('Total Credit Cost')}</span>
				<div class="text-gray-900 dark:text-white font-medium">{statsData.total_credit ?? 0}</div>
			</div>
			<div
				class="flex flex-col items-center border-l border-gray-200 dark:border-gray-700 w-full py-3"
			>
				<span class="text-gray-500 text-xs mb-1">{$i18n.t('Total Token Cost')}</span>
				<div class="text-gray-900 dark:text-white font-medium">
					{formatTokensM(statsData.total_tokens ?? 0)}
				</div>
			</div>
		</div>

		<div class="grid grid-cols-1 lg:grid-cols-2 gap-3">
			<div class="relative bg-gray-50 dark:bg-gray-850 rounded-lg">
				<div bind:this={modelCostPie} style="width: 100%; height: 300px;"></div>
				{#if !loading && !hasChartData(statsData.model_cost_pie)}
					<div
						class="absolute inset-0 flex items-center justify-center text-xs text-gray-400 pointer-events-none"
					>
						{$i18n.t('No data')}
					</div>
				{/if}
			</div>
			<div class="relative bg-gray-50 dark:bg-gray-850 rounded-lg">
				<div bind:this={modelTokenPie} style="width: 100%; height: 300px;"></div>
				{#if !loading && !hasChartData(statsData.model_token_pie)}
					<div
						class="absolute inset-0 flex items-center justify-center text-xs text-gray-400 pointer-events-none"
					>
						{$i18n.t('No data')}
					</div>
				{/if}
			</div>
			<div class="relative bg-gray-50 dark:bg-gray-850 rounded-lg">
				<div bind:this={userCostPie} style="width: 100%; height: 300px;"></div>
				{#if !loading && !hasChartData(statsData.user_cost_pie)}
					<div
						class="absolute inset-0 flex items-center justify-center text-xs text-gray-400 pointer-events-none"
					>
						{$i18n.t('No data')}
					</div>
				{/if}
			</div>
			<div class="relative bg-gray-50 dark:bg-gray-850 rounded-lg">
				<div bind:this={userTokenPie} style="width: 100%; height: 300px;"></div>
				{#if !loading && !hasChartData(statsData.user_token_pie)}
					<div
						class="absolute inset-0 flex items-center justify-center text-xs text-gray-400 pointer-events-none"
					>
						{$i18n.t('No data')}
					</div>
				{/if}
			</div>
		</div>
	</div>
</div>
