<script>
	import { WEBUI_API_BASE_URL } from '$lib/constants';
	import { config, user } from '$lib/stores';
	import { getContext, onMount, tick, onDestroy } from 'svelte';
	import { page as pageStore } from '$app/stores';

	import dayjs from 'dayjs';
	import relativeTime from 'dayjs/plugin/relativeTime';
	import localizedFormat from 'dayjs/plugin/localizedFormat';
	dayjs.extend(relativeTime);
	dayjs.extend(localizedFormat);

	import Sortable from 'sortablejs';

	import { toast } from 'svelte-sonner';

	import { getUsers, deleteUserById } from '$lib/apis/users';
	import { getGroups } from '$lib/apis/groups';

	import Pagination from '$lib/components/common/Pagination.svelte';
	import ChatBubbles from '$lib/components/icons/ChatBubbles.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import Modal from '$lib/components/common/Modal.svelte';
	import Checkbox from '$lib/components/common/Checkbox.svelte';

	import EditUserModal from '$lib/components/admin/Users/UserList/EditUserModal.svelte';
	import UserChatsModal from '$lib/components/admin/Users/UserList/UserChatsModal.svelte';
	import AddUserModal from '$lib/components/admin/Users/UserList/AddUserModal.svelte';
	import UserTagResetCardsModal from '$lib/components/admin/Users/UserList/UserTagResetCardsModal.svelte';

	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';

	import Badge from '$lib/components/common/Badge.svelte';
	import Plus from '$lib/components/icons/Plus.svelte';
	import ArrowPath from '$lib/components/icons/ArrowPath.svelte';
	import ChevronUp from '$lib/components/icons/ChevronUp.svelte';
	import ChevronDown from '$lib/components/icons/ChevronDown.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import ProfilePreview from '$lib/components/common/ProfilePreview.svelte';

	import {
		formatSubscriptionDate,
		formatSubscriptionRemainingTime,
		formatSubscriptionUpdateInterval,
		formatCredit,
		getSubscriptionRemainingClass,
		getSubscriptionNextUpdateAt,
		subscriptionStatusLabel
	} from '$lib/utils/subscription';

	const i18n = getContext('i18n');

	let page = 1;

	let users = null;
	let total = null;

	let query = '';
	let queryDebounceTimeout = null;
	let orderBy = 'created_at'; // default sort key
	let direction = 'asc'; // default sort order

	let selectedUser = null;
	let groupMap = {};

	let showDeleteConfirmDialog = false;
	let showAddUserModal = false;
	let showUserTagResetCardsModal = false;

	let showUserChatsModal = false;
	let showEditUserModal = false;
	let showColumnsModal = false;
	let draftColumnSettings = [];

	const ALL_COLUMNS = [
		{ id: 'role', title: 'Role', sortable: 'role' },
		{ id: 'name', title: 'Name', sortable: 'name' },
		{ id: 'permission_group', title: 'Groups', sortable: null },
		{ id: 'user_tags', title: 'User Tags', sortable: null },
		{ id: 'aliases', title: 'Aliases', sortable: null },
		{ id: 'email', title: 'Email', sortable: 'email' },
		{ id: 'subscription_status', title: 'Subscription Status', sortable: 'subscription_status' },
		{ id: 'subscription_ends_at', title: 'Subscription Due', sortable: 'subscription_ends_at' },
		{ id: 'subscription_next_reset', title: 'Next Update', sortable: null },
		{ id: 'subscription_interval', title: 'Update Interval', sortable: null },
		{ id: 'subscription_summary', title: 'Subscription Remaining Time', sortable: null },
		{ id: 'credit', title: 'Credit', sortable: 'credit' },
		{ id: 'last_active_at', title: 'Last Active', sortable: 'last_active_at' },
		{ id: 'created_at', title: 'Created at', sortable: 'created_at' }
	];

	const DEFAULT_VISIBLE_COLUMNS = [
		'name',
		'subscription_status',
		'subscription_ends_at',
		'subscription_next_reset',
		'subscription_interval',
		'subscription_summary',
		'credit',
		'last_active_at',
		'created_at'
	];

	const COLUMN_STORAGE_KEY_V2 = 'wanglabai.admin.users.columns.v2';

	const makeDefaultColumnSettings = () =>
		ALL_COLUMNS.map((c) => ({
			id: c.id,
			visible: DEFAULT_VISIBLE_COLUMNS.includes(c.id)
		}));

	let columnSettings = makeDefaultColumnSettings();

	let columnsSortable = null;
	let columnsListElement = null;

	const cleanupColumnsDraggingState = () => {
		document.body.style.cursor = '';
		document.body.style.userSelect = '';
		document.documentElement.style.cursor = '';
	};

	let subscriptionStatusFilter = '';
	let subscriptionSoonDaysFilter = null;

	$: subscriptionStatusFilter = $pageStore.url.searchParams.get('subscription_status') ?? '';
	$: {
		const raw = $pageStore.url.searchParams.get('subscription_soon_days');
		const n = raw ? Number(raw) : NaN;
		subscriptionSoonDaysFilter = Number.isFinite(n) ? n : null;
	}

	const sanitizeColumnSettings = (raw) => {
		const allowed = new Set(ALL_COLUMNS.map((c) => c.id));

		if (Array.isArray(raw)) {
			if (raw.every((item) => item && typeof item === 'object' && typeof item.id === 'string')) {
				const out = [];
				const seen = new Set();
				const push = (id, visible) => {
					if (!allowed.has(id) || seen.has(id)) return;
					out.push({ id, visible });
					seen.add(id);
				};

				for (const item of raw) {
					const visible = item.visible !== false;

					if (item.id === 'subscription') {
						push('subscription_status', visible);
						push('subscription_ends_at', visible);
						push('subscription_summary', visible);
						continue;
					}

					if (item.id === 'subscription_validity') {
						push('subscription_ends_at', visible);
						push('subscription_summary', visible);
						continue;
					}

					if (item.id === 'subscription_remaining') {
						push('subscription_summary', visible);
						continue;
					}

					push(item.id, visible);
				}

				const existing = new Set(out.map((c) => c.id));
				for (const col of ALL_COLUMNS) {
					if (!existing.has(col.id)) {
						out.push({ id: col.id, visible: DEFAULT_VISIBLE_COLUMNS.includes(col.id) });
					}
				}
				return out;
			}

			if (raw.every((id) => typeof id === 'string')) {
				const expanded = raw.flatMap((id) => {
					if (id === 'subscription') return ['subscription_status', 'subscription_ends_at', 'subscription_summary'];
					if (id === 'subscription_validity') return ['subscription_ends_at', 'subscription_summary'];
					if (id === 'subscription_remaining') return ['subscription_summary'];
					return [id];
				});
				const visible = new Set(expanded.filter((id) => allowed.has(id)));
				return ALL_COLUMNS.map((c) => ({
					id: c.id,
					visible: visible.has(c.id)
				}));
			}
		}

		return makeDefaultColumnSettings();
	};

	const loadColumnSettings = () => {
		try {
			if (typeof localStorage === 'undefined') return;
			const rawV2 = localStorage.getItem(COLUMN_STORAGE_KEY_V2);
			if (rawV2) {
				columnSettings = sanitizeColumnSettings(JSON.parse(rawV2));
				return;
			}
		} catch {
			// ignore
		}
	};

	const saveColumnSettings = () => {
		try {
			if (typeof localStorage === 'undefined') return;
			localStorage.setItem(COLUMN_STORAGE_KEY_V2, JSON.stringify(columnSettings));
		} catch {
			// ignore
		}
	};

	const destroyColumnsSortable = () => {
		if (columnsSortable) {
			columnsSortable.destroy();
			columnsSortable = null;
		}
		cleanupColumnsDraggingState();
	};

	const initColumnsSortable = () => {
		destroyColumnsSortable();
		if (!columnsListElement) return;

		columnsSortable = new Sortable(columnsListElement, {
			animation: 150,
			handle: '.column-item-handle',
			sort: true,
			forceFallback: true,
			fallbackOnBody: true,
			fallbackTolerance: 4,
			ghostClass: 'column-item-ghost',
			chosenClass: 'column-item-chosen',
			dragClass: 'column-item-drag',
			onStart: () => {
				document.body.style.cursor = 'grabbing';
				document.body.style.userSelect = 'none';
				document.documentElement.style.cursor = 'grabbing';
			},
			onEnd: (evt) => {
				cleanupColumnsDraggingState();
				const { oldIndex, newIndex } = evt;
				if (oldIndex == null || newIndex == null || oldIndex === newIndex) return;

				// Reset DOM order to the pre-drag layout so Svelte can reconcile based on state.
				const item = evt.item;
				const parent = item.parentNode;
				if (parent) {
					parent.removeChild(item);
					const ref = parent.children[oldIndex];
					if (ref) {
						parent.insertBefore(item, ref);
					} else {
						parent.appendChild(item);
					}
				}

				const updated = [...draftColumnSettings];
				const [moved] = updated.splice(oldIndex, 1);
				updated.splice(newIndex, 0, moved);
				draftColumnSettings = updated;
			}
		});
	};

	const openColumnsModal = () => {
		draftColumnSettings = columnSettings.map((c) => ({ ...c }));
		showColumnsModal = true;
	};

	const toggleColumnVisible = (id) => {
		const next = draftColumnSettings.map((c) => (c.id === id ? { ...c, visible: !c.visible } : c));
		const visibleCount = next.reduce((acc, c) => acc + (c.visible ? 1 : 0), 0);
		if (visibleCount <= 0) return;
		draftColumnSettings = next;
	};

	const resetColumns = () => {
		draftColumnSettings = makeDefaultColumnSettings();
	};

	const setAllColumns = (checked) => {
		if (checked) {
			draftColumnSettings = ALL_COLUMNS.map((c) => ({ id: c.id, visible: true }));
			return;
		}

		draftColumnSettings = ALL_COLUMNS.map((c) => ({ id: c.id, visible: c.id === 'name' }));
	};

	const applyColumns = () => {
		const visibleCount = draftColumnSettings.reduce((acc, c) => acc + (c.visible ? 1 : 0), 0);
		if (visibleCount <= 0) return;
		columnSettings = draftColumnSettings.map((c) => ({ ...c }));
		saveColumnSettings();
		showColumnsModal = false;
	};

	const columnById = new Map(ALL_COLUMNS.map((c) => [c.id, c]));
	let visibleColumns = [];
	$: visibleColumns = columnSettings
		.filter((c) => c.visible)
		.map((c) => columnById.get(c.id))
		.filter(Boolean);


	$: allColumnsSelected = draftColumnSettings.every((col) => col.visible);
	$: someColumnsSelected = !allColumnsSelected && draftColumnSettings.some((col) => col.visible);

	const endsAtLabel = (sub) => {
		if (!sub?.ends_at) return '-';
		const tz = sub.balance_reset?.timezone || sub.timezone || 'Asia/Shanghai';
		return formatSubscriptionDate(sub.ends_at, $i18n.language, tz);
	};

	const nextResetLabel = (sub) => {
		if (!sub) return '-';
		const now = Number(sub?.now ?? Math.floor(Date.now() / 1000));
		if (sub.ends_at && sub.ends_at <= now) {
			return $i18n.t('Subscription Expired');
		}
		const nextReset = getSubscriptionNextUpdateAt(sub);
		if (!nextReset) return '-';
		const tz = sub.balance_reset?.timezone || sub.timezone || 'Asia/Shanghai';
		return formatSubscriptionDate(nextReset, $i18n.language, tz);
	};

	const intervalLabel = (sub) => {
		if (!sub) return '-';
		const now = Number(sub?.now ?? Math.floor(Date.now() / 1000));
		if (sub.ends_at && sub.ends_at <= now) {
			return '-';
		}
		const nextReset = getSubscriptionNextUpdateAt(sub);
		if (!nextReset) return '-';
		return formatSubscriptionUpdateInterval(nextReset, now, $i18n.language);
	};

	const summaryLabel = (sub) => {
		if (!sub?.ends_at) return '-';
		const now = Number(sub?.now ?? Math.floor(Date.now() / 1000));
		if (sub.status === 'expired' || sub.ends_at <= now) {
			const expiredSeconds = now - sub.ends_at;
			if (expiredSeconds < 86400) {
				return $i18n.t('Subscription Expired');
			}
			const days = Math.floor(expiredSeconds / 86400);
			return $i18n.t('Expired {{count}}d', { count: days });
		}
		return formatSubscriptionRemainingTime(sub.ends_at - now, $i18n.language);
	};

	const summaryClass = (sub) => {
		if (!sub?.ends_at) return 'text-gray-400 dark:text-gray-500';
		const now = Number(sub?.now ?? Math.floor(Date.now() / 1000));
		if (sub.status === 'expired' || sub.ends_at <= now) {
			return 'text-gray-700 dark:text-gray-300';
		}
		return getSubscriptionRemainingClass(sub.ends_at - now);
	};

	const statusLabel = (sub) => {
		if (!sub) return { label: $i18n.t('Subscription None'), className: '' };
		const plan = String(sub.plan || '').toLowerCase();
		if (sub.status === 'expired') {
			return { label: $i18n.t('Subscription Expired'), className: '' };
		}
		if (sub.status === 'active' && plan === 'trial') {
			return { label: $i18n.t('Trialing'), className: '' };
		}
		if (sub.status === 'active') {
			return { label: $i18n.t('Subscription Active'), className: '' };
		}
		return { label: subscriptionStatusLabel('none', $i18n.t), className: '' };
	};

	const deleteUserHandler = async (id) => {
		const res = await deleteUserById(localStorage.token, id).catch((error) => {
			toast.error(`${error}`);
			return null;
		});

		if (users.length === 1 && page > 1) {
			page -= 1;
		}

		if (res) {
			getUserList();
		}
	};

	const setSortKey = (key) => {
		if (orderBy === key) {
			direction = direction === 'asc' ? 'desc' : 'asc';
		} else {
			orderBy = key;
			direction = 'asc';
		}
		page = 1;
	};

	const getUserList = async () => {
		try {
			const res = await getUsers(localStorage.token, query, orderBy, direction, page, {
				subscription_status: subscriptionStatusFilter || undefined,
				subscription_soon_days:
					typeof subscriptionSoonDaysFilter === 'number' ? subscriptionSoonDaysFilter : undefined
			}).catch((error) => {
					toast.error(`${error}`);
					return null;
				}
			);

			if (res) {
				users = res.users;
				total = res.total;
			}
		} catch (err) {
			console.error(err);
		}
	};

	const queryInputHandler = () => {
		if (queryDebounceTimeout) clearTimeout(queryDebounceTimeout);
		queryDebounceTimeout = setTimeout(() => {
			if (page === 1) {
				getUserList();
				return;
			}
			page = 1;
		}, 250);
	};

	$: {
		subscriptionStatusFilter;
		subscriptionSoonDaysFilter;
		if (page !== null && orderBy !== null && direction !== null) {
			getUserList();
		}
	}

	onMount(async () => {
		loadColumnSettings();
		try {
			const groups = await getGroups(localStorage.token);
			if (groups) {
				groupMap = {};
				for (const g of groups) {
					groupMap[g.id] = g.name;
				}
			}
		} catch (e) {
			console.error('Failed to load groups', e);
		}
	});

	onDestroy(() => {
		if (queryDebounceTimeout) clearTimeout(queryDebounceTimeout);
		destroyColumnsSortable();
	});

	$: if (showColumnsModal) {
		(async () => {
			await tick();
			initColumnsSortable();
		})();
	} else {
		destroyColumnsSortable();
	}
</script>

<ConfirmDialog
	bind:show={showDeleteConfirmDialog}
	on:confirm={() => {
		deleteUserHandler(selectedUser.id);
	}}
/>

<AddUserModal
	bind:show={showAddUserModal}
	on:save={async () => {
		getUserList();
	}}
/>

<UserTagResetCardsModal bind:show={showUserTagResetCardsModal} onDone={() => getUserList()} />

<EditUserModal
	bind:show={showEditUserModal}
	{selectedUser}
	sessionUser={$user}
	on:save={async () => {
		getUserList();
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
				on:click={() => resetColumns()}
			>
				{$i18n.t('Reset')}
			</button>
		</div>

		<div class="mt-3 space-y-1" bind:this={columnsListElement}>
			{#each draftColumnSettings as col (col.id)}
				<div
					id="column-item-{col.id}"
					class="flex items-center justify-between gap-3 text-sm px-2.5 py-2 rounded-xl hover:bg-gray-50 dark:hover:bg-gray-850"
				>
					<div class="flex items-center gap-2 min-w-0">
						<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20" fill="currentColor" class="size-4 cursor-move column-item-handle shrink-0">
							<path fill-rule="evenodd" d="M2 4.75A.75.75 0 0 1 2.75 4h14.5a.75.75 0 0 1 0 1.5H2.75A.75.75 0 0 1 2 4.75ZM2 10a.75.75 0 0 1 .75-.75h14.5a.75.75 0 0 1 0 1.5H2.75A.75.75 0 0 1 2 10Zm0 5.25a.75.75 0 0 1 .75-.75h14.5a.75.75 0 0 1 0 1.5H2.75a.75.75 0 0 1-.75-.75Z" clip-rule="evenodd" />
						</svg>
						<div class="truncate">{$i18n.t(ALL_COLUMNS.find((c) => c.id === col.id)?.title ?? col.id)}</div>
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

{#if selectedUser}
	<UserChatsModal bind:show={showUserChatsModal} user={selectedUser} />
{/if}

{#if users === null || total === null}
	<div class="my-10">
		<Spinner className="size-5" />
	</div>
{:else}
	<div
		class="mt-0.5 mb-2 gap-1 flex flex-col md:flex-row md:min-h-11 md:items-center justify-between sticky top-0 z-10 bg-white dark:bg-gray-900"
	>
		<div class="flex items-center gap-2 px-0.5 shrink-0">
			<div class="text-xl leading-7 font-medium">{$i18n.t('Users')}</div>
			<div class="text-lg leading-6 font-semibold text-gray-500 dark:text-gray-500">{total}</div>
		</div>

			<div class="flex gap-1">
				<div class=" flex w-full space-x-2">
					<div class="flex flex-1">
					<div class=" self-center ml-1 mr-3">
						<svg
							xmlns="http://www.w3.org/2000/svg"
							viewBox="0 0 20 20"
							fill="currentColor"
							class="w-4 h-4"
						>
							<path
								fill-rule="evenodd"
								d="M9 3.5a5.5 5.5 0 100 11 5.5 5.5 0 000-11zM2 9a7 7 0 1112.452 4.391l3.328 3.329a.75.75 0 11-1.06 1.06l-3.329-3.328A7 7 0 012 9z"
								clip-rule="evenodd"
							/>
						</svg>
					</div>
					<input
						class=" w-full text-sm pr-4 py-1 rounded-r-xl outline-hidden bg-transparent"
						bind:value={query}
						on:input={queryInputHandler}
						placeholder={$i18n.t('Search')}
					/>
				</div>

						<div>
							<Tooltip content={$i18n.t('Column Settings')}>
								<button
									class=" p-2 rounded-xl hover:bg-gray-100 dark:bg-gray-900 dark:hover:bg-gray-850 transition font-medium text-sm flex items-center space-x-1"
									type="button"
									aria-label={$i18n.t('Column Settings')}
									title={$i18n.t('Column Settings')}
									on:click={() => {
										openColumnsModal();
									}}
								>
								<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20" fill="currentColor" class="size-3.5">
									<path d="M10 3.75a2 2 0 1 0-4 0 2 2 0 0 0 4 0ZM17.25 4.5a.75.75 0 0 0 0-1.5h-5.5a.75.75 0 0 0 0 1.5h5.5ZM5 3.75a.75.75 0 0 1-.75.75h-1.5a.75.75 0 0 1 0-1.5h1.5a.75.75 0 0 1 .75.75ZM4.25 17a.75.75 0 0 0 0-1.5H2.75a.75.75 0 0 0 0 1.5h1.5ZM17.25 17a.75.75 0 0 0 0-1.5h-5.5a.75.75 0 0 0 0 1.5h5.5ZM9 10a.75.75 0 0 1-.75.75h-5.5a.75.75 0 0 1 0-1.5h5.5A.75.75 0 0 1 9 10ZM17.25 10.75a.75.75 0 0 0 0-1.5h-1.5a.75.75 0 0 0 0 1.5h1.5ZM14 10a2 2 0 1 0-4 0 2 2 0 0 0 4 0ZM10 16.25a2 2 0 1 0-4 0 2 2 0 0 0 4 0Z" />
								</svg>
							</button>
						</Tooltip>
					</div>

				<div>
					<Tooltip content={$i18n.t('Reset cards by group')}>
						<button
							class=" p-2 rounded-xl hover:bg-gray-100 dark:bg-gray-900 dark:hover:bg-gray-850 transition font-medium text-sm flex items-center space-x-1"
							type="button"
							aria-label={$i18n.t('Reset cards by group')}
							on:click={() => (showUserTagResetCardsModal = true)}
						>
							<ArrowPath className="size-3.5" strokeWidth="2" />
						</button>
					</Tooltip>
				</div>

				<div>
					<Tooltip content={$i18n.t('Add User')}>
						<button
							class=" p-2 rounded-xl hover:bg-gray-100 dark:bg-gray-900 dark:hover:bg-gray-850 transition font-medium text-sm flex items-center space-x-1"
							on:click={() => {
								showAddUserModal = !showAddUserModal;
							}}
						>
							<Plus className="size-3.5" />
						</button>
					</Tooltip>
				</div>
			</div>
		</div>
	</div>

	<div class="scrollbar-hidden relative whitespace-nowrap overflow-x-auto max-w-full">
		<table class="w-full text-sm text-left text-gray-500 dark:text-gray-400 table-auto max-w-full">
				<thead class="text-xs text-gray-800 uppercase bg-transparent dark:text-gray-200">
					<tr class=" border-b-[1.5px] border-gray-50 dark:border-gray-850/30">
						{#each visibleColumns as col (col.id)}
							<th
								scope="col"
								class="px-2.5 py-2 select-none {col.sortable ? 'cursor-pointer' : 'cursor-default'}"
								on:click={() => {
									if (col.sortable) setSortKey(col.sortable);
								}}
							>
								<div class="flex gap-1.5 items-center">
									{$i18n.t(col.title)}

									{#if col.sortable}
										{#if orderBy === col.sortable}
											<span class="font-normal"
												>{#if direction === 'asc'}
													<ChevronUp className="size-2" />
												{:else}
													<ChevronDown className="size-2" />
												{/if}
											</span>
										{:else}
											<span class="invisible">
												<ChevronUp className="size-2" />
											</span>
										{/if}
									{/if}
								</div>
							</th>
						{/each}

						<th scope="col" class="px-2.5 py-2 text-right"></th>
					</tr>
				</thead>
				<tbody class="">
					{#each users as user, userIdx (user.id)}
						<tr class="bg-white dark:bg-gray-900 dark:border-gray-850 text-xs">
							{#each visibleColumns as col (col.id)}
								{#if col.id === 'role'}
									<td class="px-3 py-1 min-w-[7rem] w-28">
										<button
											class=" translate-y-0.5"
										on:click={() => {
											selectedUser = user;
											showEditUserModal = !showEditUserModal;
										}}
									>
										<Badge
											type={user.role === 'admin' ? 'info' : user.role === 'user' ? 'success' : 'muted'}
											content={$i18n.t(user.role)}
										/>
										</button>
									</td>
								{:else if col.id === 'name'}
									<td class="px-3 py-1 font-medium text-gray-900 dark:text-white max-w-48">
										<div class="flex items-center gap-2">
										<ProfilePreview {user} side="right" align="center" sideOffset={6}>
											<img
												class="rounded-full w-6 min-w-6 h-6 object-cover mr-0.5 flex-shrink-0"
												src={`${WEBUI_API_BASE_URL}/users/${user.id}/profile/image`}
												alt="user"
											/>
										</ProfilePreview>

										<div class="font-medium truncate">{user.name}</div>

										{#if user?.last_active_at && Date.now() / 1000 - user.last_active_at < 180}
											<div>
												<span class="relative flex size-1.5">
													<span
														class="absolute inline-flex h-full w-full animate-ping rounded-full bg-green-400 opacity-75"
													></span>
													<span class="relative inline-flex size-1.5 rounded-full bg-green-500"></span>
												</span>
											</div>
										{/if}
										</div>
									</td>
								{:else if col.id === 'email'}
									<td class=" px-3 py-1"> {user.email} </td>
								{:else if col.id === 'permission_group'}
								<td class="px-3 py-1 max-w-48">
									<span class="truncate text-gray-600 dark:text-gray-400">{(user.group_ids || []).map(id => groupMap[id] || id).join(', ') || '-'}</span>
								</td>
							{:else if col.id === 'user_tags'}
									<td class="px-3 py-1 max-w-48">
										<span class="truncate text-gray-600 dark:text-gray-400">{user.user_tags || '-'}</span>
									</td>
								{:else if col.id === 'aliases'}
									<td class="px-3 py-1 max-w-48">
										<span class="truncate text-gray-600 dark:text-gray-400">{user.aliases || '-'}</span>
									</td>
								{:else if col.id === 'subscription_status'}
									{@const s = statusLabel(user?.subscription)}
									<td class="px-3 py-1">
										<span class={s.className}>{s.label}</span>
									</td>
								{:else if col.id === 'subscription_ends_at'}
									<td class="px-3 py-1 whitespace-nowrap">
										{endsAtLabel(user?.subscription)}
									</td>
								{:else if col.id === 'subscription_next_reset'}
									<td class="px-3 py-1 whitespace-nowrap">
										{nextResetLabel(user?.subscription)}
									</td>
								{:else if col.id === 'subscription_interval'}
									<td class="px-3 py-1 whitespace-nowrap">
										{intervalLabel(user?.subscription)}
									</td>
								{:else if col.id === 'subscription_summary'}
									<td class="px-3 py-1 whitespace-nowrap">
										<span class={summaryClass(user?.subscription)}>{summaryLabel(user?.subscription)}</span>
									</td>
								{:else if col.id === 'credit'}
									<td class=" px-3 py-1"> {formatCredit(user.credit)} </td>
								{:else if col.id === 'last_active_at'}
									<td class=" px-3 py-1">
										{dayjs(user.last_active_at * 1000).fromNow()}
									</td>
								{:else if col.id === 'created_at'}
									<td class=" px-3 py-1">
										{dayjs(user.created_at * 1000).format('LL')}
									</td>
								{/if}
							{/each}

						<td class="px-3 py-1 text-right">
							<div class="flex justify-end w-full">
								{#if $config.features.enable_admin_chat_access && user.role !== 'admin'}
									<Tooltip content={$i18n.t('Chats')}>
										<button
											class="self-center w-fit text-sm px-2 py-2 hover:bg-black/5 dark:hover:bg-white/5 rounded-xl"
											aria-label={$i18n.t('Chats')}
											on:click={async () => {
												showUserChatsModal = !showUserChatsModal;
												selectedUser = user;
											}}
										>
											<ChatBubbles />
										</button>
									</Tooltip>
								{/if}

								<Tooltip content={$i18n.t('Edit User')}>
									<button
										class="self-center w-fit text-sm px-2 py-2 hover:bg-black/5 dark:hover:bg-white/5 rounded-xl"
										aria-label={$i18n.t('Edit User')}
										on:click={async () => {
											showEditUserModal = !showEditUserModal;
											selectedUser = user;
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
												d="m16.862 4.487 1.687-1.688a1.875 1.875 0 1 1 2.652 2.652L6.832 19.82a4.5 4.5 0 0 1-1.897 1.13l-2.685.8.8-2.685a4.5 4.5 0 0 1 1.13-1.897L16.863 4.487Zm0 0L19.5 7.125"
											/>
										</svg>
									</button>
								</Tooltip>

								{#if user.role !== 'admin'}
									<Tooltip content={$i18n.t('Delete User')}>
										<button
											class="self-center w-fit text-sm px-2 py-2 hover:bg-black/5 dark:hover:bg-white/5 rounded-xl"
											aria-label={$i18n.t('Delete User')}
											on:click={async () => {
												showDeleteConfirmDialog = true;
												selectedUser = user;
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
								{/if}
							</div>
						</td>
					</tr>
				{/each}
			</tbody>
		</table>
	</div>

	{#if total > 30}
		<Pagination bind:page count={total} perPage={30} />
	{/if}
{/if}
