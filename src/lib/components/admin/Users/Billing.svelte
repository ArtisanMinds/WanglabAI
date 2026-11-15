<script lang="ts">
	import { formatTokenCount } from '$lib/utils/tokenEstimation';
	import { getContext, onMount } from 'svelte';
	import { getCreditStats } from '$lib/apis/credit';
	import { getSubscriptionStats } from '$lib/apis/subscriptions';
	import { getAllUsers } from '$lib/apis/users';
	import { toast } from 'svelte-sonner';
	import { theme } from '$lib/stores';
	import 'flatpickr/dist/flatpickr.css';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import UsageInsights from '$lib/components/common/UsageInsights.svelte';
	import Pagination from '$lib/components/common/Pagination.svelte';
	import { formatCredit, type UsageMetric } from '$lib/utils/subscription';
	import { billingLogUrl } from '$lib/utils/billingStyle';
	import ArrowPath from '$lib/components/icons/ArrowPath.svelte';

	const echartsTheme = $theme.includes('dark') ? 'dark' : 'light';
	let flatpickr: typeof import('flatpickr').default | null = null;
	const i18n = getContext<any>('i18n');
	type AccountUsage = {
		user_id: string; name?: string; email?: string; aliases?: string;
		total_credit: number; total_tokens: number; requests: number; cache_hit_rate: number | null;
	};
	type Data = { usage: any; users: AccountUsage[] };
	let selectedDay: number | null = null;
	let usageMetric: UsageMetric = 'cost';
	let userPage = 1;
	$: rankedUsers = [...statsData.users].sort((a, b) => {
		const field = usageMetric === 'cost' ? 'total_credit' : usageMetric === 'tokens' ? 'total_tokens' : 'requests';
		return b[field] - a[field] || a.user_id.localeCompare(b.user_id);
	});
	$: if (statsData && usageMetric) userPage = 1;
	$: selectedRange = selectedDay === null ? statsData.usage : statsData.usage?.by_day?.[selectedDay];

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

	const EMPTY_STATS: Data = { usage: null, users: [] };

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


	const doQuery = async (silent = false) => {
		if (silent && queryController) return;
		queryController?.abort();
		const controller = new AbortController();
		queryController = controller;
		const currentSeq = ++requestSeq;
		const isCurrent = () => currentSeq === requestSeq && !controller.signal.aborted;
		if (!silent) {
			loading = true;
			selectedDay = null;
			subscriptionLoading = true;
			statsData = { ...EMPTY_STATS };
			subscriptionStats = { ...EMPTY_SUBSCRIPTION_STATS };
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
				.then((data) => {
					if (!isCurrent() || !data) return;
					statsData = data;
					loading = false;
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
			const flatpickrMod = await import('flatpickr');
			if (destroyed) return;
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

		})();

		return () => {
			destroyed = true;
			queryController?.abort();
			requestSeq += 1;
			clearInterval(refreshTimer);
			document.removeEventListener('visibilitychange', refresh);
			if (queryDebounceTimeout) clearTimeout(queryDebounceTimeout);
			fp?.destroy();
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
		{#if statsData.usage}
			<div class="flex items-center justify-between gap-2">
				<div class="text-sm font-medium">{$i18n.t('Usage Analysis')}</div>
				<a class="text-xs text-gray-500 hover:text-gray-900 dark:hover:text-white rounded-lg px-2 py-1 hover:bg-gray-100 dark:hover:bg-gray-800" href={billingLogUrl(selectedRange, { query })}>
					{$i18n.t('Billing Log')}{selectedDay !== null ? ` · ${selectedRange?.date ?? ''}` : ''}
				</a>
			</div>
			<UsageInsights usageWindow={statsData.usage} bind:selectedDay bind:usageMetric />
			<div class="border-t border-gray-100 dark:border-gray-800 pt-3">
				<div class="flex items-center justify-between text-xs text-gray-500 mb-2">
					<span>{$i18n.t('User usage')}</span>
					<span>{$i18n.t('Users with activity')}: {rankedUsers.length}</span>
				</div>
				<div class="overflow-x-auto">
					<table class="w-full text-sm text-left whitespace-nowrap">
						<thead class="text-xs text-gray-500 border-b border-gray-100 dark:border-gray-800">
							<tr><th class="font-medium py-2 pr-3">{$i18n.t('User')}</th><th class="font-medium p-2 text-right">{$i18n.t('Requests')}</th><th class="font-medium p-2 text-right">{$i18n.t('Billed tokens')}</th><th class="font-medium p-2 text-right">{$i18n.t('Cache hit rate')}</th><th class="font-medium py-2 pl-3 text-right">{$i18n.t('Spend')}</th></tr>
						</thead>
						<tbody>
							{#each rankedUsers.slice((userPage - 1) * 20, userPage * 20) as account (account.user_id)}
								<tr class="border-b border-gray-100/50 dark:border-gray-800/50 hover:bg-gray-50 dark:hover:bg-gray-850 tabular-nums">
									<td class="py-2 pr-3"><a class="block max-w-64 truncate hover:underline" href={billingLogUrl(statsData.usage, { userId: account.user_id, userName: account.name || account.user_id })} title={account.email}>{account.name || account.user_id}{account.aliases ? ` · ${account.aliases}` : ''}</a></td>
									<td class="p-2 text-right">{account.requests.toLocaleString($i18n.language)}</td>
									<td class="p-2 text-right">{formatTokenCount(account.total_tokens)}</td>
									<td class="p-2 text-right">{account.cache_hit_rate === null ? '—' : `${(account.cache_hit_rate * 100).toFixed(1)}%`}</td>
									<td class="py-2 pl-3 text-right">{formatCredit(account.total_credit, 6)}</td>
								</tr>
							{:else}
								<tr><td colspan="5" class="py-6 text-center text-xs text-gray-400">{$i18n.t('No records')}</td></tr>
							{/each}
						</tbody>
					</table>
				</div>
				{#if rankedUsers.length > 20}<Pagination bind:page={userPage} count={rankedUsers.length} perPage={20} />{/if}
			</div>
		{:else if !loading}
			<div class="py-6 text-center text-xs text-gray-400">{$i18n.t('No records')}</div>
		{/if}
	</div>
</div>
