<script lang="ts">
	import { getContext, onMount, onDestroy } from 'svelte';

	const i18n = getContext('i18n');

	import { user as _user } from '$lib/stores';
	import { getUserInfoById, searchUsers } from '$lib/apis/users';
	import { WEBUI_API_BASE_URL } from '$lib/constants';

	import XMark from '$lib/components/icons/XMark.svelte';
	import Pagination from '$lib/components/common/Pagination.svelte';
	import ProfilePreview from '$lib/components/common/ProfilePreview.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Checkbox from '$lib/components/common/Checkbox.svelte';
	import { getPermissionGroups } from '$lib/apis/groups';

	export let includeGroups = true;
	export let includeUsers = true;
	export let excludePending = false;

	type SelectableUser = {
		id: string;
		name: string;
		email: string;
		is_active?: boolean;
		detail?: string;
	};
	type UserPage = { users: SelectableUser[]; total: number };

	export let groupIds: string[] = [];
	export let userIds: string[] = [];
	export let initialUserPage: (UserPage & { selected: SelectableUser[] }) | undefined = undefined;
	export let loadUsers: ((query: string, page: number, perPage: number) => Promise<UserPage>) | undefined = undefined;

	let groups = null;

	$: filteredGroups = groups
		? groups.filter((group) => group.name.toLowerCase().includes(query.toLowerCase()))
		: [];

	let selectedGroup = {};
	export let selectedUsers: Record<string, SelectableUser> = Object.fromEntries(
		(initialUserPage?.selected ?? []).map((user) => [user.id, user])
	);

	const perPage = 30;
	let page = 1;
	let users = initialUserPage?.users ?? [];
	let total = initialUserPage?.total ?? 0;
	let pending = false;
	let error = '';

	let query = '';
	let search = '';
	let searchDebounceTimer: ReturnType<typeof setTimeout>;
	let mounted = false;
	let lastRequest = initialUserPage ? { query: '', page: 1 } : undefined;
	let requestNumber = 0;

	async function getUserList(query: string, page: number) {
		if (lastRequest?.query === query && lastRequest.page === page) return;
		lastRequest = { query, page };
		const number = ++requestNumber;
		pending = true;
		error = '';
		try {
			const result = loadUsers
				? await loadUsers(query, page, perPage)
				: await searchUsers(localStorage.token, query, 'name', 'asc', page, { exclude_pending: excludePending });
			if (number !== requestNumber) return;
			if (!result) throw new Error('Failed to load users');
			users = result.users;
			total = result.total;
		} catch (reason) {
			if (number === requestNumber) error = $i18n.t(reason instanceof Error ? reason.message : String(reason));
		} finally {
			if (number === requestNumber) pending = false;
		}
	}

	function scheduleSearch(value: string) {
		clearTimeout(searchDebounceTimer);
		searchDebounceTimer = setTimeout(() => {
			const next = value.trim();
			if (next === search) return;
			page = 1;
			search = next;
		}, 300);
	}

	$: if (mounted && includeUsers) void getUserList(search, page);

	onDestroy(() => {
		clearTimeout(searchDebounceTimer);
		requestNumber++;
	});

	onMount(async () => {
		mounted = true;
		if (includeGroups) groups = await getPermissionGroups(localStorage.token, true).catch((error) => {
			console.error(error);
			return [];
		});

		if (includeUsers && !initialUserPage) {
			userIds.forEach(async (id) => {
				const res = await getUserInfoById(localStorage.token, id).catch((error) => {
					console.error(error);
					return null;
				});
				if (res) {
					selectedUsers[id] = res;
				}
			});
		}
	});

	function toggleUser(user: SelectableUser) {
		if (userIds.includes(user.id)) {
			userIds = userIds.filter((id) => id !== user.id);
		} else {
			selectedUsers[user.id] ??= user;
			userIds = [...userIds, user.id];
		}
	}
</script>

<div class="">
		{#if groupIds.length > 0}
			<div class="mx-1 mb-1.5">
				<div class="text-xs text-gray-500 mx-0.5 mb-1">
					{groupIds.length}
					{$i18n.t('groups')}
				</div>
				<div class="flex gap-1 flex-wrap">
					{#each groupIds as id}
						{#if selectedGroup[id]}
							<button
								type="button"
								class="inline-flex items-center space-x-1 px-2 py-1 bg-gray-100/50 dark:bg-gray-850 rounded-lg text-xs"
								on:click={() => {
									groupIds = groupIds.filter((gid) => gid !== id);
									delete selectedGroup[id];
								}}
							>
								<div>
									{selectedGroup[id].name}
									<span class="text-xs text-gray-500">{selectedGroup[id].member_count}</span>
								</div>

								<div>
									<XMark className="size-3" />
								</div>
							</button>
						{/if}
					{/each}
				</div>
			</div>
		{/if}

		{#if userIds.length > 0}
			<div class="mx-1 mb-1.5">
				<div class="text-xs text-gray-500 mx-0.5 mb-1">
					{userIds.length}
					{$i18n.t('users')}
				</div>
				<div class={$$slots.selectedUserAction ? 'space-y-1.5' : 'flex gap-1 flex-wrap'}>
					{#each userIds as id (id)}
						{#if selectedUsers[id]}
							{#if $$slots.selectedUserAction}
								<div class="flex w-full items-center justify-between gap-2 border-b border-gray-100 pb-1.5 text-sm last:border-0 dark:border-gray-850">
									<div class="min-w-0 flex-1">
										<div class="truncate" title={selectedUsers[id].name}>{selectedUsers[id].name}</div>
										{#if selectedUsers[id].detail}
											<div class="text-xs text-gray-500">{selectedUsers[id].detail}</div>
										{/if}
									</div>
									<div class="flex shrink-0 items-center justify-end gap-1.5">
										<slot name="selectedUserAction" user={selectedUsers[id]} />
										<button type="button" aria-label={$i18n.t('Remove {{name}}', { name: selectedUsers[id].name })}
											class="rounded-full py-1 text-gray-500 transition hover:text-gray-900 dark:text-gray-400 dark:hover:text-gray-100"
											on:click={() => userIds = userIds.filter((uid) => uid !== id)}>
											<XMark className="size-4" />
										</button>
									</div>
								</div>
							{:else}
								<button
									type="button"
									class="inline-flex items-center space-x-1 px-2 py-1 bg-gray-100/50 dark:bg-gray-850 rounded-lg text-xs"
									on:click={() => {
										userIds = userIds.filter((uid) => uid !== id);
									}}
								>
									<div>
										{selectedUsers[id].name}
										{#if selectedUsers[id].detail}
											<span class="ml-1 text-gray-500">{selectedUsers[id].detail}</span>
										{/if}
									</div>

									<div>
										<XMark className="size-3" />
									</div>
								</button>
							{/if}
						{/if}
					{/each}
				</div>
			</div>
		{/if}

		<div class="flex gap-1 mb-1">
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
						placeholder={$i18n.t('Search')}
						aria-label={$i18n.t('Search')}
						on:input={(event) => scheduleSearch(event.currentTarget.value)}
						on:keydown={(event) => { if (event.key === 'Enter') event.preventDefault(); }}
					/>
				</div>
			</div>
		</div>

		{#if pending}
			<div class="my-6" role="status" aria-label={$i18n.t('Loading')}><Spinner className="size-5" /></div>
		{:else if error}
			<p role="alert" class="px-2 py-4 text-xs text-red-600">{error}</p>
		{:else if (includeUsers && users.length > 0) || (includeGroups && filteredGroups.length > 0)}
			<div class="scrollbar-hidden relative whitespace-nowrap w-full max-w-full">
				<div class=" text-sm text-left text-gray-500 dark:text-gray-400 w-full max-w-full">
					<div class="w-full max-h-96 overflow-y-auto rounded-lg">
						{#if includeGroups && filteredGroups.length > 0}
							<div class="text-xs text-gray-500 mb-1 mx-1">
								{$i18n.t('Groups')}
							</div>

							<div class="mb-3">
								{#each filteredGroups as group, groupIdx (group.id)}
									<button
										class=" dark:border-gray-850 text-xs flex items-center justify-between w-full"
										type="button"
										on:click={() => {
											if ((groupIds ?? []).includes(group.id)) {
												groupIds = groupIds.filter((id) => id !== group.id);
												delete selectedGroup[group.id];
											} else {
												groupIds = [...groupIds, group.id];
												selectedGroup[group.id] = group;
											}
										}}
									>
										<div class="px-3 py-1.5 font-medium text-gray-900 dark:text-white flex-1">
											<div class="flex items-center gap-2">
												<Tooltip content={group.name} placement="top-start">
													<div class="font-medium truncate flex items-center gap-1">
														{group.name} <span class="text-gray-500">{group.member_count}</span>
													</div>
												</Tooltip>
											</div>
										</div>

										<div class="px-3 py-1">
											<div class=" translate-y-0.5">
												<Checkbox
													state={(groupIds ?? []).includes(group.id) ? 'checked' : 'unchecked'}
												/>
											</div>
										</div>
									</button>
								{/each}
							</div>
						{/if}

						{#if includeUsers}
							<div class="text-xs text-gray-500 mb-1 mx-1">
								{$i18n.t('Users')}
							</div>

							<div>
									{#each users as user (user.id)}
									{#if user?.id !== $_user?.id}
											<div class="flex w-full items-center justify-between rounded-md text-xs hover:bg-gray-100 dark:hover:bg-gray-850">
												<div class="min-w-0 flex-1 px-3 py-1.5 font-medium text-gray-900 dark:text-white">
												<div class="flex items-center gap-2">
													<ProfilePreview {user} side="right" align="center" sideOffset={6}>
														<img
															class="rounded-2xl w-6 h-6 object-cover flex-shrink-0"
															src={`${WEBUI_API_BASE_URL}/users/${user.id}/profile/image`}
															alt="user"
														/>
													</ProfilePreview>
														<Tooltip content={user.email} placement="top-start" className="flex min-w-0 flex-1">
															<button type="button" class="w-full truncate text-left font-medium" on:click={() => toggleUser(user)}>{user.name}</button>
													</Tooltip>

													{#if user?.is_active}
														<div>
															<span class="relative flex size-1.5">
																<span
																	class="absolute inline-flex h-full w-full animate-ping rounded-full bg-green-400 opacity-75"
																></span>
																<span
																	class="relative inline-flex size-1.5 rounded-full bg-green-500"
																></span>
															</span>
														</div>
													{/if}
												</div>
											</div>

											<div class="px-3 py-1">
												<div class=" translate-y-0.5">
													<Checkbox
															ariaLabel={user.name}
															state={userIds.includes(user.id) ? 'checked' : 'unchecked'}
															on:change={() => toggleUser(user)}
													/>
												</div>
											</div>
											</div>
									{/if}
								{/each}
							</div>
						{/if}
					</div>
				</div>
			</div>
		{:else}
			<div class="text-gray-500 text-xs text-center py-5 px-10">
				{$i18n.t('No users were found.')}
			</div>
		{/if}
		{#if includeUsers && total > perPage}
			<Pagination bind:page count={total} {perPage} compact />
		{/if}
</div>
