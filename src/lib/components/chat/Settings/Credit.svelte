<script lang="ts">
	import { getContext, onMount, onDestroy } from 'svelte';
	import { user } from '$lib/stores';
	import { listCreditLog } from '$lib/apis/credit';
	import { getMySubscriptionStatus } from '$lib/apis/subscriptions';
	import { toast } from 'svelte-sonner';
	import { getSessionUser } from '$lib/apis/auths';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import {
		formatCredit,
		formatSubscriptionDateTime,
		formatSubscriptionRemainingTime,
		formatSubscriptionUpdateInterval,
		getSubscriptionNextUpdateAt,
		getSubscriptionRemainingClass
	} from '$lib/utils/subscription';

	const i18n = getContext<any>('i18n');

	const isZhLang = (): boolean =>
		String($i18n.language || '')
			.toLowerCase()
			.startsWith('zh');

	type Model = {
		id: string;
		name: string;
	};
	type APIParams = {
		model: Model;
	};
	type Usage = Partial<{
		total_price: number;
		prompt_unit_price: number;
		completion_unit_price: number;
		request_unit_price: number;
		completion_tokens: number;
		prompt_tokens: number;
	}>;
	type LogDetail = {
		desc?: string;
		api_params?: APIParams;
		usage?: Usage;
	};
	type Log = {
		id: string;
		credit: string;
		detail: LogDetail;
		created_at: number;
	};

	const INITIAL_LOG_LIMIT = 12;
	const LOAD_MORE_LIMIT = 60;

	let page = 1;
	let limit = INITIAL_LOG_LIMIT;
	let hasMore = true;
	let logs: Array<Log> = [];

	const loadLogs = async (append: boolean) => {
		const data = await listCreditLog(localStorage.token, page, limit).catch((error) => {
			toast.error(`${error}`);
			return null;
		});
		if (!data || data.length === 0) {
			hasMore = false;
		}
		if (append) {
			logs = [...logs, ...(data ?? [])];
		} else {
			logs = data ?? [];
		}
	};

	const nextLogs = async () => {
		page++;
		limit = LOAD_MORE_LIMIT;
		await loadLogs(true);
	};

	let subscriptionStatus: any = null;
	let cycleCreditUsageProgress = 0;
	let animatedProgress = 0;
	let cycleQuota = 999;
	let animationId = 0;
	let rafId: number | null = null;

	$: {
		const status = String(subscriptionStatus?.status || '');
		const plan = String(subscriptionStatus?.subscription?.plan || '').toLowerCase();
		const quotaValue = Number(subscriptionStatus?.balance_reset?.reset_credit ?? 0);

		if (status === 'expired') {
			cycleQuota = 0;
			cycleCreditUsageProgress = 1;
		} else if (status === 'active' && plan === 'trial') {
			cycleQuota = Number.isFinite(quotaValue) && quotaValue > 0 ? quotaValue : 8;
		} else if (status === 'active') {
			cycleQuota = Number.isFinite(quotaValue) && quotaValue > 0 ? quotaValue : 256;
		} else {
			cycleQuota = 999;
		}

		if (cycleQuota > 0) {
			const creditValue = Number($user?.credit);
			const safeCredit = Number.isFinite(creditValue) ? Math.max(0, creditValue) : 0;
			const used = Math.max(0, cycleQuota - Math.min(safeCredit, cycleQuota));
			cycleCreditUsageProgress = Math.min(1, used / cycleQuota);
		} else {
			cycleCreditUsageProgress = 1;
		}
	}

	const animateProgress = (target: number) => {
		const currentId = ++animationId;
		animatedProgress = 0;
		const duration = 800;
		const startTime = performance.now();
		const animate = (currentTime: number) => {
			if (currentId !== animationId) return;
			const elapsed = currentTime - startTime;
			const progress = Math.min(elapsed / duration, 1);
			animatedProgress = target * progress;
			if (progress < 1) {
				rafId = requestAnimationFrame(animate);
			}
		};
		rafId = requestAnimationFrame(animate);
	};

	$: {
		if (cycleCreditUsageProgress > 0) {
			animateProgress(cycleCreditUsageProgress);
		} else {
			animationId++;
			animatedProgress = 0;
		}
	}

	const formatDate = (t: number): string => {
		return new Date(t * 1000).toLocaleString();
	};

	const getSubscriptionTimezone = (): string => {
		return subscriptionStatus?.timezone || 'Asia/Shanghai';
	};

	const getNextUpdateAt = (): number | null => {
		return getSubscriptionNextUpdateAt(subscriptionStatus);
	};

	const getSubscriptionDueValue = (): string => {
		const endsAt = Number(subscriptionStatus?.subscription?.ends_at ?? 0);
		if (!Number.isFinite(endsAt) || endsAt <= 0) return '-';
		return formatSubscriptionDateTime(endsAt, $i18n.language, getSubscriptionTimezone());
	};

	const getNextUpdateValue = (): string => {
		const nextUpdateAt = Number(getNextUpdateAt() ?? 0);
		if (!Number.isFinite(nextUpdateAt) || nextUpdateAt <= 0) return '-';
		return formatSubscriptionDateTime(nextUpdateAt, $i18n.language, getSubscriptionTimezone());
	};

	const getUpdateIntervalValue = (): string => {
		const nextUpdateAt = Number(getNextUpdateAt() ?? 0);
		const now = Number(subscriptionStatus?.now ?? Math.floor(Date.now() / 1000));
		return formatSubscriptionUpdateInterval(nextUpdateAt, now, $i18n.language);
	};

	const getCreditTooltipContent = (): string => {
		if (subscriptionStatus?.status === 'expired') {
			return $i18n.t('Please contact the administrator to activate your subscription.');
		}
		if (getCreditRemainingRatio() <= 0.25) {
			return $i18n.t('Balance {{balance}}', { balance: formatCredit(getCreditValue()) });
		}
		return $i18n.t('Quota is sufficient. Feel free to use it.');
	};

	const localizeCreditDesc = (desc: string): string => {
		const raw = String(desc || '').trim();
		if (!raw) return '';
		if (!isZhLang()) return raw;

		if (raw === 'subscription: subscription_applied') return '订阅：已应用积分';
		if (raw === 'subscription manual balance reset') return '订阅：手动重置积分';
		if (raw.startsWith('subscription expired: clear credit')) {
			return raw.includes('(admin)') ? '订阅过期：清空积分（管理员）' : '订阅过期：清空积分';
		}

		const updatedBy = raw.match(/^updated by (.+)$/);
		if (updatedBy) return `由 ${updatedBy[1]} 更新`;

		return raw;
	};

	const formatDesc = (log: Log): string => {
		const usage: Usage = log?.detail?.usage ?? {};
		if (usage && Object.keys(usage).length > 0) {
			if (usage.total_price !== undefined && usage.total_price !== null) {
				return `-${Math.round(usage.total_price * 1e6) / 1e6}`;
			}
			if (usage.prompt_unit_price || usage.completion_unit_price) {
				const promptTokens = usage.prompt_tokens ?? 0;
				const completionTokens = usage.completion_tokens ?? 0;
				const promptUnitPrice = usage.prompt_unit_price ?? 0;
				const completionUnitPrice = usage.completion_unit_price ?? 0;
				return `-${Math.round(promptTokens * promptUnitPrice + completionTokens * completionUnitPrice) / 1e6}`;
			}
		}
		return localizeCreditDesc(log?.detail?.desc ?? '');
	};

	const getSubscriptionStatusLabel = (): string => {
		const status = subscriptionStatus?.status;
		const plan = String(subscriptionStatus?.subscription?.plan || '').toLowerCase();
		if (status === 'active') {
			if (plan === 'trial') return $i18n.t('Trialing');
			return $i18n.t('Subscription Active');
		}
		if (status === 'expired') return $i18n.t('Subscription Expired');
		return $i18n.t('Subscription None');
	};

	const getProgressBarColor = (): string => {
		const hue = Math.round(120 * (1 - animatedProgress));
		return `hsl(${hue}, 70%, 50%)`;
	};

	const formatRemaining = (): string => {
		const seconds = Number(subscriptionStatus?.remaining_seconds ?? 0);
		return formatSubscriptionRemainingTime(seconds, $i18n.language);
	};

	const getCreditValue = (): number => {
		if (subscriptionStatus?.status === 'expired') return 0;
		const creditValue = Number($user?.credit ?? 0);
		return Number.isFinite(creditValue) ? Math.max(0, creditValue) : 0;
	};

	const getCreditSummaryValue = (): string => {
		return `${formatCredit(getCreditValue())} / ${formatCredit(cycleQuota)}`;
	};

	const getCreditRemainingRatio = (): number => {
		if (!(cycleQuota > 0)) return 0;
		return Math.max(0, Math.min(1, getCreditValue() / cycleQuota));
	};

	const getRemainingTimeValue = (): string => {
		const endsAt = Number(subscriptionStatus?.subscription?.ends_at ?? 0);
		if (!Number.isFinite(endsAt) || endsAt <= 0) return '-';
		if (subscriptionStatus?.status === 'expired') return $i18n.t('Subscription Expired');
		return formatRemaining();
	};

	const getRemainingTimeClass = (): string => {
		const endsAt = Number(subscriptionStatus?.subscription?.ends_at ?? 0);
		if (!Number.isFinite(endsAt) || endsAt <= 0) return 'text-gray-400 dark:text-gray-500';
		if (subscriptionStatus?.status === 'expired') return 'text-red-600 dark:text-red-400';
		return getSubscriptionRemainingClass(subscriptionStatus?.remaining_seconds ?? 0);
	};

	const doInit = async () => {
		const [status, sessionUser] = await Promise.all([
			getMySubscriptionStatus(localStorage.token).catch((error) => {
				toast.error(`${error}`);
				return {
					status: 'none',
					subscription: null,
					balance_reset: null,
					remaining_seconds: 0
				};
			}),
			getSessionUser(localStorage.token).catch((error) => {
				toast.error(`${error}`);
				return null;
			})
		]);

		subscriptionStatus = status;

		if (sessionUser) {
			await user.set(sessionUser);
		}

		page = 1;
		limit = INITIAL_LOG_LIMIT;
		hasMore = true;
		logs = [];
		await loadLogs(false);
	};

	let _refreshTimer: ReturnType<typeof setInterval> | null = null;

	onDestroy(() => {
		animationId++;
		if (rafId !== null) cancelAnimationFrame(rafId);
		if (_refreshTimer !== null) clearInterval(_refreshTimer);
	});

	onMount(async () => {
		await doInit();
		_refreshTimer = setInterval(doInit, 30 * 60 * 1000);
	});
</script>

<div class="flex flex-col h-full justify-between text-sm">
	<div class="space-y-3 lg:max-h-full">
		<div class="space-y-1">
			{#if subscriptionStatus}
				<div class="rounded-lg border border-gray-100/30 dark:border-gray-850/30 p-3 space-y-3">
					<div class="grid grid-cols-1 md:grid-cols-2 gap-3">
						<div
							class="rounded-lg border border-gray-100/50 dark:border-gray-800/60 bg-gray-50/50 dark:bg-gray-850/30 p-3 min-h-[10.5rem]"
						>
							<div class="flex h-full flex-col gap-4">
								<div>
									<div class="text-xs text-gray-500 mb-1">{$i18n.t('Subscription Status')}</div>
									<div
										class="text-2xl font-semibold tracking-tight text-gray-900 dark:text-gray-100"
									>
										{getSubscriptionStatusLabel()}
									</div>
								</div>

								<div class="space-y-3">
									<div class="flex min-h-[3.75rem] flex-col justify-between">
										<div class="text-xs text-gray-500 mb-1">{$i18n.t('Subscription Due')}</div>
										<div class="text-sm font-medium text-gray-900 dark:text-gray-100 break-words">
											{getSubscriptionDueValue()}
										</div>
									</div>
									<div class="flex min-h-[3.75rem] flex-col justify-between">
										<div class="text-xs text-gray-500 mb-1">
											{$i18n.t('Subscription Remaining Time')}
										</div>
										<div class={`text-sm font-medium ${getRemainingTimeClass()}`}>
											{getRemainingTimeValue()}
										</div>
									</div>
								</div>
							</div>
						</div>

						<div
							class="rounded-lg border border-gray-100/50 dark:border-gray-800/60 bg-gray-50/50 dark:bg-gray-850/30 p-3 min-h-[10.5rem]"
						>
							<div class="flex h-full flex-col gap-4">
								<Tooltip content={getCreditTooltipContent()} className="w-fit">
									<div>
										<div class="text-xs text-gray-500 mb-1">{$i18n.t('Credit Summary')}</div>
										<div class="text-xl font-semibold text-gray-900 dark:text-gray-100">
											{getCreditSummaryValue()}
										</div>
									</div>
								</Tooltip>

								<div>
									<div class="w-full h-2 bg-gray-100 dark:bg-gray-850 rounded-full overflow-hidden">
										<div
											class="h-2 rounded-full transition-all duration-100"
											style={`width: ${Math.round(animatedProgress * 100)}%; background-color: ${getProgressBarColor()}`}
										></div>
									</div>
									<div class="text-gray-500 text-xs mt-1">
										{$i18n.t('Used')}
										{Math.round(cycleCreditUsageProgress * 100)}%
									</div>
								</div>

								<div class="grid grid-cols-2 gap-3 auto-rows-fr">
									<div class="flex min-h-[3.75rem] flex-col justify-between">
										<div class="text-xs text-gray-500 mb-1">{$i18n.t('Next Update')}</div>
										<div class="text-sm font-medium text-gray-900 dark:text-gray-100">
											{getNextUpdateValue()}
										</div>
									</div>
									<div class="flex min-h-[3.75rem] flex-col justify-between">
										<div class="text-xs text-gray-500 mb-1">{$i18n.t('Update Interval')}</div>
										<div class="text-sm font-medium text-gray-900 dark:text-gray-100">
											{getUpdateIntervalValue()}
										</div>
									</div>
								</div>
							</div>
						</div>
					</div>
				</div>
			{:else}
				<div class="text-xs text-gray-500 mt-1 flex items-center gap-2">
					<Spinner className="size-4" />
					<span>{$i18n.t('Loading...')}</span>
				</div>
			{/if}

			<hr class="border-gray-100 dark:border-gray-700/10 my-2.5 w-full" />

			<div class="pt-0.5">
				<div class="flex flex-col w-full">
					<div class="mb-1 text-xs text-gray-500">{$i18n.t('Usage Log')}</div>
					<div
						class="overflow-y-scroll max-h-[14rem] flex flex-col scrollbar-hidden relative whitespace-nowrap overflow-x-auto max-w-full rounded-sm"
					>
						{#if logs.length === 0 && hasMore}
							<div class="my-10 flex justify-center">
								<Spinner className="size-5" />
							</div>
						{:else if logs.length > 0}
							<table
								class="w-full text-sm text-left text-gray-500 dark:text-gray-400 table-fixed max-w-full rounded-sm"
							>
								<thead
									class="text-xs text-gray-700 uppercase bg-transparent dark:text-gray-400 -translate-y-0.5"
								>
									<tr>
										<th scope="col" class="px-3 py-1.5 select-none w-3">
											{$i18n.t('Date')}
										</th>
										<th scope="col" class="px-3 py-1.5 select-none w-3">
											{$i18n.t('Credit')}
										</th>
										<th scope="col" class="px-3 py-1.5 select-none w-3">
											{$i18n.t('Model')}
										</th>
										<th scope="col" class="px-3 py-1.5 select-none w-3">
											{$i18n.t('Description')}
										</th>
									</tr>
								</thead>
								<tbody>
									{#each logs as log}
										<tr class="text-xs group">
											<td
												class="px-3 py-1.5 text-left font-medium text-gray-900 dark:text-white w-fit"
											>
												<div class="line-clamp-1">
													{formatDate(log.created_at)}
												</div>
											</td>
											<td
												class="px-3 py-1.5 text-left font-medium text-gray-900 dark:text-white w-fit"
											>
												<div class="line-clamp-1">
													{formatCredit(log.credit)}
												</div>
											</td>
											<td
												class="px-3 py-1.5 text-left font-medium text-gray-900 dark:text-white w-fit"
											>
												<div class="truncate">
													{log.detail?.api_params?.model?.name ||
														log.detail?.api_params?.model?.id ||
														'-'}
												</div>
											</td>
											<td
												class="px-3 py-1.5 text-left font-medium text-gray-900 dark:text-white w-fit"
											>
												<div class="line-clamp-1">
													{formatDesc(log)}
												</div>
											</td>
										</tr>
									{/each}
								</tbody>
							</table>
							{#if hasMore}
								<button
									class="text-xs mt-2 text-gray-500 hover:text-gray-700 dark:hover:text-gray-300"
									type="button"
									on:click={() => nextLogs()}
								>
									{$i18n.t('Load More')}
								</button>
							{/if}
						{:else}
							<div class="text-xs text-gray-400">{$i18n.t('No records')}</div>
						{/if}
					</div>
				</div>
			</div>
		</div>
	</div>
</div>
