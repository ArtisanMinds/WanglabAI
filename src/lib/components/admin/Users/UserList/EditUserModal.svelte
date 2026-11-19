<script lang="ts">
	import { v4 as uuidv4 } from 'uuid';
	import { toast } from 'svelte-sonner';
	import dayjs from 'dayjs';
	import { createEventDispatcher } from 'svelte';
	import { getContext } from 'svelte';

	import { goto } from '$app/navigation';

	import { getUserById, updateUserById, getUserGroupsById } from '$lib/apis/users';
	import {
		extendSubscription,
		expireSubscription,
		getUserSubscriptionStatus,
		applySubscriptionAdjustment,
		listUserSubscriptionEvents,
		previewSubscriptionEndDate,
		resetSubscriptionBalance
	} from '$lib/apis/subscriptions';

	import Modal from '$lib/components/common/Modal.svelte';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import localizedFormat from 'dayjs/plugin/localizedFormat';
	import XMark from '$lib/components/icons/XMark.svelte';
	import SensitiveInput from '$lib/components/common/SensitiveInput.svelte';
	import UserProfileImage from '$lib/components/chat/Settings/Account/UserProfileImage.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import ResearchGroupMemberships from './ResearchGroupMemberships.svelte';
	import { config } from '$lib/stores';
	import {
		formatCredit,
		creditAdjustmentValues,
		formatSubscriptionDate,
		PERMANENT_END_DATE,
		formatResetTime,
		getSubscriptionNextUpdateAt,
		subscriptionEventLabelShort,
		subscriptionEventDetails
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
			subscriptionRequestSeq++;
			subscriptionStatus = null;
			subscriptionEvents = [];
			subscriptionPendingAction = null;
			manageSelection = ADD_DAY_PRESETS[0];
			manageSelectionDirty = false;
			manageModeDirty = false;
			upgradeMode = 'accumulate';
			permanentCardGrant = 0;
			subscriptionOperation = null;
			creditAdjustmentMode = 'increase';
			cardAdjustmentMode = 'increase';
			creditIncrease = 0;
			creditIncreaseRaw = '0';
			resetCardIncrease = 0;
			resetCardAdjustmentType = 'permanent';
			adjustmentConfirmation = null;
			showAdjustmentConfirm = false;
			creditAdjustmentResult = null;
			cardAdjustmentResult = null;
			endDateInput = '';
			endDatePreview = null;
			_user = { ...selectedUser };
			_user.password = '';
			_user.aliases = _user.aliases || '';
			_user.user_tags = _user.user_tags || '';
			const creditValue = Number((_user as any)?.credit ?? 0);
			_user.credit = Number.isFinite(creditValue) ? creditValue : 0;
			creditBalanceRaw = String(selectedUser.credit ?? 0);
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
	let manageModeDirty = false;
	let customAddDays: number = DEFAULT_CUSTOM_ADD_DAYS;
	type DangerSelection = 'reset_balance' | 'expire';
	let dangerSelection: DangerSelection | null = null;

	const MAX_RESET_CARDS_PER_PERIOD = 100;
	const MAX_RESET_CARD_GRANT = 1000;
	let resetCardsPerPeriodInput = 0;
	let permanentCardGrant = 0;
	let subscriptionOperation: { signature: string; id: string } | null = null;
	type CardAdjustmentType = 'permanent' | 'period';
	type AdjustmentKind = 'credit' | 'cards';
	type AdjustmentMode = 'increase' | 'set';
	const adjustmentKinds: AdjustmentKind[] = ['credit', 'cards'];
	const adjustmentModes: AdjustmentMode[] = ['increase', 'set'];
	let creditAdjustmentMode: AdjustmentMode = 'increase';
	let cardAdjustmentMode: AdjustmentMode = 'increase';
	type AdjustmentPreview = {
		kind: AdjustmentKind;
		mode: AdjustmentMode;
		afterRaw?: string;
		cardType: CardAdjustmentType;
		userId: string;
		before: number;
		after: number;
		delta: number;
		requestId: string;
		expectedCredit?: string;
		deltaRaw?: string;
	};
	let creditIncrease = 0;
	let creditIncreaseRaw = '0';
	let creditBalanceRaw = '0';
	let resetCardIncrease = 0;
	let resetCardAdjustmentType: CardAdjustmentType = 'permanent';
	let adjustmentSaving = false;
	let showAdjustmentConfirm = false;
	let adjustmentConfirmation: AdjustmentPreview | null = null;
	let creditAdjustmentResult: AdjustmentPreview | null = null;
	let cardAdjustmentResult: AdjustmentPreview | null = null;

	// "Set end date": ends_at becomes that day 06:00; preview first, then confirm.
	let endDateInput = '';
	let endDatePreview: any = null;
	let endDatePreviewFor = '';
	let endDatePreviewMode: 'accumulate' | 'reset' = upgradeMode;
	$: if (endDateInput !== endDatePreviewFor || upgradeMode !== endDatePreviewMode)
		endDatePreview = null;

	const clampCount = (value: unknown, max: number): number => {
		const n = Math.floor(Number(value ?? 0));
		return Number.isFinite(n) ? Math.min(max, Math.max(0, n)) : 0;
	};

	const syncResetCardInputs = (statusObj: any, syncPolicy = true) => {
		if (syncPolicy)
			resetCardsPerPeriodInput = Number(statusObj?.subscription?.reset_cards_per_period ?? 0) || 0;
		if (statusObj?.credit != null && Number.isFinite(Number(statusObj.credit))) {
			_user.credit = Number(statusObj.credit);
			creditBalanceRaw = String(statusObj.credit);
		}
	};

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
			toast.error(String((error as any)?.message ?? error));
		});

		if (res) {
			dispatch('save');
			show = false;
		}
	};

	const loadUserGroups = async () => {
		const userId = selectedUser?.id;
		if (!userId) return;
		userGroups = null;

		const groups = await getUserGroupsById(localStorage.token, userId).catch((error) => {
			toast.error(String((error as any)?.message ?? error));
			return null;
		});
		if (userId === selectedUser?.id) userGroups = groups;
	};

	const loadSubscription = async () => {
		if (!selectedUser?.id) return;
		const userId = selectedUser.id;
		const seq = subscriptionRequestSeq;
		subscriptionLoading = true;
		const status = await getUserSubscriptionStatus(localStorage.token, userId).catch((error) => {
			toast.error(String((error as any)?.message ?? error));
			return null;
		});
		if (seq !== subscriptionRequestSeq || userId !== selectedUser?.id) return;
		subscriptionStatus = status;
		if (status) syncResetCardInputs(status);
		manageSelectionDirty = false;
		manageModeDirty = false;
		subscriptionLoading = false;
		await loadSubscriptionEvents();
	};

	const loadSubscriptionEvents = async () => {
		if (!selectedUser?.id) return;
		const userId = selectedUser.id;
		subscriptionEventsLoading = true;
		const events =
			(await listUserSubscriptionEvents(localStorage.token, userId, 30, 0).catch(() => null)) ?? [];
		if (userId !== selectedUser?.id) return;
		subscriptionEvents = events;
		subscriptionEventsLoading = false;
	};

	const refreshUserCredit = async () => {
		if (!selectedUser?.id) return;
		const userId = selectedUser.id;
		const res = await getUserById(localStorage.token, userId).catch((error) => {
			toast.error(String((error as any)?.message ?? error));
			return null;
		});
		if (userId === selectedUser?.id && res && typeof res.credit !== 'undefined') {
			const creditValue = Number(res.credit ?? _user.credit ?? 0);
			_user.credit = Number.isFinite(creditValue) ? creditValue : _user.credit;
			if (Number.isFinite(creditValue)) creditBalanceRaw = String(res.credit);
		}
	};

	const runSubscriptionRequest = async (
		runner: () => Promise<any>,
		pendingAction: string | null = null
	) => {
		if (subscriptionLoading || adjustmentSaving) return null;
		const userId = selectedUser?.id;
		const seq = ++subscriptionRequestSeq;
		subscriptionPendingAction = pendingAction;
		subscriptionLoading = true;
		const res = await runner().catch((error) => {
			toast.error(String((error as any)?.message ?? error));
			return null;
		});

		if (seq !== subscriptionRequestSeq || userId !== selectedUser?.id) return null;
		if (res) {
			subscriptionStatus = res;
			syncResetCardInputs(res);
		}
		await refreshUserCredit();
		await loadSubscriptionEvents();
		if (res) dispatch('save');
		subscriptionLoading = false;
		subscriptionPendingAction = null;
		return res;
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

	const canApplyManage = (
		selection: SubscriptionManageSelection,
		dateValue: string,
		customDays: number
	): boolean =>
		selection === 'end_date'
			? /^\d{4}-\d{2}-\d{2}$/.test(dateValue)
			: selection === 'trial' ||
				(Number.isInteger(selection === 'custom' ? customDays : selection) &&
					Number(selection === 'custom' ? customDays : selection) > 0);

	const previewEndDate = async () => {
		const value = endDateInput;
		const mode = upgradeMode;
		const userId = selectedUser.id;
		const res = await previewSubscriptionEndDate(
			localStorage.token,
			userId,
			value,
			undefined,
			mode
		).catch((error) => {
			toast.error(String((error as any)?.message ?? error));
			return null;
		});
		if (userId !== selectedUser?.id || value !== endDateInput || mode !== upgradeMode) return;
		endDatePreviewFor = value;
		endDatePreviewMode = mode;
		endDatePreview = res;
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
		return lines;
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

	const applySubscriptionSettings = async () => {
		if (
			!selectedUser?.id ||
			subscriptionLoading ||
			adjustmentSaving ||
			!canApplySubscriptionSettings()
		)
			return;
		const payload: Record<string, any> = {
			upgrade_mode: upgradeMode,
			reset_cards_per_period: clampCount(resetCardsPerPeriodInput, MAX_RESET_CARDS_PER_PERIOD),
			permanent_reset_cards: clampCount(permanentCardGrant, MAX_RESET_CARD_GRANT)
		};
		if (manageSelectionDirty) {
			if (manageSelection === 'end_date') {
				if (
					!endDatePreview ||
					endDatePreviewFor !== endDateInput ||
					endDatePreviewMode !== upgradeMode
				) {
					subscriptionPendingAction = 'apply_manage';
					subscriptionLoading = true;
					await previewEndDate();
					subscriptionLoading = false;
					subscriptionPendingAction = null;
					return;
				}
				payload.ends_on = endDateInput;
			} else {
				const sel = getManageSelection();
				if (!sel) return;
				payload.days = sel.days;
				payload.balance_reset_interval_days = sel.intervalDays;
				if (sel.plan) payload.plan = sel.plan;
			}
		}
		const signature = JSON.stringify({ userId: selectedUser.id, ...payload });
		if (subscriptionOperation?.signature !== signature) {
			subscriptionOperation = { signature, id: uuidv4() };
		}
		payload.operation_id = subscriptionOperation.id;
		const userId = selectedUser.id;
		const res = await runSubscriptionRequest(
			() => extendSubscription(localStorage.token, userId, payload),
			'apply_manage'
		);
		if (res) {
			manageSelectionDirty = false;
			manageModeDirty = false;
			permanentCardGrant = 0;
			subscriptionOperation = null;
			endDatePreview = null;
			endDatePreviewFor = '';
		}
	};

	const validCount = (value: number, max: number): boolean =>
		Number.isInteger(value) && value >= 0 && value <= max;

	const canApplySubscriptionSettings = (): boolean => {
		if (
			!validCount(resetCardsPerPeriodInput, MAX_RESET_CARDS_PER_PERIOD) ||
			!validCount(permanentCardGrant, MAX_RESET_CARD_GRANT)
		)
			return false;
		if (manageSelectionDirty) return canApplyManage(manageSelection, endDateInput, customAddDays);
		return (
			!!subscriptionStatus?.subscription &&
			(resetCardsPerPeriodInput !==
				Number(subscriptionStatus.subscription.reset_cards_per_period ?? 0) ||
				permanentCardGrant > 0 ||
				manageModeDirty)
		);
	};
	$: subscriptionSettingsReady =
		validCount(resetCardsPerPeriodInput, MAX_RESET_CARDS_PER_PERIOD) &&
		validCount(permanentCardGrant, MAX_RESET_CARD_GRANT) &&
		(manageSelectionDirty
			? canApplyManage(manageSelection, endDateInput, customAddDays)
			: !!subscriptionStatus?.subscription &&
				(resetCardsPerPeriodInput !==
					Number(subscriptionStatus.subscription.reset_cards_per_period ?? 0) ||
					permanentCardGrant > 0 ||
					manageModeDirty));

	const cardBalance = (cardType: CardAdjustmentType, status = subscriptionStatus): number =>
		Number(
			cardType === 'permanent'
				? (status?.permanent_reset_cards ?? 0)
				: (status?.period_reset_cards ?? status?.reset_cards ?? 0)
		);

	const adjustmentDraft = (
		kind: AdjustmentKind,
		mode: AdjustmentMode,
		amount: number,
		raw: string,
		beforeRaw: string,
		cards: number
	) => {
		if (!Number.isFinite(amount) || amount < 0) return null;
		if (kind === 'credit') return creditAdjustmentValues(beforeRaw, raw, mode);
		if (!Number.isInteger(amount)) return null;
		const after = mode === 'set' ? amount : cards + amount;
		const delta = after - cards;
		if (!delta || Math.abs(delta) > MAX_RESET_CARD_GRANT) return null;
		return { before: String(cards), after: String(after), delta: String(delta) };
	};

	const changeAdjustmentMode = (kind: AdjustmentKind, mode: AdjustmentMode) => {
		if (adjustmentSaving || subscriptionLoading) return;
		if (kind === 'credit') {
			if (creditAdjustmentMode === mode) return;
			creditAdjustmentMode = mode;
			creditIncreaseRaw = mode === 'set' ? creditBalanceRaw : '0';
			creditIncrease = Number(creditIncreaseRaw);
			creditAdjustmentResult = null;
		} else {
			if (cardAdjustmentMode === mode) return;
			cardAdjustmentMode = mode;
			resetCardIncrease = mode === 'set' ? cardBalance(resetCardAdjustmentType) : 0;
			cardAdjustmentResult = null;
		}
		adjustmentConfirmation = null;
	};

	const changeCardAdjustmentType = (cardType: CardAdjustmentType) => {
		if (adjustmentSaving || subscriptionLoading || cardType === resetCardAdjustmentType) return;
		resetCardAdjustmentType = cardType;
		resetCardIncrease = cardAdjustmentMode === 'set' ? cardBalance(cardType) : 0;
		cardAdjustmentResult = null;
		adjustmentConfirmation = null;
	};

	const adjustmentText = (before: string | number, after: string | number) =>
		`${formatCredit(before, 12)} → ${formatCredit(after, 12)}`;

	const previewAdjustment = (kind: AdjustmentKind) => {
		if (!selectedUser?.id || subscriptionLoading || adjustmentSaving) return;
		if (kind === 'cards' && resetCardAdjustmentType === 'period' && subscriptionStatus?.status !== 'active') return;
		const mode = kind === 'credit' ? creditAdjustmentMode : cardAdjustmentMode;
		const draft = adjustmentDraft(kind, mode, kind === 'credit' ? creditIncrease : resetCardIncrease,
			creditIncreaseRaw, creditBalanceRaw, cardBalance(resetCardAdjustmentType));
		if (!draft) return;
		const before = Number(draft.before);
		const delta = Number(draft.delta);
		const previous = adjustmentConfirmation;
		const unchanged = previous?.kind === kind && previous?.mode === mode &&
			previous?.cardType === resetCardAdjustmentType && previous?.userId === selectedUser.id &&
			previous?.before === before && previous?.deltaRaw === draft.delta &&
			(kind !== 'credit' || previous?.expectedCredit === creditBalanceRaw);
		adjustmentConfirmation = {
			kind, mode, cardType: resetCardAdjustmentType, userId: selectedUser.id,
			before, after: Number(draft.after), afterRaw: draft.after, delta, deltaRaw: draft.delta,
			...(kind === 'credit' ? { expectedCredit: creditBalanceRaw } : {}),
			requestId: unchanged ? previous.requestId : uuidv4()
		};
		showAdjustmentConfirm = true;
	};

	const applyAdjustment = async () => {
		const preview = adjustmentConfirmation;
		if (!preview || adjustmentSaving || subscriptionLoading || preview.userId !== selectedUser?.id)
			return;
		adjustmentSaving = true;
		const seq = subscriptionRequestSeq;
		const payload: Parameters<typeof applySubscriptionAdjustment>[2] = {
			request_id: preview.requestId
		};
		if (preview.kind === 'credit') {
			payload.credit_delta = preview.deltaRaw ?? String(preview.delta);
			payload.expected_credit = preview.expectedCredit ?? String(preview.before);
		} else if (preview.cardType === 'permanent') {
			payload.permanent_reset_cards_delta = preview.delta;
			payload.expected_permanent_reset_cards = preview.before;
		} else {
			payload.period_reset_cards_delta = preview.delta;
			payload.expected_period_reset_cards = preview.before;
		}
		try {
			const res = await applySubscriptionAdjustment(localStorage.token, preview.userId, payload);
			if (preview.userId !== selectedUser?.id || seq !== subscriptionRequestSeq) return;
			if (res?.status) {
				subscriptionStatus = res.status;
				syncResetCardInputs(res.status, false);
			}
			const field = preview.kind === 'credit' ? 'credit' : `${preview.cardType}_reset_cards`;
			const actual = res.adjustment;
			const result = {
				...preview,
				before: Number(actual[`${field}_before`]),
				after: Number(actual[`${field}_after`]),
				delta: Number(actual[`${field}_delta`]),
				deltaRaw: String(actual[`${field}_delta`])
			};
			if (preview.kind === 'credit') {
				_user.credit = Number(res.status?.credit ?? result.after);
				creditIncreaseRaw = creditAdjustmentMode === 'set' ? creditBalanceRaw : '0';
				creditIncrease = Number(creditIncreaseRaw);
				creditAdjustmentResult = result;
			} else {
				resetCardIncrease = cardAdjustmentMode === 'set' ? result.after : 0;
				cardAdjustmentResult = result;
			}
			adjustmentConfirmation = null;
			dispatch('save');
			await loadSubscriptionEvents();
		} catch (error) {
			if (preview.userId !== selectedUser?.id || seq !== subscriptionRequestSeq) return;
			const detail = error as any;
			if (detail?.code === 'balance_changed' || detail?.code === 'balance_conflict') {
				adjustmentConfirmation = null;
				const status = await getUserSubscriptionStatus(localStorage.token, preview.userId).catch(
					() => null
				);
				if (status && preview.userId === selectedUser?.id && seq === subscriptionRequestSeq) {
					subscriptionStatus = status;
					syncResetCardInputs(status, false);
				}
				toast.error($i18n.t('Balance changed. Review the updated amounts and apply again.'));
			} else {
				toast.error(String(detail?.message ?? detail));
			}
		} finally {
			adjustmentSaving = false;
		}
	};

	const canUseDangerActions = (statusObj: any): boolean => {
		return statusObj?.status === 'active';
	};

	$: dangerActionsEnabled =
		canUseDangerActions(subscriptionStatus) && !subscriptionLoading && !adjustmentSaving;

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
						<div class="flex flex-col sm:flex-row self-center w-full">
							<div class="self-start -mb-12 sm:mb-0 sm:mr-6 shrink-0">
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

									{#if sessionUser?.role === 'admin' && $config?.features?.enable_library && selectedUser?.id}
										{#key selectedUser.id}
											<ResearchGroupMemberships userId={selectedUser.id} userTags={_user.user_tags} onChanged={loadUserGroups} />
										{/key}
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
											<div class=" mb-1 text-xs text-gray-500">{$i18n.t('Platform role')}</div>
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

									<div class="grid grid-cols-2 gap-4">
										<div>
											<div class="mb-1 text-xs text-gray-500">{$i18n.t('Credit')}</div>
											<div class="text-sm text-gray-700 dark:text-gray-300 font-medium">
												{formatCredit(_user.credit, 12)}
											</div>
										</div>
										<div>
											<div class="mb-1 text-xs text-gray-500">{$i18n.t('Reset Cards')}</div>
											<div class="flex flex-wrap items-baseline gap-x-2 text-sm text-gray-700 dark:text-gray-300 font-medium tabular-nums">
												{#if subscriptionStatus}
													<span><span class="text-xs font-normal text-gray-500">{$i18n.t('This period')}</span> {cardBalance('period', subscriptionStatus)}</span>
													<span class="text-gray-400" aria-hidden="true">·</span>
													<span><span class="text-xs font-normal text-gray-500">{$i18n.t('Subscription')}</span> {cardBalance('permanent', subscriptionStatus)}</span>
												{:else}
													—
												{/if}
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
														<div class="text-gray-500 mb-0.5">
															{$i18n.t('Reset cards per period')}
														</div>
														<div class="text-gray-700 dark:text-gray-300 font-medium">
															{Number(subscriptionStatus.subscription?.reset_cards_per_period ?? 0)}
														</div>
													</div>
													<div>
														<div class="text-gray-500 mb-0.5">{$i18n.t('Subscription Status')}</div>
														<div class="text-gray-700 dark:text-gray-300 font-medium">
															{simpleSubscriptionStatus(subscriptionStatus)}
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
														<div
															class="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-gray-500 select-none min-w-0"
														>
															<Tooltip
																content={$i18n.t(
																	'Accumulate keeps the current period. Reset starts a new period now.'
																)}
																><span class="text-gray-400 shrink-0 cursor-help"
																	>{$i18n.t('Mode')}:</span
																></Tooltip
															>
															<div class="flex items-center gap-2 text-gray-500 select-none">
																<button
																	type="button"
																	class="px-0.5 py-0.5 transition-colors disabled:opacity-50 disabled:cursor-not-allowed {upgradeMode ===
																	'accumulate'
																		? 'text-gray-900 dark:text-gray-100 font-medium'
																		: 'text-gray-400 hover:text-gray-800 dark:hover:text-gray-200'}"
																	on:click={() => {
																		upgradeMode = 'accumulate';
																		manageModeDirty = true;
																	}}
																	disabled={subscriptionLoading || adjustmentSaving}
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
																		manageModeDirty = true;
																	}}
																	disabled={subscriptionLoading || adjustmentSaving}
																>
																	{$i18n.t('Reset')}
																</button>
															</div>
														</div>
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
																disabled={subscriptionLoading || adjustmentSaving}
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
																	disabled={subscriptionLoading || adjustmentSaving}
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
																	disabled={subscriptionLoading || adjustmentSaving}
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
																		if (e.key === 'Enter') {
																			e.preventDefault();
																			applySubscriptionSettings();
																		}
																	}}
																	disabled={subscriptionLoading || adjustmentSaving}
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
																	disabled={subscriptionLoading || adjustmentSaving}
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
																		on:input={() => (manageSelectionDirty = true)}
																		disabled={subscriptionLoading || adjustmentSaving}
																	/>
																	<button
																		type="button"
																		disabled={subscriptionLoading || adjustmentSaving}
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
													</div>

													<div class="mt-2 flex flex-wrap items-center gap-x-5 gap-y-2">
														<div class="flex items-center gap-2">
															<Tooltip
																content={$i18n.t(
																	'Period cards are replaced at each period start and expire at the period end.'
																)}
																><label for="period-reset-cards" class="text-gray-500 cursor-help"
																	>{$i18n.t('Reset cards per period')}</label
																></Tooltip
															>
															<input
																id="period-reset-cards"
																type="number"
																min="0"
																max={MAX_RESET_CARDS_PER_PERIOD}
																step="1"
																bind:value={resetCardsPerPeriodInput}
																on:keydown={(event) => {
																	if (event.key === 'Enter') {
																		event.preventDefault();
																		applySubscriptionSettings();
																	}
																}}
																class="w-8 border-b border-gray-300 bg-transparent text-center outline-hidden transition-colors focus:border-gray-700 disabled:opacity-50 dark:border-gray-600 dark:focus:border-gray-300"
																disabled={subscriptionLoading || adjustmentSaving}
															/>
															<span class="text-gray-500">{$i18n.t('cards')}</span>
														</div>
														<div class="flex items-center gap-2">
															<Tooltip
																content={$i18n.t(
																	'Added once and usable during an active subscription. Period cards are used first.'
																)}
																><label for="permanent-card-grant" class="text-gray-500 cursor-help"
																	>{$i18n.t('Subscription card grant')}</label
																></Tooltip
															>
															<input
																id="permanent-card-grant"
																type="number"
																min="0"
																max={MAX_RESET_CARD_GRANT}
																step="1"
																bind:value={permanentCardGrant}
																on:keydown={(event) => {
																	if (event.key === 'Enter') {
																		event.preventDefault();
																		applySubscriptionSettings();
																	}
																}}
																class="w-8 border-b border-gray-300 bg-transparent text-center outline-hidden transition-colors focus:border-gray-700 disabled:opacity-50 dark:border-gray-600 dark:focus:border-gray-300"
																disabled={subscriptionLoading || adjustmentSaving}
															/>
															<span class="text-gray-500">{$i18n.t('cards')}</span>
														</div>
														<div class="ml-auto">
															<button
																type="button"
																disabled={subscriptionLoading ||
																	adjustmentSaving ||
																	!subscriptionSettingsReady}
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
													<div class="mb-2 text-xs text-gray-500">{$i18n.t('Adjustment')}</div>
													<div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
														{#each adjustmentKinds as kind}
															{@const isCredit = kind === 'credit'}
															{@const mode = isCredit ? creditAdjustmentMode : cardAdjustmentMode}
															{@const draft = adjustmentDraft(kind, mode, isCredit ? creditIncrease : resetCardIncrease, creditIncreaseRaw, creditBalanceRaw, cardBalance(resetCardAdjustmentType, subscriptionStatus))}
															{@const result = isCredit ? creditAdjustmentResult : cardAdjustmentResult?.cardType === resetCardAdjustmentType ? cardAdjustmentResult : null}
															{@const summary = draft ? adjustmentText(draft.before, draft.after) : result ? adjustmentText(result.before, result.after) : ''}
															{@const blocked = subscriptionLoading || adjustmentSaving || (!isCredit && resetCardAdjustmentType === 'period' && subscriptionStatus?.status !== 'active')}
															<div class="min-w-0" data-adjustment={kind}>
																{#if isCredit}
																	<div class="mb-1 py-0.5 text-gray-500">{$i18n.t('Credit')}</div>
																{:else}
																	<div
																		class="mb-1 flex flex-wrap items-center gap-x-2 gap-y-1 select-none"
																		aria-label={$i18n.t('Reset Cards')}
																	>
																		<Tooltip
																			content={$i18n.t(
																				'Period cards are replaced at each period start and expire at the period end.'
																			)}
																		>
																			<button
																				type="button"
																				aria-pressed={resetCardAdjustmentType === 'period'}
																				class="px-0.5 py-0.5 transition-colors disabled:opacity-50 disabled:cursor-not-allowed {resetCardAdjustmentType ===
																				'period'
																					? 'text-gray-900 dark:text-gray-100 font-medium'
																					: 'text-gray-400 hover:text-gray-800 dark:hover:text-gray-200'}"
																				disabled={subscriptionLoading ||
																					adjustmentSaving ||
																					subscriptionStatus?.status !== 'active'}
																				on:click={() => changeCardAdjustmentType('period')}
																				>{$i18n.t('Period reset cards')}</button
																			>
																		</Tooltip>
																		<span class="text-gray-300 dark:text-gray-700">·</span>
																		<Tooltip
																			content={$i18n.t('Available during an active subscription.')}
																		>
																			<button
																				type="button"
																				aria-pressed={resetCardAdjustmentType === 'permanent'}
																				class="px-0.5 py-0.5 transition-colors disabled:opacity-50 disabled:cursor-not-allowed {resetCardAdjustmentType ===
																				'permanent'
																					? 'text-gray-900 dark:text-gray-100 font-medium'
																					: 'text-gray-400 hover:text-gray-800 dark:hover:text-gray-200'}"
																				disabled={subscriptionLoading || adjustmentSaving}
																				on:click={() => changeCardAdjustmentType('permanent')}
																				>{$i18n.t('Subscription reset cards')}</button
																			>
																		</Tooltip>
																	</div>
																{/if}
																<div class="flex min-w-0 items-center gap-2" data-adjustment-controls>
																	<div class="flex shrink-0 items-center gap-1 select-none" role="group" aria-label={$i18n.t(isCredit ? 'Credit' : 'Reset Cards')}>
																		{#each adjustmentModes as option}
																			<button type="button" aria-pressed={mode === option} disabled={blocked}
																				class="px-0.5 py-0.5 transition-colors disabled:opacity-50 disabled:cursor-not-allowed {mode === option ? 'text-gray-900 dark:text-gray-100 font-medium' : 'text-gray-400 hover:text-gray-800 dark:hover:text-gray-200'}"
																				on:click={() => changeAdjustmentMode(kind, option)}>{$i18n.t(option === 'increase' ? 'Increase' : 'Set to')}</button>
																			{#if option === 'increase'}<span class="text-gray-300 dark:text-gray-700" aria-hidden="true">·</span>{/if}
																		{/each}
																	</div>
																	<input id={isCredit ? 'credit-increase' : 'reset-card-increase'} type="number" min="0"
																		max={isCredit || mode === 'set' ? undefined : MAX_RESET_CARD_GRANT} step={isCredit ? '0.000000000001' : '1'}
																		aria-label={`${$i18n.t(isCredit ? 'Credit' : 'Reset Cards')} · ${$i18n.t(mode === 'increase' ? 'Increase' : 'Set to')}`}
																		value={isCredit ? creditIncreaseRaw : resetCardIncrease}
																		on:input={(event) => {
																			if (isCredit) { creditIncreaseRaw = event.currentTarget.value; creditIncrease = event.currentTarget.valueAsNumber; }
																			else resetCardIncrease = event.currentTarget.valueAsNumber;
																		}}
																		on:keydown={(event) => { if (event.key === 'Enter') { event.preventDefault(); previewAdjustment(kind); } }}
																		class="w-16 shrink-0 border-b border-gray-300 bg-transparent text-center outline-hidden transition-colors focus:border-gray-700 disabled:opacity-50 dark:border-gray-600 dark:focus:border-gray-300"
																		disabled={blocked} />
																	<button type="button" class="shrink-0 px-0.5 py-0.5 text-gray-400 transition-colors hover:text-gray-800 disabled:opacity-50 disabled:cursor-not-allowed dark:hover:text-gray-200"
																		disabled={blocked || !draft} on:click={() => previewAdjustment(kind)}>{$i18n.t('Apply')}</button>
																	<Tooltip content={summary} className="min-w-0 flex-1 overflow-hidden">
																		<span class="block truncate text-right text-[11px] text-gray-500 tabular-nums" aria-live="polite">{summary}</span>
																	</Tooltip>
																</div>
															</div>
														{/each}
													</div>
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
																	<div>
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
																		{#if subscriptionEventDetails(ev, (key) => $i18n.t(key)).length}
																			<div
																				class="mt-0.5 text-[11px] leading-4 text-gray-500 break-words"
																			>
																				{subscriptionEventDetails(ev, (key) => $i18n.t(key)).join(
																					' · '
																				)}
																			</div>
																		{/if}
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

<ConfirmDialog
	bind:show={showAdjustmentConfirm}
	title={$i18n.t('Confirm adjustment')}
	onConfirm={applyAdjustment}
>
	{#if adjustmentConfirmation}
		<div class="text-sm text-gray-500 space-y-2">
			<div>
				{adjustmentConfirmation.kind === 'credit'
					? $i18n.t('Credit')
					: adjustmentConfirmation.cardType === 'permanent'
						? $i18n.t('Subscription reset cards')
						: $i18n.t('Period reset cards')}
			</div>
			<div class="text-gray-800 dark:text-gray-200">
				{adjustmentConfirmation.kind === 'credit'
					? formatCredit(adjustmentConfirmation.before, 12)
					: adjustmentConfirmation.before}
				→ {adjustmentConfirmation.kind === 'credit'
					? formatCredit(adjustmentConfirmation.after, 12)
					: adjustmentConfirmation.after}
				<span class="ml-1"
					>({adjustmentConfirmation.delta > 0 ? '+' : ''}{adjustmentConfirmation.kind === 'credit'
						? formatCredit(adjustmentConfirmation.delta, 12)
						: adjustmentConfirmation.delta})</span
				>
			</div>
		</div>
	{/if}
</ConfirmDialog>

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
