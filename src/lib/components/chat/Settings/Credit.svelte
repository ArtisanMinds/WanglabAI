<script lang="ts">
	import { getContext, onMount, onDestroy } from 'svelte';
	import { user } from '$lib/stores';
	import {
		getMySubscriptionStatus,
		getMySubscriptionUsage,
		spendMyResetCard
	} from '$lib/apis/subscriptions';
	import { toast } from 'svelte-sonner';
	import { getSessionUser } from '$lib/apis/auths';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';
	import { usageProgressColor } from '$lib/utils/billingStyle';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import UsageInsights from '$lib/components/common/UsageInsights.svelte';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import {
		formatCredit,
		formatSubscriptionDate,
		formatSubscriptionDateTime,
		formatSubscriptionRemainingTime,
		formatSubscriptionUpdateInterval,
		getSubscriptionNextUpdateAt,
		getSubscriptionRemainingClass,
		formatResetTime,
		resetCardBlockReason
	} from '$lib/utils/subscription';

	const i18n = getContext<any>('i18n');

	const isZhLang = (): boolean =>
		String($i18n.language || '')
			.toLowerCase()
			.startsWith('zh');

	let subscriptionStatus: any = null;
	let cycleCreditUsageProgress = 0;
	let animatedProgress = 0;
	let cycleQuota = 0;
	let animationId = 0;
	let rafId: number | null = null;

	$: {
		const status = String(subscriptionStatus?.status || '');
		const quotaValue = Number(subscriptionStatus?.balance_reset?.reset_credit ?? 0);
		cycleQuota =
			status !== 'expired' && Number.isFinite(quotaValue) && quotaValue > 0 ? quotaValue : 0;

		if (cycleQuota > 0) {
			const creditValue = Number($user?.credit);
			const safeCredit = Number.isFinite(creditValue) ? Math.max(0, creditValue) : 0;
			const used = Math.max(0, cycleQuota - Math.min(safeCredit, cycleQuota));
			cycleCreditUsageProgress = Math.min(1, used / cycleQuota);
		} else {
			cycleCreditUsageProgress = status === 'expired' ? 1 : 0;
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
		return usageProgressColor(animatedProgress);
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
		const credit = formatCredit(getCreditValue());
		return cycleQuota > 0 ? `${credit} / ${formatCredit(cycleQuota)}` : credit;
	};

	// The template reads these values instead of calling the helpers, so the
	// card re-renders when the status, balance, quota or language changes.
	const buildSubscriptionView = (..._deps: unknown[]) => ({
		statusLabel: getSubscriptionStatusLabel(),
		dueValue: getSubscriptionDueValue(),
		remainingClass: getRemainingTimeClass(),
		remainingValue: getRemainingTimeValue(),
		creditTooltip: getCreditTooltipContent(),
		creditSummary: getCreditSummaryValue(),
		nextUpdate: getNextUpdateValue(),
		updateInterval: getUpdateIntervalValue()
	});
	$: subscriptionView = buildSubscriptionView(subscriptionStatus, $user, cycleQuota, $i18n);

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

	// ---- Reset cards -------------------------------------------------------

	let showResetCardConfirm = false;
	let resetCardPending = false;

	$: resetCardBlock = resetCardBlockReason(subscriptionStatus, $user?.credit);

	const buildResetCardView = (status: any, quota: number, translator: any) => {
		const cardCount = (value: unknown): number => {
			const count = Number(value ?? 0);
			return Number.isFinite(count) ? Math.max(0, Math.floor(count)) : 0;
		};
		const permanent = cardCount(status?.permanent_reset_cards);
		const period = cardCount(
			status?.period_reset_cards ?? Math.max(0, cardCount(status?.reset_cards) - permanent)
		);
		const total = period + permanent;
		const expiresAt = Number(status?.reset_cards_expires_at ?? 0);
		return {
			period,
			permanent,
			total,
			periodExpiry:
				period > 0 && Number.isFinite(expiresAt) && expiresAt > 0
					? translator.t('Expire at {{time}}', {
							time: formatResetTime(expiresAt, status?.timezone || 'Asia/Shanghai')
						})
					: '',
			confirmation:
				translator.t(
					period > 0
						? 'Use 1 period reset card? {{count}} reset cards are currently usable.'
						: 'Use 1 subscription reset card? {{count}} reset cards are currently usable.',
					{ count: total }
				) +
				'\n\n' +
				translator.t(
					"Your balance returns to this period's full quota {{quota}}. The next automatic update time does not change.",
					{ quota: formatCredit(quota) }
				)
		};
	};

	$: resetCardView = buildResetCardView(subscriptionStatus, cycleQuota, $i18n);

	const useResetCard = async () => {
		if (resetCardPending || resetCardBlock) return;
		resetCardPending = true;
		const res = await spendMyResetCard(localStorage.token).catch((error) => {
			toast.error(`${error}`);
			return null;
		});
		resetCardPending = false;
		if (!res) return;
		toast.success($i18n.t('Reset card used'));
		await doInit();
	};

	// ---- Usage per cycle ---------------------------------------------------

	type UsagePeriod = 'current' | 'previous';
	let usageReport: any = null;
	let usageLoading = false;
	let usagePeriod: UsagePeriod = 'current';
	let usageRequest = 0;
	let usageController: AbortController | null = null;

	let destroyed = false;
	let selectedDay: number | null = null;
	$: usageWindow = usageReport?.[usagePeriod] ?? null;

	const loadUsage = async () => {
		usageController?.abort();
		const controller = new AbortController();
		usageController = controller;
		const request = ++usageRequest;
		usageLoading = true;
		const res = await getMySubscriptionUsage(localStorage.token, 'subscription', controller.signal).catch((error) => {
			if (request === usageRequest && !controller.signal.aborted) toast.error(`${error}`);
			return null;
		});
		if (request !== usageRequest || destroyed || controller.signal.aborted) return;
		usageController = null;
		usageLoading = false;
		if (res) usageReport = res;
	};

	const selectDay = (index: number | null) => {
		selectedDay = index;
	};

	const changePeriod = (period: UsagePeriod) => {
		if (usagePeriod === period) return;
		usagePeriod = period;
		selectDay(null);
	};

	const formatUsageCost = (value: unknown): string => formatCredit(value, 4);

	const usageRangeLabel = (window: any): string => {
		if (!window) return '';
		const tz = usageReport?.timezone || 'Asia/Shanghai';
		const start = formatSubscriptionDate(window.start, $i18n.language, tz);
		const end = formatSubscriptionDate(Number(window.end) - 1, $i18n.language, tz);
		return `${start} – ${end}`;
	};

	const count = (value: unknown): string => Number(value ?? 0).toLocaleString($i18n.language);

	$: periodDays =
		Math.max(
			1,
			Math.min(Number(usageReport?.now ?? Date.now() / 1000), Number(usageWindow?.end ?? 0)) -
				Number(usageWindow?.start ?? 0)
		) / 86400;
	$: dailyAverage = Number(usageWindow?.total_cost ?? 0) / Math.max(1, periodDays);
	$: topModel = usageWindow?.by_model?.find((model: any) => !model.other);
	$: periodSummary = topModel
		? $i18n.t('{{model}} accounts for {{share}}% of spending.', {
				model: topModel.name,
				share: Math.round(Number(topModel.share ?? 0) * 100)
			})
		: $i18n.t('No billed usage in this period.');
	$: periodTotals = $i18n.t('{{requests}} requests, with an average daily spend of {{cost}}.', {
		requests: count(usageWindow?.requests),
		cost: formatUsageCost(dailyAverage)
	});
	$: perRequestSummary = $i18n.t('Average spend per request: {{cost}}.', {
		cost: formatUsageCost(
			Number(usageWindow?.total_cost ?? 0) / Math.max(1, Number(usageWindow?.requests ?? 0))
		)
	});
	$: periodAdvice =
		usagePeriod === 'current'
			? ((usageReport?.suggestions ?? []).find((item: any) =>
					['balance_exhausted', 'projected_early_exhaustion', 'on_track'].includes(item.code)
				)?.message ?? perRequestSummary)
			: perRequestSummary;

	const doInit = async () => {
		const usagePending = loadUsage();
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
		if (destroyed) return;

		subscriptionStatus = status;

		if (sessionUser) {
			await user.set(sessionUser);
		}
		await usagePending;
	};

	let _refreshTimer: ReturnType<typeof setInterval> | null = null;

	onDestroy(() => {
		destroyed = true;
		usageController?.abort();
		animationId++;
		if (rafId !== null) cancelAnimationFrame(rafId);
		if (_refreshTimer !== null) clearInterval(_refreshTimer);
	});

	onMount(async () => {
		await doInit();
		if (!destroyed) _refreshTimer = setInterval(doInit, 30 * 60 * 1000);
	});
</script>

<div id="tab-credit" class="flex h-full min-h-0 flex-col text-sm">
	<div class="min-h-0 flex-1 space-y-3 overflow-y-auto overscroll-contain pr-1">
		<div class="space-y-1">
			{#if subscriptionStatus}
				<div class="space-y-3">
					<div class="grid grid-cols-1 md:grid-cols-2 gap-3">
						<div
							class="rounded-lg border border-gray-100/50 dark:border-gray-800/60 bg-gray-50/50 dark:bg-gray-850/30 p-3 sm:p-4 min-w-0"
						>
							<div class="flex h-full flex-col gap-3">
								<div>
									<div class="text-xs text-gray-500 mb-1">{$i18n.t('Subscription Status')}</div>
									<div
										class="text-2xl font-semibold tracking-tight text-gray-900 dark:text-gray-100"
									>
										{subscriptionView.statusLabel}
									</div>
								</div>

								<div class="grid grid-cols-2 gap-3">
									<div class="flex min-w-0 flex-col gap-1">
										<div class="text-xs text-gray-500 mb-1">{$i18n.t('Subscription Due')}</div>
										<div class="text-sm font-medium text-gray-900 dark:text-gray-100 break-words">
											{subscriptionView.dueValue}
										</div>
									</div>
									<div class="flex min-w-0 flex-col gap-1">
										<div class="text-xs text-gray-500 mb-1">
											{$i18n.t('Subscription Remaining Time')}
										</div>
										<div class={`text-sm font-medium ${subscriptionView.remainingClass}`}>
											{subscriptionView.remainingValue}
										</div>
									</div>
								</div>
								<div class="border-t border-gray-100 dark:border-gray-800 pt-3 space-y-2.5">
									<div class="flex items-center justify-between gap-3">
										<Tooltip
											content={$i18n.t('Restores the balance to the full quota of this period.')}
											className="w-fit"
										>
											<div class="flex flex-wrap items-baseline gap-x-2 gap-y-1">
												<span class="text-xs text-gray-500">{$i18n.t('Reset Cards')}</span>
												<span
													class="text-xl font-semibold text-gray-900 dark:text-gray-100 tabular-nums"
													>×{resetCardView.total}</span
												>
											</div>
										</Tooltip>
										<Tooltip
											content={resetCardBlock === 'inactive'
												? $i18n.t('Reset cards need an active subscription.')
												: resetCardBlock === 'full'
													? $i18n.t('Balance is already at the full quota.')
													: ''}
											className="shrink-0"
										>
											<button
												type="button"
												class="shrink-0 px-3 py-1.5 text-xs font-medium rounded-full bg-gray-100 text-gray-800 hover:bg-gray-200 dark:bg-gray-850 dark:text-gray-200 dark:hover:bg-gray-800 transition disabled:opacity-50 disabled:cursor-not-allowed flex items-center gap-1.5"
												disabled={!!resetCardBlock || resetCardPending}
												on:click={() => (showResetCardConfirm = true)}
											>
												{#if resetCardPending}
													<Spinner className="size-3" />
												{/if}
												{$i18n.t('Use')}
											</button>
										</Tooltip>
									</div>
									<dl class="space-y-2" data-reset-card-balances>
										<div class="flex items-start justify-between gap-3">
											<dt class="min-w-0 text-xs text-gray-500">
												{$i18n.t('Period reset cards')}
												{#if resetCardView.periodExpiry}
													<span class="block text-[11px] leading-4 break-words mt-0.5"
														>{resetCardView.periodExpiry}</span
													>
												{/if}
											</dt>
											<dd
												class="shrink-0 font-medium tabular-nums text-gray-900 dark:text-gray-100"
											>
												×{resetCardView.period}
											</dd>
										</div>
										<div class="flex items-start justify-between gap-3">
											<dt class="min-w-0 text-xs text-gray-500">
												<Tooltip
													content={$i18n.t('Available during an active subscription.')}
													className="w-fit"
												>
													{$i18n.t('Subscription reset cards')}
												</Tooltip>
											</dt>
											<dd
												class="shrink-0 font-medium tabular-nums text-gray-900 dark:text-gray-100"
											>
												×{resetCardView.permanent}
											</dd>
										</div>
									</dl>
								</div>
							</div>
						</div>

						<div
							class="rounded-lg border border-gray-100/50 dark:border-gray-800/60 bg-gray-50/50 dark:bg-gray-850/30 p-3 sm:p-4 min-w-0"
						>
							<div class="flex h-full flex-col gap-3">
								<Tooltip content={subscriptionView.creditTooltip} className="w-fit">
									<div>
										<div class="text-xs text-gray-500 mb-1">{$i18n.t('Credit Summary')}</div>
										<div class="text-xl font-semibold text-gray-900 dark:text-gray-100">
											{subscriptionView.creditSummary}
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
									<div class="flex min-w-0 flex-col gap-1">
										<div class="text-xs text-gray-500 mb-1">{$i18n.t('Next Update')}</div>
										<div class="text-sm font-medium text-gray-900 dark:text-gray-100">
											{subscriptionView.nextUpdate}
										</div>
									</div>
									<div class="flex min-w-0 flex-col gap-1">
										<div class="text-xs text-gray-500 mb-1">{$i18n.t('Next update in')}</div>
										<div class="text-sm font-medium text-gray-900 dark:text-gray-100">
											{subscriptionView.updateInterval}
										</div>
									</div>
								</div>

								<div
									class="mt-auto grid grid-cols-2 gap-3 border-t border-gray-100 dark:border-gray-800 pt-3"
									data-quota-renewal
								>
									<div class="min-w-0">
										<Tooltip
											content={$i18n.t(
												'At each update, the balance returns to the period allowance; unused credit does not carry over.'
											)}
											className="w-fit"
										>
											<div class="text-xs text-gray-500 mb-1">{$i18n.t('Quota renewal')}</div>
										</Tooltip>
										<div class="text-sm font-medium text-gray-900 dark:text-gray-100">
											{subscriptionStatus.status === 'active' &&
											Number(subscriptionStatus.balance_reset?.interval_days) > 0
												? $i18n.t('Every {{days}} days', {
														days: subscriptionStatus.balance_reset.interval_days
													})
												: '—'}
										</div>
									</div>
									<div class="min-w-0">
										<Tooltip
											content={$i18n.t(
												'Period cards are replaced at each period start and expire at the period end.'
											)}
											className="w-fit"
										>
											<div class="text-xs text-gray-500 mb-1">
												{$i18n.t('Reset cards per period')}
											</div>
										</Tooltip>
										<div class="text-sm font-medium text-gray-900 dark:text-gray-100 tabular-nums">
											{subscriptionStatus.status === 'active'
												? `${Number(subscriptionStatus.subscription?.reset_cards_per_period ?? 0)} ${$i18n.t('cards')}`
												: '—'}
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

			<div class="rounded-lg border border-gray-100/30 dark:border-gray-850/30 p-3 space-y-3 mt-3">
				<div class="flex flex-wrap items-center justify-between gap-2">
					<div class="min-w-0">
						<div id="usage-basis-label" class="text-xs text-gray-500">
							{$i18n.t('Usage Analysis')}
						</div>
						{#if usageWindow}
							<div class="text-[11px] text-gray-400 mt-0.5">{usageRangeLabel(usageWindow)}</div>
						{/if}
					</div>
					<SegmentedControl labelledby="usage-basis-label" busy={usageLoading}>
						<button
							type="button"
							aria-pressed={usagePeriod === 'current'}
							on:click={() => changePeriod('current')}>{$i18n.t('This period')}</button
						>
						<button
							type="button"
							aria-pressed={usagePeriod === 'previous'}
							on:click={() => changePeriod('previous')}>{$i18n.t('Last period')}</button
						>
					</SegmentedControl>
				</div>

				{#if usageLoading && !usageReport}
					<div class="py-6 flex justify-center"><Spinner className="size-5" /></div>
				{:else if !usageWindow}
					<div class="text-xs text-gray-400">{$i18n.t('No records')}</div>
				{:else}
					<UsageInsights {usageWindow} now={usageReport?.now} bind:selectedDay />
					<div data-period-summary>
						<div class="text-xs text-gray-500 mb-1">{$i18n.t('Suggestions')}</div>
						<div class="text-xs leading-5 text-gray-700 dark:text-gray-300" title={periodSummary}>
							{periodSummary}
						</div>
						<div class="text-xs leading-5 text-gray-700 dark:text-gray-300" title={periodTotals}>
							{periodTotals}
						</div>
						<div class="text-xs leading-5 text-gray-700 dark:text-gray-300" title={periodAdvice}>
							{periodAdvice}
						</div>
					</div>
				{/if}
			</div>
		</div>
	</div>
</div>

<ConfirmDialog
	bind:show={showResetCardConfirm}
	title={$i18n.t('Use reset card')}
	message={resetCardView.confirmation}
	confirmLabel={$i18n.t('Use')}
	on:confirm={useResetCard}
/>
