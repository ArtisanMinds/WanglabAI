<script lang="ts">
	import { toast } from 'svelte-sonner';
	import dayjs from 'dayjs';
	import { createEventDispatcher } from 'svelte';
	import { getContext } from 'svelte';

	import { goto } from '$app/navigation';

	import {
		getUserById,
		updateUserById,
		getUserGroupsById,
		resetCreditByUserId
	} from '$lib/apis/users';
	import {
		extendSubscription,
		expireSubscription,
		getUserSubscriptionStatus,
		setUserResetCards,
		listUserSubscriptionEvents,
		previewSubscriptionEndDate,
		resetSubscriptionBalance,
		updateUserResetCardPolicy
	} from '$lib/apis/subscriptions';

	import Modal from '$lib/components/common/Modal.svelte';
	import localizedFormat from 'dayjs/plugin/localizedFormat';
	import XMark from '$lib/components/icons/XMark.svelte';
	import SensitiveInput from '$lib/components/common/SensitiveInput.svelte';
	import UserProfileImage from '$lib/components/chat/Settings/Account/UserProfileImage.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import {
		formatCredit,
		formatSubscriptionDate,
		PERMANENT_END_DATE,
		formatResetTime,
		getSubscriptionNextUpdateAt,
		subscriptionEventLabelShort
	} from '$lib/utils/subscription';

	const i18n = getContext<any>('i18n');
	const dispatch = createEventDispatcher();
	dayjs.extend(localizedFormat);

	export let show = false;
	export let selectedUser;
	export let sessionUser;

	$: if (show) {
		init();
	}

	type EditableUser = {
		id?: string;
		profile_image_url: string;
		role: string;
		name: string;
		aliases: string;
		user_tags: string;
		email: string;
		password: string;
		credit: number;
		oauth?: Record<string, any>;
	};

	const init = () => {
		if (selectedUser) {
			_user = { ...selectedUser };
			_user.password = '';
			_user.aliases = _user.aliases || '';
			_user.user_tags = _user.user_tags || '';
			const creditValue = Number((_user as any)?.credit ?? 0);
			_user.credit = Number.isFinite(creditValue) ? creditValue : 0;
			loadUserGroups();
			loadSubscription();
		}
	};

	let _user: EditableUser = {
		profile_image_url: '',
		role: 'pending',
		name: '',
		aliases: '',
		user_tags: '',
		email: '',
		password: '',
		credit: 0
	};

	let userGroups: any[] | null = null;
	let subscriptionStatus: any = null;
	let subscriptionLoading = false;
	let subscriptionEvents: any[] = [];
	let subscriptionEventsLoading = false;
	let subscriptionRequestSeq = 0;
	let subscriptionPendingAction: string | null = null;
	let dangerActionsEnabled = false;

	let upgradeMode: 'accumulate' | 'reset' = 'accumulate';
	const TRIAL_DAYS = 3;
	const TRIAL_RESET_INTERVAL_DAYS = 1;
	const PAID_RESET_INTERVAL_DAYS = 30;

	const DEFAULT_CUSTOM_ADD_DAYS = 30;
	const ADD_DAY_PRESETS = [30, 90, 360] as const;

	type SubscriptionManageSelection = 'trial' | number | 'custom' | 'end_date';
	let manageSelection: SubscriptionManageSelection = ADD_DAY_PRESETS[0];
	let manageSelectionDirty = false;
	let customAddDays: number = DEFAULT_CUSTOM_ADD_DAYS;
	type DangerSelection = 'reset_balance' | 'expire';
	let dangerSelection: DangerSelection | null = null;

	const MAX_RESET_CARDS_PER_PERIOD = 100;
	const MAX_RESET_CARD_GRANT = 1000;
	let resetCardsPerPeriodInput = 0;
	let currentCards = 0;
	let creditSaving = false;

	// "Set end date": ends_at becomes that day 06:00; preview first, then confirm.
	let endDateInput = '';
	let endDatePreview: any = null;
	let endDatePreviewFor = '';
	$: if (endDateInput !== endDatePreviewFor) endDatePreview = null;

	const clampCount = (value: unknown, max: number): number => {
		const n = Math.floor(Number(value ?? 0));
		return Number.isFinite(n) ? Math.min(max, Math.max(0, n)) : 0;
	};

	const syncResetCardInputs = (statusObj: any) => {
		currentCards = Number(statusObj?.reset_cards ?? 0);
		resetCardsPerPeriodInput = Number(statusObj?.subscription?.reset_cards_per_period ?? 0) || 0;
	};

	$: syncResetCardInputs(subscriptionStatus);

	const getSubscriptionTimezone = (statusObj: any = null): string => {
		return (
			statusObj?.timezone ||
			statusObj?.subscription?.timezone ||
			subscriptionStatus?.timezone ||
			subscriptionStatus?.subscription?.timezone ||
			'Asia/Shanghai'
		);
	};

	const formatShanghai = (t: number, statusObj: any = null): string => {
		return new Date(t * 1000).toLocaleString('sv-SE', {
			timeZone: getSubscriptionTimezone(statusObj),
			hour12: false
		});
	};

	const isZhLang = (): boolean =>
		String($i18n.language || '')
			.toLowerCase()
			.startsWith('zh');

	const simpleSubscriptionStatus = (statusObj: any): string => {
		const status = statusObj?.status;
		const plan = String(statusObj?.subscription?.plan || '').toLowerCase();
		if (status === 'active') {
			if (plan === 'trial') return $i18n.t('Trialing');
			return $i18n.t('Subscription Active');
		}
		if (status === 'expired') return $i18n.t('Subscription Expired');
		return $i18n.t('Subscription None');
	};

	const nextUpdateValue = (statusObj: any): string => {
		const nextAt = Number(getSubscriptionNextUpdateAt(statusObj) ?? 0);
		if (!Number.isFinite(nextAt) || nextAt <= 0) return '-';
		return formatSubscriptionDate(nextAt, $i18n.language, getSubscriptionTimezone(statusObj));
	};

	const endsAtValue = (statusObj: any): string => {
		const endsAt = Number(statusObj?.subscription?.ends_at ?? 0);
		if (!Number.isFinite(endsAt) || endsAt <= 0) return '-';
		return formatSubscriptionDate(endsAt, $i18n.language, getSubscriptionTimezone(statusObj));
	};

	const updateTimeValue = (statusObj: any): string => {
		const lastAt = Number(statusObj?.balance_reset?.last_reset_at ?? 0);
		if (!Number.isFinite(lastAt) || lastAt <= 0) return '-';
		return formatSubscriptionDate(lastAt, $i18n.language, getSubscriptionTimezone(statusObj));
	};

	const addDaysLabel = (days: number): string => {
		return `+${days}${$i18n.t('Day Short')}`;
	};

	const trialLabel = (): string => {
		if (isZhLang()) return `${$i18n.t('Trial')}${TRIAL_DAYS}${$i18n.t('Day Short')}`;
		return `${$i18n.t('Trial')} ${TRIAL_DAYS}${$i18n.t('Day Short')}`;
	};

	const submitHandler = async () => {
		const res = await updateUserById(localStorage.token, selectedUser.id, {
			..._user,
			credit: undefined
		}).catch((error) => {
			toast.error(`${error}`);
		});

		if (res) {
			dispatch('save');
			show = false;
		}
	};

	const loadUserGroups = async () => {
		if (!selectedUser?.id) return;
		userGroups = null;

		userGroups = await getUserGroupsById(localStorage.token, selectedUser.id).catch((error) => {
			toast.error(`${error}`);
			return null;
		});
	};

	const loadSubscription = async () => {
		if (!selectedUser?.id) return;
		subscriptionLoading = true;
		subscriptionStatus = await getUserSubscriptionStatus(localStorage.token, selectedUser.id).catch(
			(error) => {
				toast.error(`${error}`);
				return null;
			}
		);
		manageSelectionDirty = false;
		subscriptionLoading = false;
		await loadSubscriptionEvents();
	};

	const loadSubscriptionEvents = async () => {
		if (!selectedUser?.id) return;
		subscriptionEventsLoading = true;
		subscriptionEvents =
			(await listUserSubscriptionEvents(localStorage.token, selectedUser.id, 30, 0).catch(
				() => null
			)) ?? [];
		subscriptionEventsLoading = false;
	};

	const refreshUserCredit = async () => {
		if (!selectedUser?.id) return;
		const res = await getUserById(localStorage.token, selectedUser.id).catch((error) => {
			toast.error(`${error}`);
			return null;
		});
		if (res && typeof res.credit !== 'undefined') {
			const creditValue = Number(res.credit ?? _user.credit ?? 0);
			_user.credit = Number.isFinite(creditValue) ? creditValue : _user.credit;
		}
	};

	const runSubscriptionRequest = async (
		runner: () => Promise<any>,
		pendingAction: string | null = null
	) => {
		const seq = ++subscriptionRequestSeq;
		subscriptionPendingAction = pendingAction;
		subscriptionLoading = true;
		const res = await runner().catch((error) => {
			toast.error(`${error}`);
			return null;
		});

		if (seq !== subscriptionRequestSeq) return;
		if (res) subscriptionStatus = res;
		await refreshUserCredit();
		await loadSubscriptionEvents();
		if (res) dispatch('save');
		subscriptionLoading = false;
		subscriptionPendingAction = null;
	};

	const getManageSelection = (): { days: number; plan?: string; intervalDays: number } | null => {
		if (manageSelection === 'trial') {
			return { days: TRIAL_DAYS, plan: 'trial', intervalDays: TRIAL_RESET_INTERVAL_DAYS };
		}

		const days =
			manageSelection === 'custom'
				? Math.floor(Number(customAddDays || 0))
				: Math.floor(Number(manageSelection || 0));
		if (!Number.isFinite(days) || days <= 0) return null;

		return { days, plan: 'subscription', intervalDays: PAID_RESET_INTERVAL_DAYS };
	};

	const canApplyManage = (selection: SubscriptionManageSelection, dateValue: string): boolean =>
		selection === 'end_date' ? /^\d{4}-\d{2}-\d{2}$/.test(dateValue) : !!getManageSelection();

	const previewEndDate = async () => {
		const value = endDateInput;
		const res = await previewSubscriptionEndDate(localStorage.token, selectedUser.id, value).catch(
			(error) => {
				toast.error(`${error}`);
				return null;
			}
		);
		endDatePreviewFor = value;
		endDatePreview = res;
	};

	const applyEndDate = async () => {
		if (!endDatePreview || endDatePreviewFor !== endDateInput) {
			subscriptionPendingAction = 'apply_manage';
			subscriptionLoading = true;
			await previewEndDate();
			subscriptionLoading = false;
			subscriptionPendingAction = null;
			return;
		}
		const payload = {
			ends_on: endDateInput,
			reset_cards_per_period: clampCount(resetCardsPerPeriodInput, MAX_RESET_CARDS_PER_PERIOD)
		};
		await runSubscriptionRequest(
			async () => extendSubscription(localStorage.token, selectedUser.id, payload),
			'apply_manage'
		);
		endDatePreview = null;
		endDatePreviewFor = '';
	};

	const endDatePreviewLines = (preview: any): string[] => {
		const tz = getSubscriptionTimezone();
		const lines = [
			$i18n.t('New end: {{time}} ({{days}} days from now)', {
				time: formatResetTime(preview.ends_at, tz),
				days: preview.days_from_now
			}),
			preview.next_reset_at
				? $i18n.t('Next update: {{time}}', { time: formatResetTime(preview.next_reset_at, tz) })
				: $i18n.t('Next update: none before the end'),
			$i18n.t('Days left in this period: {{days}}', { days: preview.period_days_left })
		];
		if (preview.creates_period) {
			lines.push($i18n.t('No active subscription: a paid subscription starts now.'));
		}
		return lines;
	};

	const applyManageSelection = async () => {
		if (!selectedUser?.id) return;
		if (manageSelection === 'end_date') {
			await applyEndDate();
			return;
		}
		const sel = getManageSelection();
		if (!sel) {
			toast.error($i18n.t('Please enter a valid number of days.'));
			return;
		}

		const payload: Record<string, any> = {
			upgrade_mode: upgradeMode,
			days: sel.days,
			balance_reset_interval_days: sel.intervalDays,
			reset_cards_per_period: clampCount(resetCardsPerPeriodInput, MAX_RESET_CARDS_PER_PERIOD)
		};
		if (sel.plan) payload.plan = sel.plan;

		await runSubscriptionRequest(
			async () => extendSubscription(localStorage.token, selectedUser.id, payload),
			'apply_manage'
		);
	};

	const expireNow = async () => {
		if (!selectedUser?.id) return;
		await runSubscriptionRequest(
			async () => expireSubscription(localStorage.token, selectedUser.id),
			'expire'
		);
	};

	const resetBalanceNow = async () => {
		if (!selectedUser?.id) return;
		await runSubscriptionRequest(
			async () => resetSubscriptionBalance(localStorage.token, selectedUser.id),
			'reset_balance'
		);
	};

	const applyResetCardPolicy = async () => {
		if (!selectedUser?.id || !subscriptionStatus?.subscription) return;
		const perPeriod = clampCount(resetCardsPerPeriodInput, MAX_RESET_CARDS_PER_PERIOD);
		if (perPeriod === Number(subscriptionStatus.subscription.reset_cards_per_period ?? 0)) return;
		await runSubscriptionRequest(
			async () => updateUserResetCardPolicy(localStorage.token, selectedUser.id, perPeriod),
			'reset_card_policy'
		);
	};

	const applySubscriptionSettings = async () => {
		if (manageSelectionDirty) {
			const previousStatus = subscriptionStatus;
			const needsEndDatePreview =
				manageSelection === 'end_date' && (!endDatePreview || endDatePreviewFor !== endDateInput);
			await applyManageSelection();
			if (!needsEndDatePreview && subscriptionStatus !== previousStatus)
				manageSelectionDirty = false;
			return;
		}
		await applyResetCardPolicy();
	};

	const setCurrentCards = async () => {
		if (!selectedUser?.id || subscriptionLoading) return;
		await runSubscriptionRequest(
			() =>
				setUserResetCards(
					localStorage.token,
					selectedUser.id,
					clampCount(currentCards, MAX_RESET_CARD_GRANT)
				),
			'reset_card_set'
		);
	};

	const applyCredit = async () => {
		if (!selectedUser?.id || creditSaving || !Number.isFinite(_user.credit)) return;
		creditSaving = true;
		try {
			await resetCreditByUserId(localStorage.token, selectedUser.id, _user.credit);
			await refreshUserCredit();
			dispatch('save');
			toast.success($i18n.t('Saved'));
		} catch (error) {
			toast.error(String(error));
		} finally {
			creditSaving = false;
		}
	};

	const canUseDangerActions = (statusObj: any): boolean => {
		return statusObj?.status === 'active';
	};

	$: dangerActionsEnabled = canUseDangerActions(subscriptionStatus) && !subscriptionLoading;

	const applyDangerSelection = async () => {
		if (!selectedUser?.id) return;
		if (!dangerSelection) return;
		if (!canUseDangerActions(subscriptionStatus)) return;

		if (dangerSelection === 'reset_balance') {
			await resetBalanceNow();
			return;
		}

		await expireNow();
	};
</script>

<Modal
	size="lg"
	bind:show
	className="bg-white/95 dark:bg-gray-900/95 backdrop-blur-sm rounded-4xl !my-6"
>
	<div>
		<div class=" flex justify-between dark:text-gray-300 px-5 pt-4 pb-2">
			<div class=" text-lg font-medium self-center">{$i18n.t('Edit User')}</div>
			<button
				class="self-center"
				on:click={() => {
					show = false;
				}}
			>
				<XMark className={'size-5'} />
			</button>
		</div>

		<div class="flex flex-col md:flex-row w-full md:space-x-4 dark:text-gray-200">
			<div class=" flex flex-col w-full sm:flex-row sm:justify-center sm:space-x-6">
				<form
					class="flex flex-col w-full"
					on:submit|preventDefault={() => {
						submitHandler();
					}}
				>
					<div class=" px-5 pt-3 pb-5 w-full">
						<div class="flex self-center w-full">
							<div class="self-start mr-6 shrink-0">
								<UserProfileImage
									imageClassName="size-20 sm:size-24 md:size-28"
									bind:profileImageUrl={_user.profile_image_url}
									user={_user}
								/>
							</div>

							<div class=" flex-1">
								<div class="overflow-hidden w-full mb-2">
									<div class=" self-center capitalize font-medium truncate">
										{selectedUser.name}
									</div>

									<div class="text-xs text-gray-500">
										{$i18n.t('Created at')}
										{dayjs(selectedUser.created_at * 1000).format('LL')}
									</div>
								</div>

								<div class=" flex flex-col space-y-1.5">
									{#if (userGroups ?? []).length > 0}
										<div class="flex flex-col w-full text-sm">
											<div class="mb-1 text-xs text-gray-500">{$i18n.t('User Groups')}</div>

											<div class="flex flex-wrap gap-1 my-0.5 -mx-1">
												{#each userGroups as userGroup}
													<span
														class="px-1.5 py-0.5 rounded-xl bg-gray-100 dark:bg-gray-850 text-xs"
													>
														<a
															href={'/admin/users/groups?id=' + userGroup.id}
															on:click|preventDefault={() =>
																goto('/admin/users/groups?id=' + userGroup.id)}
														>
															{userGroup.name}
														</a>
													</span>
												{/each}
											</div>
										</div>
									{/if}

									<div class="flex gap-3 w-full">
										<div class="flex flex-col flex-1">
											<div class=" mb-1 text-xs text-gray-500">{$i18n.t('User Tags')}</div>
											<div class="flex-1">
												<input
													class="w-full text-sm bg-transparent outline-hidden"
													type="text"
													bind:value={_user.user_tags}
													placeholder={$i18n.t('Enter user tags')}
													autocomplete="off"
												/>
											</div>
										</div>
										<div class="flex flex-col flex-1">
											<div class=" mb-1 text-xs text-gray-500">{$i18n.t('Aliases')}</div>
											<div class="flex-1">
												<input
													class="w-full text-sm bg-transparent outline-hidden"
													type="text"
													bind:value={_user.aliases}
													placeholder={$i18n.t('Enter aliases or notes')}
													autocomplete="off"
												/>
											</div>
										</div>
									</div>

									<div class="flex gap-3 w-full">
										<div class="flex flex-col flex-1">
											<div class=" mb-1 text-xs text-gray-500">{$i18n.t('Role')}</div>
											<div class="flex-1">
												<select
													class="w-full dark:bg-gray-900 text-sm bg-transparent disabled:text-gray-500 dark:disabled:text-gray-500 outline-hidden"
													bind:value={_user.role}
													disabled={_user.id == sessionUser.id}
													required
												>
													<option value="admin">{$i18n.t('Admin')}</option>
													<option value="user">{$i18n.t('User')}</option>
													<option value="pending">{$i18n.t('Pending')}</option>
												</select>
											</div>
										</div>
										<div class="flex flex-col flex-1">
											<div class=" mb-1 text-xs text-gray-500">{$i18n.t('Name')}</div>
											<div class="flex-1">
												<input
													class="w-full text-sm bg-transparent outline-hidden"
													type="text"
													bind:value={_user.name}
													placeholder={$i18n.t('Enter Your Name')}
													autocomplete="off"
													required
												/>
											</div>
										</div>
									</div>

									<div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
										<div>
											<label for="user-credit" class="mb-1 block text-xs text-gray-500"
												>{$i18n.t('Credit')}</label
											>
											<div class="flex items-center gap-2">
												<input
													id="user-credit"
													class="w-full min-w-0 text-sm bg-transparent outline-hidden"
													type="number"
													step="0.000000000001"
													bind:value={_user.credit}
													disabled={creditSaving}
												/>
												<button
													type="button"
													class="inline-flex shrink-0 items-center whitespace-nowrap px-0.5 py-0.5 text-xs text-gray-400 transition-colors hover:text-gray-800 disabled:opacity-50 dark:hover:text-gray-200"
													disabled={creditSaving}
													on:click={applyCredit}>{$i18n.t('Apply')}</button
												>
											</div>
										</div>
										<div>
											<label for="user-reset-cards" class="mb-1 block text-xs text-gray-500"
												>{$i18n.t('Reset Cards')}</label
											>
											<div class="flex items-center gap-2">
												<input
													id="user-reset-cards"
													class="w-full min-w-0 text-sm bg-transparent outline-hidden"
													type="number"
													min="0"
													max={MAX_RESET_CARD_GRANT}
													step="1"
													bind:value={currentCards}
													disabled={subscriptionLoading || subscriptionStatus?.status !== 'active'}
												/>
												<button
													type="button"
													class="inline-flex shrink-0 items-center whitespace-nowrap px-0.5 py-0.5 text-xs text-gray-400 transition-colors hover:text-gray-800 disabled:opacity-50 dark:hover:text-gray-200"
													disabled={subscriptionLoading || subscriptionStatus?.status !== 'active'}
													on:click={setCurrentCards}>{$i18n.t('Apply')}</button
												>
											</div>
										</div>
									</div>
									<div class="flex flex-col w-full">
										{#if !subscriptionStatus}
											<div class="text-xs text-gray-500 flex items-center gap-2">
												<Spinner className="size-4" />
												<span>{$i18n.t('Loading...')}</span>
											</div>
										{:else}
											<div class="text-xs space-y-3">
												<div class="grid grid-cols-2 sm:grid-cols-3 gap-4">
													<div>
														<div class="text-gray-500 mb-0.5">{$i18n.t('Cycle allowance')}</div>
														<div class="text-gray-700 dark:text-gray-300 font-medium">
															{subscriptionStatus.balance_reset?.reset_credit == null
																? '-'
																: formatCredit(subscriptionStatus.balance_reset.reset_credit)}
														</div>
													</div>
													<div>
														<div class="text-gray-500 mb-0.5">{$i18n.t('Subscription Status')}</div>
														<div class="text-gray-700 dark:text-gray-300 font-medium">
															{simpleSubscriptionStatus(subscriptionStatus)}
														</div>
													</div>
													<div>
														<div class="text-gray-500 mb-0.5">
															{$i18n.t('Reset cards per period')}
														</div>
														<div class="text-gray-700 dark:text-gray-300 font-medium">
															{Number(subscriptionStatus.subscription?.reset_cards_per_period ?? 0)}
														</div>
													</div>
													<div>
														<div class="text-gray-500 mb-0.5">{$i18n.t('Update Time')}</div>
														<div class="text-gray-700 dark:text-gray-300 font-medium">
															{updateTimeValue(subscriptionStatus)}
														</div>
													</div>
													<div>
														<div class="text-gray-500 mb-0.5">{$i18n.t('Next Update')}</div>
														<div class="text-gray-700 dark:text-gray-300 font-medium">
															{nextUpdateValue(subscriptionStatus)}
														</div>
													</div>
													<div>
														<div class="text-gray-500 mb-0.5">{$i18n.t('Subscription Due')}</div>
														<div class="text-gray-700 dark:text-gray-300 font-medium">
															{endsAtValue(subscriptionStatus)}
														</div>
													</div>
												</div>
												<div class="pt-2 border-t border-gray-100 dark:border-gray-850/50">
													<div class="flex flex-col sm:flex-row sm:items-center gap-2">
														{#if manageSelection !== 'end_date'}
															<div
																class="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-gray-500 select-none min-w-0"
															>
																<span class="text-gray-400 shrink-0">{$i18n.t('Mode')}:</span>
																<div class="flex items-center gap-2 text-gray-500 select-none">
																	<button
																		type="button"
																		class="px-0.5 py-0.5 transition-colors disabled:opacity-50 disabled:cursor-not-allowed {upgradeMode ===
																		'accumulate'
																			? 'text-gray-900 dark:text-gray-100 font-medium'
																			: 'text-gray-400 hover:text-gray-800 dark:hover:text-gray-200'}"
																		on:click={() => {
																			upgradeMode = 'accumulate';
																			manageSelectionDirty = true;
																		}}
																		disabled={subscriptionLoading}
																	>
																		{$i18n.t('Accumulate')}
																	</button>
																	<span class="text-gray-300 dark:text-gray-700">·</span>
																	<button
																		type="button"
																		class="px-0.5 py-0.5 transition-colors disabled:opacity-50 disabled:cursor-not-allowed {upgradeMode ===
																		'reset'
																			? 'text-gray-900 dark:text-gray-100 font-medium'
																			: 'text-gray-400 hover:text-gray-800 dark:hover:text-gray-200'}"
																		on:click={() => {
																			upgradeMode = 'reset';
																			manageSelectionDirty = true;
																		}}
																		disabled={subscriptionLoading}
																	>
																		{$i18n.t('Reset')}
																	</button>
																</div>
															</div>
														{/if}
													</div>

													<div
														class="mt-2 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2"
													>
														<div
															class="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-gray-500 select-none min-w-0"
														>
															<span class="text-gray-400 shrink-0">{$i18n.t('Date')}:</span>
															<button
																type="button"
																disabled={subscriptionLoading}
																class="px-0.5 py-0.5 transition-colors disabled:opacity-50 disabled:cursor-not-allowed {manageSelection ===
																'trial'
																	? 'text-gray-900 dark:text-gray-100 font-medium'
																	: 'text-gray-400 hover:text-gray-800 dark:hover:text-gray-200'}"
																on:click={() => {
																	manageSelection = 'trial';
																	manageSelectionDirty = true;
																}}
															>
																{trialLabel()}
															</button>

															<span class="text-gray-300 dark:text-gray-700">·</span>

															{#each ADD_DAY_PRESETS as d (d)}
																<button
																	type="button"
																	disabled={subscriptionLoading}
																	class="px-0.5 py-0.5 transition-colors disabled:opacity-50 disabled:cursor-not-allowed {manageSelection ===
																	d
																		? 'text-gray-900 dark:text-gray-100 font-medium'
																		: 'text-gray-400 hover:text-gray-800 dark:hover:text-gray-200'}"
																	on:click={() => {
																		manageSelection = d;
																		manageSelectionDirty = true;
																	}}
																>
																	{addDaysLabel(d)}
																</button>
																<span class="text-gray-300 dark:text-gray-700">·</span>
															{/each}

															<div class="flex items-center gap-0.5">
																<button
																	type="button"
																	disabled={subscriptionLoading}
																	class="px-0.5 py-0.5 transition-colors disabled:opacity-50 disabled:cursor-not-allowed {manageSelection ===
																	'custom'
																		? 'text-gray-900 dark:text-gray-100 font-medium'
																		: 'text-gray-400 hover:text-gray-800 dark:hover:text-gray-200'}"
																	on:click={() => {
																		manageSelection = 'custom';
																		manageSelectionDirty = true;
																	}}
																>
																	+
																</button>
																<input
																	class="w-10 text-xs text-center bg-transparent outline-hidden border-b transition-colors {manageSelection ===
																	'custom'
																		? 'border-gray-500 dark:border-gray-300 text-gray-900 dark:text-gray-100'
																		: 'border-gray-200 dark:border-gray-700 text-gray-400'}"
																	type="number"
																	min="1"
																	step="1"
																	placeholder="—"
																	bind:value={customAddDays}
																	on:focus={() => {
																		manageSelection = 'custom';
																		manageSelectionDirty = true;
																	}}
																	on:input={() => (manageSelectionDirty = true)}
																	on:keydown={(e) => {
																		if (e.key === 'Enter') applyManageSelection();
																	}}
																	disabled={subscriptionLoading}
																/>
																<span
																	class="transition-colors {manageSelection === 'custom'
																		? 'text-gray-900 dark:text-gray-100'
																		: 'text-gray-400'}">{$i18n.t('Day Short')}</span
																>
															</div>

															<span class="text-gray-300 dark:text-gray-700">·</span>

															<div class="flex items-center gap-1">
																<button
																	type="button"
																	disabled={subscriptionLoading}
																	class="px-0.5 py-0.5 transition-colors disabled:opacity-50 disabled:cursor-not-allowed {manageSelection ===
																	'end_date'
																		? 'text-gray-900 dark:text-gray-100 font-medium'
																		: 'text-gray-400 hover:text-gray-800 dark:hover:text-gray-200'}"
																	on:click={() => {
																		manageSelection = 'end_date';
																		manageSelectionDirty = true;
																	}}
																>
																	{$i18n.t('Set end date')}
																</button>
																{#if manageSelection === 'end_date'}
																	<input
																		class="text-xs bg-transparent outline-hidden border-b border-gray-500 dark:border-gray-300 text-gray-900 dark:text-gray-100"
																		type="date"
																		max={PERMANENT_END_DATE}
																		bind:value={endDateInput}
																		disabled={subscriptionLoading}
																	/>
																	<button
																		type="button"
																		disabled={subscriptionLoading}
																		class="px-0.5 py-0.5 transition-colors disabled:opacity-50 {endDateInput ===
																		PERMANENT_END_DATE
																			? 'text-gray-900 dark:text-gray-100 font-medium'
																			: 'text-gray-400 hover:text-gray-800 dark:hover:text-gray-200'}"
																		on:click={() => {
																			endDateInput = PERMANENT_END_DATE;
																			manageSelectionDirty = true;
																		}}
																	>
																		{$i18n.t('Permanent')}
																	</button>
																{/if}
															</div>
														</div>

														<button
															type="button"
															disabled={subscriptionLoading ||
																(manageSelectionDirty
																	? !canApplyManage(manageSelection, endDateInput)
																	: !subscriptionStatus?.subscription ||
																		clampCount(
																			resetCardsPerPeriodInput,
																			MAX_RESET_CARDS_PER_PERIOD
																		) ===
																			Number(
																				subscriptionStatus.subscription.reset_cards_per_period ?? 0
																			))}
															class="inline-flex shrink-0 items-center gap-1 whitespace-nowrap px-0.5 py-0.5 text-xs text-gray-400 transition-colors hover:text-gray-800 disabled:opacity-50 disabled:cursor-not-allowed dark:hover:text-gray-200 select-none self-end sm:self-center"
															on:click={applySubscriptionSettings}
														>
															<span class="inline-flex w-3 justify-center">
																{#if subscriptionLoading && subscriptionPendingAction === 'apply_manage'}
																	<Spinner className="size-3" />
																{/if}
															</span>
															<span
																>{manageSelection === 'end_date' && endDatePreview
																	? $i18n.t('Confirm')
																	: $i18n.t('Apply')}</span
															>
														</button>
													</div>

													<div class="mt-2 flex items-center gap-2 text-xs">
														<label for="period-reset-cards" class="text-gray-500"
															>{$i18n.t('Reset cards per period')}</label
														>
														<input
															id="period-reset-cards"
															type="number"
															min="0"
															max={MAX_RESET_CARDS_PER_PERIOD}
															step="1"
															bind:value={resetCardsPerPeriodInput}
															class="w-8 border-b border-gray-300 bg-transparent text-center outline-hidden transition-colors focus:border-gray-700 disabled:opacity-50 dark:border-gray-600 dark:focus:border-gray-300"
															disabled={subscriptionLoading}
														/>
														<span class="text-gray-500">{$i18n.t('cards')}</span>
													</div>
													{#if manageSelection === 'end_date' && endDatePreview}
														<div
															class="mt-2 rounded-lg bg-gray-50 dark:bg-gray-850/50 px-2.5 py-1.5 text-xs text-gray-600 dark:text-gray-300 space-y-0.5"
														>
															{#each endDatePreviewLines(endDatePreview) as line}
																<div>{line}</div>
															{/each}
														</div>
													{/if}
												</div>

												<div class="pt-2 border-t border-gray-100 dark:border-gray-850/50">
													<div class="mb-1 text-xs text-gray-500">{$i18n.t('Danger Zone')}</div>

													<div
														class="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2"
													>
														<div
															class="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-gray-500 select-none"
														>
															<button
																type="button"
																disabled={!dangerActionsEnabled}
																class="px-0.5 py-0.5 transition-colors disabled:opacity-50 disabled:cursor-not-allowed {dangerSelection ===
																'reset_balance'
																	? 'text-gray-900 dark:text-gray-100 font-medium'
																	: 'text-gray-400 hover:text-gray-800 dark:hover:text-gray-200'}"
																on:click={() => (dangerSelection = 'reset_balance')}
															>
																{$i18n.t('Reset Credit')}
															</button>
															<span class="text-gray-300 dark:text-gray-700">·</span>
															<button
																type="button"
																disabled={!dangerActionsEnabled}
																class="px-0.5 py-0.5 transition-colors disabled:opacity-50 disabled:cursor-not-allowed {dangerSelection ===
																'expire'
																	? 'text-gray-900 dark:text-gray-100 font-medium'
																	: 'text-gray-400 hover:text-gray-800 dark:hover:text-gray-200'}"
																on:click={() => (dangerSelection = 'expire')}
															>
																{$i18n.t('Expire now')}
															</button>
														</div>

														<button
															type="button"
															disabled={!dangerActionsEnabled || !dangerSelection}
															class="inline-flex items-center gap-1 px-0.5 py-0.5 text-gray-400 hover:text-gray-800 dark:hover:text-gray-200 disabled:opacity-50 disabled:cursor-not-allowed transition-colors select-none self-end sm:self-center"
															on:click={() => applyDangerSelection()}
														>
															<span class="inline-flex w-3 justify-center">
																{#if subscriptionLoading && (subscriptionPendingAction === 'reset_balance' || subscriptionPendingAction === 'expire')}
																	<Spinner className="size-3" />
																{/if}
															</span>
															<span>{$i18n.t('Apply')}</span>
														</button>
													</div>
												</div>

												<div class="pt-2 border-t border-gray-100 dark:border-gray-850/50">
													<div class="mb-1 text-xs text-gray-500">
														{$i18n.t('Subscription History')}
													</div>

													<div
														class="text-[11px] text-gray-400 flex items-center justify-between px-0.5 select-none"
													>
														<span>{$i18n.t('Date')}</span>
														<span>{$i18n.t('Action')}</span>
													</div>

													<div class="mt-1 h-20 overflow-y-auto pr-1">
														{#if subscriptionEventsLoading}
															<div class="py-2 flex justify-center">
																<Spinner className="size-4" />
															</div>
														{:else if subscriptionEvents.length === 0}
															<div class="py-2 text-center text-gray-400">
																{$i18n.t('No data')}
															</div>
														{:else}
															<div class="space-y-1">
																{#each subscriptionEvents as ev (ev.id)}
																	<div
																		class="flex items-baseline justify-between gap-2 text-gray-500"
																	>
																		<span class="truncate"
																			>{formatShanghai(ev.created_at, subscriptionStatus)}</span
																		>
																		<span class="truncate text-gray-700 dark:text-gray-300">
																			{subscriptionEventLabelShort(ev.action, $i18n.language)}
																		</span>
																	</div>
																{/each}
															</div>
														{/if}
													</div>
												</div>
											</div>
										{/if}
									</div>

									<div class="flex flex-col w-full">
										<div class=" mb-1 text-xs text-gray-500">{$i18n.t('Email')}</div>

										<div class="flex-1">
											<input
												class="w-full text-sm bg-transparent disabled:text-gray-500 dark:disabled:text-gray-500 outline-hidden"
												type="email"
												bind:value={_user.email}
												placeholder={$i18n.t('Enter Your Email')}
												autocomplete="off"
												required
											/>
										</div>
									</div>

									{#if _user?.oauth}
										<div class="flex flex-col w-full">
											<div class=" mb-1 text-xs text-gray-500">{$i18n.t('OAuth ID')}</div>

											<div class="flex-1 text-sm break-all mb-1 flex flex-col space-y-1">
												{#each Object.keys(_user.oauth) as key}
													<div>
														<span class="text-gray-500">{key}</span>
														<span class="">{_user.oauth[key]?.sub}</span>
													</div>
												{/each}
											</div>
										</div>
									{/if}

									<div class="flex flex-col w-full">
										<div class=" mb-1 text-xs text-gray-500">{$i18n.t('New Password')}</div>

										<div class="flex-1">
											<SensitiveInput
												outerClassName="w-full flex flex-1 bg-transparent"
												inputClassName="w-full text-sm bg-transparent outline-hidden"
												type="password"
												placeholder={$i18n.t('Enter New Password')}
												bind:value={_user.password}
												autocomplete="new-password"
												required={false}
											/>
										</div>
									</div>
								</div>
							</div>
						</div>

						<div class="flex justify-end pt-3 text-sm font-medium">
							<button
								class="px-3.5 py-1.5 text-sm font-medium bg-black hover:bg-gray-900 text-white dark:bg-white dark:text-black dark:hover:bg-gray-100 transition rounded-full flex flex-row space-x-1 items-center"
								type="submit"
							>
								{$i18n.t('Save')}
							</button>
						</div>
					</div>
				</form>
			</div>
		</div>
	</div>
</Modal>

<style>
	input::-webkit-outer-spin-button,
	input::-webkit-inner-spin-button {
		/* display: none; <- Crashes Chrome on hover */
		-webkit-appearance: none;
		margin: 0; /* <-- Apparently some margin are still there even though it's hidden */
	}

	input[type='number'] {
		-moz-appearance: textfield; /* Firefox */
	}
</style>
