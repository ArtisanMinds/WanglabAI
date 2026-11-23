<script lang="ts">
	import Pagination from '$lib/components/common/Pagination.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import Modal from '$lib/components/common/Modal.svelte';
	import Checkbox from '$lib/components/common/Checkbox.svelte';
	import DeleteSubscriptionLogModal from '$lib/components/admin/Users/DeleteSubscriptionLogModal.svelte';
	import DeleteCreditLogModal from '$lib/components/admin/Users/DeleteCreditLogModal.svelte';
	import { page as routePage } from '$app/stores';
	import XMark from '$lib/components/icons/XMark.svelte';
	import { getContext, onMount } from 'svelte';
	import { toast } from 'svelte-sonner';
	import { listAllSubscriptionEvents } from '$lib/apis/subscriptions';
	import { listAllCreditLog } from '$lib/apis/credit';
	import { getAllUsers } from '$lib/apis/users';
	import Refresh from '$lib/components/icons/Refresh.svelte';
	import {
		formatCredit,
		formatSubscriptionDateTime,
		subscriptionEventLabelShort
	} from '$lib/utils/subscription';
	import 'flatpickr/dist/flatpickr.css';
	import { theme } from '$lib/stores';

	const i18n = getContext<any>('i18n');

	let flatpickr: typeof import('flatpickr').default | null = null;

	type BillingLogTab = 'subscription' | 'credit';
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

	let activeTab: BillingLogTab = 'credit';
	let page = 1;
	let limit = 30;
	let total: number | null = null;
	let query = '';
	let exactUserId = '';
	let exactUserName = '';
	let queryController: AbortController | null = null;
	let queryDebounceTimeout: ReturnType<typeof setTimeout> | null = null;
	let logs: any[] = [];
	let loading = false;
	let initialized = false;
	let requestSeq = 0;

	let showDeleteSubLogModal = false;
	let showDeleteCreditLogModal = false;
	let showColumnsModal = false;
	let allUsers: AdminLookupUser[] = [];
	let searchSuggestions: string[] = [];
	let usersLoaded = false;
	let usersLoadingPromise: Promise<void> | null = null;

	const ALL_COLUMNS: Record<BillingLogTab, Array<{ id: string; title: string }>> = {
		subscription: [
			{ id: 'date', title: 'Date' },
			{ id: 'user', title: 'User' },
			{ id: 'email', title: 'Email' },
			{ id: 'aliases', title: 'Aliases' },
			{ id: 'user_group', title: 'User Tags' },
			{ id: 'action', title: 'Action' },
			{ id: 'description', title: 'Description' },
			{ id: 'admin', title: 'Admin' }
		],
		credit: [
			{ id: 'date', title: 'Date' },
			{ id: 'user', title: 'User' },
			{ id: 'email', title: 'Email' },
			{ id: 'aliases', title: 'Aliases' },
			{ id: 'user_group', title: 'User Tags' },
			{ id: 'credit', title: 'Credit' },
			{ id: 'model', title: 'Model' },
			{ id: 'description', title: 'Description' }
		]
	};
	const COLUMN_STORAGE_KEY = 'wanglabai.admin.billinglog.columns.v1';
	const DEFAULT_VISIBLE_COLUMNS: Record<BillingLogTab, string[]> = {
		subscription: ['date', 'user', 'action', 'description', 'admin'],
		credit: ['date', 'user', 'credit', 'model', 'description']
	};

	const buildDefaultColumnSettings = () => ({
		subscription: ALL_COLUMNS.subscription.map((col) => ({
			id: col.id,
			visible: DEFAULT_VISIBLE_COLUMNS.subscription.includes(col.id)
		})),
		credit: ALL_COLUMNS.credit.map((col) => ({
			id: col.id,
			visible: DEFAULT_VISIBLE_COLUMNS.credit.includes(col.id)
		}))
	});

	let columnSettings = buildDefaultColumnSettings();
	let draftColumnSettings: Array<{ id: string; visible: boolean }> = [];

	let endTime = new Date();
	let liveRange = true;
	let startTime = new Date();
	startTime.setDate(endTime.getDate() - 30);
	startTime.setHours(0, 0, 0, 0);
	let dateRangeInput: HTMLInputElement;
	let fp: any;

	const echartsTheme = $theme.includes('dark') ? 'dark' : 'light';

	const formatDate = (t: number): string =>
		formatSubscriptionDateTime(t, $i18n.language, 'Asia/Shanghai');

	const isZhLang = (): boolean =>
		String($i18n.language || '')
			.toLowerCase()
			.startsWith('zh');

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

	let userInfoById: Record<
		string,
		{ name?: string; email?: string; aliases?: string; user_tags?: string }
	> = {};
	$: {
		userInfoById = Object.fromEntries(
			allUsers.map((item) => [
				item.id,
				{
					name: item.name,
					email: item.email,
					aliases: item.aliases,
					user_tags: item.user_tags
				}
			])
		);
	}

	const getUserInfo = (userId: string) => userInfoById[userId] ?? {};
	const getLogField = (log: any, field: 'email' | 'aliases' | 'user_tags'): string =>
		log?.[field] || getUserInfo(log?.user_id)?.[field] || '-';

	const getNewOrOld = (log: any) => log?.new ?? log?.old ?? {};

	const formatEndsAt = (log: any) => {
		const d = getNewOrOld(log);
		const endsAt = Number(d?.ends_at ?? 0);
		return endsAt > 0 ? formatSubscriptionDateTime(endsAt, $i18n.language, 'Asia/Shanghai') : '-';
	};

	const formatQuota = (log: any) => {
		const d = getNewOrOld(log);
		const credit = d?.balance_reset_credit;
		if (credit === null || credit === undefined) return '-';
		return formatCredit(credit);
	};

	const formatCreditDesc = (log: any): string => {
		const usage = log?.detail?.usage ?? {};
		if (usage && usage.total_price !== undefined && usage.total_price !== null) {
			return `${usage.total_price < 0 ? '+' : '-'}${formatCredit(Math.abs(usage.total_price))}`;
		}
		return localizeCreditDesc(log?.detail?.desc ?? '');
	};

	const normalizeColumnSettings = (raw: any) => {
		const next = buildDefaultColumnSettings();
		for (const tab of ['subscription', 'credit'] as BillingLogTab[]) {
			const saved = Array.isArray(raw?.[tab]) ? raw[tab] : [];
			const savedMap = new Map(saved.map((item: any) => [item.id, item.visible !== false]));
			next[tab] = ALL_COLUMNS[tab].map((col) => ({
				id: col.id,
				visible: savedMap.has(col.id)
					? Boolean(savedMap.get(col.id))
					: DEFAULT_VISIBLE_COLUMNS[tab].includes(col.id)
			}));
		}
		return next;
	};

	const loadColumnSettings = () => {
		try {
			if (typeof localStorage === 'undefined') return;
			const raw = localStorage.getItem(COLUMN_STORAGE_KEY);
			if (!raw) return;
			columnSettings = normalizeColumnSettings(JSON.parse(raw));
		} catch {
			columnSettings = buildDefaultColumnSettings();
		}
	};

	const saveColumnSettings = () => {
		try {
			if (typeof localStorage === 'undefined') return;
			localStorage.setItem(COLUMN_STORAGE_KEY, JSON.stringify(columnSettings));
		} catch {
			// ignore
		}
	};

	const openColumnsModal = () => {
		draftColumnSettings = (columnSettings[activeTab] || []).map((col) => ({ ...col }));
		showColumnsModal = true;
	};

	const toggleColumnVisible = (id: string) => {
		const next = draftColumnSettings.map((col) =>
			col.id === id ? { ...col, visible: !col.visible } : col
		);
		if (!next.some((col) => col.visible)) return;
		draftColumnSettings = next;
	};

	const setAllColumns = (checked: boolean) => {
		draftColumnSettings = ALL_COLUMNS[activeTab].map((col) => ({ id: col.id, visible: checked }));
		if (!checked && draftColumnSettings.length > 0) {
			draftColumnSettings[0].visible = true;
		}
	};

	const applyColumns = () => {
		if (!draftColumnSettings.some((col) => col.visible)) return;
		columnSettings = {
			...columnSettings,
			[activeTab]: draftColumnSettings.map((col) => ({ ...col }))
		};
		saveColumnSettings();
		showColumnsModal = false;
	};


	let visibleColumns: Array<{ id: string; title: string }> = [];
	$: visibleColumns = (columnSettings[activeTab] || [])
		.filter((col) => col.visible)
		.map((col) => ALL_COLUMNS[activeTab].find((item) => item.id === col.id))
		.filter(Boolean) as Array<{ id: string; title: string }>;

	$: allColumnsSelected = draftColumnSettings.every((col) => col.visible);
	$: someColumnsSelected = !allColumnsSelected && draftColumnSettings.some((col) => col.visible);

	const doQuery = async () => {
		queryController?.abort();
		const controller = new AbortController();
		queryController = controller;
		const currentSeq = ++requestSeq;
		loading = true;

		const start_time = Math.round(startTime.getTime() / 1000);
		const end_time = Math.round(endTime.getTime() / 1000);

		if (activeTab === 'subscription') {
			const data = await listAllSubscriptionEvents(
				localStorage.token,
				page,
				limit,
				query,
				undefined,
				start_time,
				end_time
			).catch((e) => {
				toast.error(`${e}`);
				return null;
			});
			if (currentSeq !== requestSeq) return;
			if (data) {
				total = data?.total ?? 0;
				logs = data?.results ?? [];
			}
		} else {
			const data = await listAllCreditLog(
				localStorage.token,
				page,
				limit,
				query,
				start_time,
				end_time,
				exactUserId || undefined,
				controller.signal
			).catch((e) => {
				if (controller.signal.aborted || currentSeq !== requestSeq) return null;
				toast.error(`${e}`);
				return null;
			});
			if (currentSeq !== requestSeq) return;
			if (data) {
				total = data?.total ?? 0;
				logs = data?.results ?? [];
			}
		}
		if (currentSeq !== requestSeq) return;
		loading = false;
		queryController = null;
	};

	const refreshLogs = async () => {
		if (liveRange) endTime = new Date();
		fp?.setDate([startTime, endTime], false);

		if (page !== 1) {
			page = 1;
			return;
		}

		await doQuery();
	};

	const queryInputHandler = () => {
		queryController?.abort();
		requestSeq += 1;
		if (queryDebounceTimeout) clearTimeout(queryDebounceTimeout);
		queryDebounceTimeout = setTimeout(() => {
			if (page === 1) {
				doQuery();
				return;
			}
			page = 1;
		}, 250);
	};

	const switchTab = (tab: 'subscription' | 'credit') => {
		if (activeTab !== tab) {
			if (tab === 'subscription') { exactUserId = ''; exactUserName = ''; }
			activeTab = tab;
			total = null;
			logs = [];
			if (page === 1) {
				doQuery();
				return;
			}
			page = 1;
		}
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
		const params = $routePage.url.searchParams;
		query = params.get('query') ?? '';
		exactUserId = params.get('user_id') ?? '';
		exactUserName = params.get('user_name') || exactUserId;
		const start = Number(params.get('start_time'));
		const end = Number(params.get('end_time'));
		if (Number.isFinite(start) && Number.isFinite(end) && start > 0 && end > start) {
			startTime = new Date(start * 1000);
			endTime = new Date(end * 1000);
			liveRange = false;
		}
		loadColumnSettings();
		initialized = true;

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
							if (page === 1) {
								await doQuery();
								return;
							}
							page = 1;
						}
					}
				});
			}
		})();

		return () => {
			destroyed = true;
			queryController?.abort();
			requestSeq += 1;
			if (queryDebounceTimeout) clearTimeout(queryDebounceTimeout);
			fp?.destroy();
		};
	});

	$: if (initialized && page) {
		doQuery();
	}
</script>

{#if exactUserId}
	<div class="mb-2 flex items-center gap-2 text-xs text-gray-500">
		<span>{$i18n.t('User')}: {exactUserName}</span>
		<button type="button" class="p-1 rounded-lg hover:bg-gray-100 dark:hover:bg-gray-800" aria-label={$i18n.t('Clear')} on:click={() => { exactUserId = ''; exactUserName = ''; if (page === 1) void doQuery(); else page = 1; }}><XMark className="size-3" /></button>
	</div>
{/if}

<DeleteSubscriptionLogModal
	bind:show={showDeleteSubLogModal}
	on:save={async () => {
		if (page === 1) {
			await doQuery();
			return;
		}
		page = 1;
	}}
/>
<DeleteCreditLogModal
	bind:show={showDeleteCreditLogModal}
	on:save={async () => {
		if (page === 1) {
			await doQuery();
			return;
		}
		page = 1;
	}}
/>

<Modal size="sm" bind:show={showColumnsModal}>
	<div class="px-5 pt-4 pb-4 dark:text-gray-200">
		<div class="flex items-center justify-between">
			<div class="text-lg font-medium">{$i18n.t('Column Settings')}</div>
			<button
				class="text-gray-500 hover:text-gray-800 dark:hover:text-gray-100"
				type="button"
				aria-label={$i18n.t('Close')}
				on:click={() => (showColumnsModal = false)}
			>
				X
			</button>
		</div>

		<div class="mt-4 flex items-center justify-between gap-2 text-sm">
			<label class="flex items-center gap-2 select-none">
				<Checkbox
					state={allColumnsSelected ? 'checked' : 'unchecked'}
					indeterminate={someColumnsSelected}
					on:change={(e) => setAllColumns(e.detail === 'checked')}
				/>
				<span>{$i18n.t('Select all')}</span>
			</label>

			<button
				class="px-3 py-1.5 text-sm rounded-full bg-gray-100 hover:bg-gray-200 dark:bg-gray-850 dark:hover:bg-gray-800 transition"
				type="button"
				on:click={() => setAllColumns(true)}
			>
				{$i18n.t('Reset')}
			</button>
		</div>

		<div class="mt-3 space-y-1">
			{#each draftColumnSettings as col (col.id)}
				<div
					class="flex items-center justify-between gap-3 text-sm px-2.5 py-2 rounded-xl hover:bg-gray-50 dark:hover:bg-gray-850"
				>
					<div class="truncate">
						{$i18n.t(ALL_COLUMNS[activeTab].find((item) => item.id === col.id)?.title ?? col.id)}
					</div>
					<Checkbox
						state={col.visible ? 'checked' : 'unchecked'}
						on:change={() => toggleColumnVisible(col.id)}
					/>
				</div>
			{/each}
		</div>

		<div class="mt-4 flex justify-end gap-2">
			<button
				class="px-3 py-1.5 text-sm rounded-full bg-gray-100 hover:bg-gray-200 dark:bg-gray-850 dark:hover:bg-gray-800 transition"
				type="button"
				on:click={() => (showColumnsModal = false)}
			>
				{$i18n.t('Cancel')}
			</button>
			<button
				class="px-3 py-1.5 text-sm rounded-full bg-black text-white hover:bg-black/90 dark:bg-white dark:text-black dark:hover:bg-white/90 transition"
				type="button"
				on:click={() => applyColumns()}
			>
				{$i18n.t('Apply')}
			</button>
		</div>
	</div>
</Modal>

<div
	class="mt-0.5 mb-2 gap-1 flex flex-col md:flex-row md:min-h-11 md:items-center justify-between"
>
	<div class="flex items-center px-0.5 shrink-0">
		<div class="text-xl leading-7 font-medium">{$i18n.t('Billing Log')}</div>
	</div>

	<div class="flex items-center justify-center md:flex-1">
		<div class="flex items-center gap-3 text-sm select-none">
			<button
				class="px-0.5 py-0.5 transition-colors {activeTab === 'credit'
					? 'text-gray-900 dark:text-gray-100 font-medium'
					: 'text-gray-400 hover:text-gray-800 dark:hover:text-gray-200'}"
				on:click={() => switchTab('credit')}
			>
				{$i18n.t('Credit')}
			</button>
			<span class="text-gray-300 dark:text-gray-700">·</span>
			<button
				class="px-0.5 py-0.5 transition-colors {activeTab === 'subscription'
					? 'text-gray-900 dark:text-gray-100 font-medium'
					: 'text-gray-400 hover:text-gray-800 dark:hover:text-gray-200'}"
				on:click={() => switchTab('subscription')}
			>
				{$i18n.t('Subscription')}
			</button>
		</div>
	</div>

	<div class="flex items-center gap-2 md:justify-end">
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
				class="text-sm py-1 outline-hidden bg-transparent w-36"
				bind:value={query}
				on:input={queryInputHandler}
				on:focus={() => void ensureAllUsersLoaded()}
				placeholder={$i18n.t('Search User')}
				list="billing-log-user-list"
			/>
			<datalist id="billing-log-user-list">
				{#each searchSuggestions as item (item)}
					<option value={item}></option>
				{/each}
			</datalist>
		</div>
		<Tooltip content={$i18n.t('Column Settings')}>
			<button
				class="p-2 rounded-xl hover:bg-gray-100 dark:hover:bg-gray-850"
				aria-label={$i18n.t('Column Settings')}
				title={$i18n.t('Column Settings')}
				on:click={() => openColumnsModal()}
			>
				<svg
					xmlns="http://www.w3.org/2000/svg"
					viewBox="0 0 20 20"
					fill="currentColor"
					class="w-4 h-4"
				>
					<path
						d="M10 3.75a2 2 0 1 0-4 0 2 2 0 0 0 4 0ZM17.25 4.5a.75.75 0 0 0 0-1.5h-5.5a.75.75 0 0 0 0 1.5h5.5ZM5 3.75a.75.75 0 0 1-.75.75h-1.5a.75.75 0 0 1 0-1.5h1.5A.75.75 0 0 1 5 3.75ZM4.25 17a.75.75 0 0 0 0-1.5H2.75a.75.75 0 0 0 0 1.5h1.5ZM17.25 17a.75.75 0 0 0 0-1.5h-5.5a.75.75 0 0 0 0 1.5h5.5ZM9 10a.75.75 0 0 1-.75.75h-5.5a.75.75 0 0 1 0-1.5h5.5A.75.75 0 0 1 9 10ZM17.25 10.75a.75.75 0 0 0 0-1.5h-1.5a.75.75 0 0 0 0 1.5h1.5ZM14 10a2 2 0 1 0-4 0 2 2 0 0 0 4 0ZM10 16.25a2 2 0 1 0-4 0 2 2 0 0 0 4 0Z"
					/>
				</svg>
			</button>
		</Tooltip>
		<Tooltip content={$i18n.t('Refresh')}>
			<button
				class="p-2 rounded-xl hover:bg-gray-100 dark:hover:bg-gray-850 disabled:opacity-50 disabled:cursor-not-allowed"
				type="button"
				aria-label={$i18n.t('Refresh')}
				title={$i18n.t('Refresh')}
				disabled={loading}
				on:click={() => void refreshLogs()}
			>
				<Refresh className={loading ? 'size-4 animate-spin' : 'size-4'} />
			</button>
		</Tooltip>
		<Tooltip content={$i18n.t('Delete Logs')}>
			<button
				class="p-2 rounded-xl hover:bg-gray-100 dark:hover:bg-gray-850"
				aria-label={$i18n.t('Delete Logs')}
				title={$i18n.t('Delete Logs')}
				on:click={() => {
					if (activeTab === 'subscription') {
						showDeleteSubLogModal = true;
					} else {
						showDeleteCreditLogModal = true;
					}
				}}
			>
				<svg
					xmlns="http://www.w3.org/2000/svg"
					fill="none"
					viewBox="0 0 24 24"
					stroke-width="1.5"
					stroke="currentColor"
					class="w-4 h-4"
				>
					<path
						stroke-linecap="round"
						stroke-linejoin="round"
						d="m14.74 9-.346 9m-4.788 0L9.26 9m9.968-3.21c.342.052.682.107 1.022.166m-1.022-.165L18.16 19.673a2.25 2.25 0 0 1-2.244 2.077H8.084a2.25 2.25 0 0 1-2.244-2.077L4.772 5.79m14.456 0a48.108 48.108 0 0 0-3.478-.397m-12 .562c.34-.059.68-.114 1.022-.165m0 0a48.11 48.11 0 0 1 3.478-.397m7.5 0v-.916c0-1.18-.91-2.164-2.09-2.201a51.964 51.964 0 0 0-3.32 0c-1.18.037-2.09 1.022-2.09 2.201v.916m7.5 0a48.667 48.667 0 0 0-7.5 0"
					/>
				</svg>
			</button>
		</Tooltip>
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

{#if loading}
	<div class="my-10 flex justify-center"><Spinner className="size-5" /></div>
{:else if total === null}
	<div class="my-10 flex justify-center"><Spinner className="size-5" /></div>
{:else}
	<div class="scrollbar-hidden relative whitespace-nowrap overflow-x-auto max-w-full rounded-lg">
		<table class="w-full text-sm text-left text-gray-500 dark:text-gray-400 table-auto">
			<thead class="text-xs text-gray-700 uppercase bg-gray-50 dark:bg-gray-850 dark:text-gray-400">
				<tr>
					{#each visibleColumns as col (col.id)}
						<th class="px-3 py-2 {col.id === 'date' ? 'text-center' : ''}">
							{$i18n.t(col.title)}
						</th>
					{/each}
				</tr>
			</thead>
			<tbody>
				{#if activeTab === 'subscription'}
					{#each logs as log (log.id)}
						<tr
							class="bg-white dark:bg-gray-900 border-b border-gray-100 dark:border-gray-850 text-xs"
						>
							{#each visibleColumns as col (col.id)}
								{#if col.id === 'date'}
									<td class="px-3 py-2 text-center text-gray-900 dark:text-white whitespace-nowrap"
										>{formatDate(log.created_at)}</td
									>
								{:else if col.id === 'user'}
									<td class="px-3 py-2 text-gray-900 dark:text-white"
										>{log.username || log.user_id}</td
									>
								{:else if col.id === 'email'}
									<td class="px-3 py-2 text-gray-900 dark:text-white"
										>{getLogField(log, 'email')}</td
									>
								{:else if col.id === 'aliases'}
									<td class="px-3 py-2 text-gray-900 dark:text-white"
										>{getLogField(log, 'aliases')}</td
									>
								{:else if col.id === 'user_group'}
									<td class="px-3 py-2 text-gray-900 dark:text-white"
										>{getLogField(log, 'user_tags')}</td
									>
								{:else if col.id === 'action'}
									<td class="px-3 py-2 text-gray-900 dark:text-white"
										>{subscriptionEventLabelShort(log.action, $i18n.language)}</td
									>
								{:else if col.id === 'description'}
									<td class="px-3 py-2 text-gray-900 dark:text-white">
										{[
											formatEndsAt(log) !== '-' ? `${$i18n.t('Subscription Due')}: ${formatEndsAt(log)}` : '',
											formatQuota(log) !== '-' ? `${$i18n.t('Credit')}: ${formatQuota(log)}` : ''
										]
											.filter(Boolean)
											.join(' · ') || '-'}
									</td>
								{:else if col.id === 'admin'}
									<td class="px-3 py-2 text-gray-900 dark:text-white"
										>{log.admin_username || log.admin_id || '-'}</td
									>
								{/if}
							{/each}
						</tr>
					{/each}
				{:else}
					{#each logs as log (log.id)}
						<tr
							class="bg-white dark:bg-gray-900 border-b border-gray-100 dark:border-gray-850 text-xs"
						>
							{#each visibleColumns as col (col.id)}
								{#if col.id === 'date'}
									<td class="px-3 py-2 text-center text-gray-900 dark:text-white whitespace-nowrap"
										>{formatDate(log.created_at)}</td
									>
								{:else if col.id === 'user'}
									<td class="px-3 py-2 text-gray-900 dark:text-white"
										>{log.username || log.user_id}</td
									>
								{:else if col.id === 'email'}
									<td class="px-3 py-2 text-gray-900 dark:text-white"
										>{getLogField(log, 'email')}</td
									>
								{:else if col.id === 'aliases'}
									<td class="px-3 py-2 text-gray-900 dark:text-white"
										>{getLogField(log, 'aliases')}</td
									>
								{:else if col.id === 'user_group'}
									<td class="px-3 py-2 text-gray-900 dark:text-white"
										>{getLogField(log, 'user_tags')}</td
									>
								{:else if col.id === 'credit'}
									<td class="px-3 py-2 text-gray-900 dark:text-white">{formatCredit(log.credit)}</td
									>
								{:else if col.id === 'model'}
									<td class="px-3 py-2 text-gray-900 dark:text-white"
										>{log.detail?.api_params?.model?.name ||
											log.detail?.api_params?.model?.id ||
											'-'}</td
									>
								{:else if col.id === 'description'}
									<td class="px-3 py-2 text-gray-900 dark:text-white">{formatCreditDesc(log)}</td>
								{/if}
							{/each}
						</tr>
					{/each}
				{/if}
				{#if logs.length === 0}
					<tr
						><td
							colspan={Math.max(visibleColumns.length, 1)}
							class="px-3 py-8 text-center text-gray-400">{$i18n.t('No data')}</td
						></tr
					>
				{/if}
			</tbody>
		</table>
	</div>
	<Pagination bind:page count={total} perPage={limit} />
{/if}
