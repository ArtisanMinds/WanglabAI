<script lang="ts">
	import { getContext, onMount } from 'svelte';
	import { v4 as uuidv4 } from 'uuid';
	import { toast } from 'svelte-sonner';
	import Selector from '$lib/components/common/Selector.svelte';
	import {
		listUserResearchGroups,
		memberIdentities,
		removeUserResearchGroup,
		requestResearchGroupJoin,
		saveUserResearchGroup,
		userTagGroups,
		type ResearchGroupDetails,
		type ResearchGroupMembership,
		type ResearchGroupOption
	} from '$lib/apis/library';

	const i18n = getContext<any>('i18n');
	export let userId: string;
	export let onChanged: () => void = () => {};
	// The user overview's 分组: a research group named there can be joined directly or by request.
	export let userTags = '';

	const emptyDetails = { name: '', description: '', section: '' };
	let groups: ResearchGroupOption[] = [];
	let memberships: ResearchGroupMembership[] = [];
	let joins: Record<string, 'pending' | 'rejected'> = {};
	let details: ResearchGroupDetails = { ...emptyDetails };
	let selection = '';
	let createId = '';
	let role: ResearchGroupMembership['role'] = 'member';
	let identity = '';
	let editDetails = false;
	let confirming = false;
	let busy = false;
	let loaded = false;

	$: current = memberships.find((membership) => membership.group_id === selection);
	$: tagged = userTagGroups(userTags, groups).filter((group) => !memberships.some((item) => item.group_id === group.id));
	$: groupOptions = groups.map((group) => ({
		value: group.id,
		label: group.name
	}));

	function choose(groupId: string) {
		if (busy) return;
		setSelection(groupId);
	}

	function setSelection(groupId: string) {
		const group = groups.find((item) => item.id === groupId);
		const member = memberships.find((item) => item.group_id === groupId);
		selection = groupId;
		createId = '';
		details = group
			? { name: group.name, description: group.description, section: group.section }
			: { ...emptyDetails };
		role = member?.role ?? 'member';
		identity = member?.identity ?? '';
		editDetails = false;
		confirming = false;
	}

	function startCreate() {
		choose('');
		createId = uuidv4();
		role = 'main';
		editDetails = true;
	}

	async function load() {
		busy = true;
		try {
			const result = await listUserResearchGroups(localStorage.token, userId);
			groups = result.groups;
			memberships = result.memberships;
			joins = result.joins ?? {};
			loaded = true;
		} catch (error) {
			toast.error($i18n.t(String((error as Error)?.message ?? error)));
		} finally {
			busy = false;
		}
	}

	async function save(direct: string | null = null) {
		if (busy || !(direct || selection || createId) || (!direct && editDetails && !details.name.trim())) return;
		busy = true;
		try {
			const result = await saveUserResearchGroup(localStorage.token, userId, direct ? { role: 'member', identity: '', group_id: direct } : {
				role,
				identity,
				...(createId
					? { create_id: createId, details }
					: { group_id: selection, ...(editDetails ? { details } : {}) })
			});
			groups = [...groups.filter((group) => group.id !== result.group.id), result.group].sort(
				(a, b) => a.name.localeCompare(b.name)
			);
			memberships = [
				...memberships.filter((item) => item.group_id !== result.group.id),
				result.membership
			];
			setSelection(result.group.id);
			onChanged();
			toast.success($i18n.t('Research group membership saved'));
		} catch (error) {
			toast.error($i18n.t(String((error as Error)?.message ?? error)));
		} finally {
			busy = false;
		}
	}

	async function requestJoin(groupId: string) {
		if (busy) return;
		busy = true;
		try {
			await requestResearchGroupJoin(localStorage.token, userId, groupId);
			joins = { ...joins, [groupId]: 'pending' };
			toast.success($i18n.t('Sent to the group managers for review'));
		} catch (error) {
			toast.error($i18n.t(String((error as Error)?.message ?? error)));
		} finally {
			busy = false;
		}
	}

	async function remove() {
		if (busy || !current || !confirming) return;
		const groupId = current.group_id;
		busy = true;
		try {
			await removeUserResearchGroup(localStorage.token, userId, groupId);
			memberships = memberships.filter((item) => item.group_id !== groupId);
			setSelection('');
			onChanged();
		} catch (error) {
			toast.error($i18n.t(String((error as Error)?.message ?? error)));
		} finally {
			busy = false;
		}
	}

	onMount(() => void load());
</script>

<fieldset class="space-y-2 border-y border-gray-100 py-2 dark:border-gray-850" disabled={busy} aria-busy={busy}>
	<legend class="text-xs text-gray-500">{$i18n.t('Research group membership')}</legend>
	{#if loaded}
		{#if memberships.length || Object.keys(joins).length}
			<div class="flex flex-wrap gap-1">
				{#each memberships as member (member.group_id)}
					<button type="button" aria-pressed={selection === member.group_id}
						class="rounded-lg bg-gray-100 px-2 py-1 text-xs aria-pressed:bg-gray-200 dark:bg-gray-850 dark:aria-pressed:bg-gray-800"
						on:click={() => choose(member.group_id)}>
						{groups.find((group) => group.id === member.group_id)?.name}{#if member.role === 'main'}<span class="ml-1 text-gray-500">· PI</span>{/if}
					</button>
				{/each}
				{#each Object.entries(joins).filter(([id]) => !tagged.some((group) => group.id === id)) as [groupId, status] (groupId)}
					<button type="button" aria-pressed={selection === groupId}
						class="rounded-lg px-2 py-1 text-xs aria-pressed:bg-gray-200 dark:aria-pressed:bg-gray-800 {status === 'pending' ? 'bg-amber-50 text-amber-700 dark:bg-amber-500/10 dark:text-amber-300' : 'bg-gray-50 text-gray-500 dark:bg-gray-850'}"
						on:click={() => choose(groupId)}>
						{groups.find((group) => group.id === groupId)?.name} · {$i18n.t(status === 'pending' ? 'Awaiting review' : 'Not accepted')}
					</button>
				{/each}
			</div>
		{/if}
		{#each tagged as group (group.id)}
			<div class="flex flex-wrap items-center gap-2 text-xs">
				<span class="min-w-0 flex-1 truncate">{group.name}{#if joins[group.id] === 'rejected'}<span class="ml-1.5 text-gray-400">{$i18n.t('Not accepted')}</span>{/if}</span>
				{#if joins[group.id] === 'pending'}
					<span class="text-gray-500">{$i18n.t('Awaiting review')}</span>
				{:else}
					<button type="button" class="rounded-lg px-2 py-1 hover:bg-gray-100 dark:hover:bg-gray-850" on:click={() => save(group.id)}>{$i18n.t('Add directly')}</button>
					<button type="button" class="rounded-lg bg-gray-100 px-2 py-1 dark:bg-gray-850" on:click={() => requestJoin(group.id)}>{$i18n.t('Request to join {{group}}', { group: group.name })}</button>
				{/if}
			</div>
		{/each}
		<div class="flex flex-wrap items-center gap-2">
			<div class="min-w-40 flex-1">
				<Selector value={selection} items={groupOptions}
					placeholder={$i18n.t('Choose a research group')} ariaLabel={$i18n.t('Choose a research group')}
					searchPlaceholder={$i18n.t('Choose a research group')}
					onSelect={choose} />
			</div>
			<button type="button" class="shrink-0 rounded-lg bg-gray-100 px-2 py-1.5 text-xs dark:bg-gray-850"
				on:click={startCreate}>{$i18n.t('Create research group')}</button>
		</div>
		{#if selection || createId}
			{#if selection && !editDetails}
				<div class="flex gap-3 text-xs text-gray-600 dark:text-gray-300">
					<button type="button" class="underline" on:click={() => editDetails = true}>{$i18n.t('Edit group details')}</button>
					<a class="underline" href={'/admin/users/research-groups?id=' + encodeURIComponent(selection)}>{$i18n.t('Manage research group')}</a>
				</div>
			{/if}
			{#if editDetails}
				<label class="block text-xs text-gray-500">
					{$i18n.t('Research group name')}
					<input class="mt-1 w-full rounded-lg bg-gray-50 px-2 py-1.5 text-sm text-gray-900 dark:bg-gray-850 dark:text-white"
						bind:value={details.name} maxlength="200" />
				</label>
				<label class="block text-xs text-gray-500">
					{$i18n.t('Research group description')}
					<textarea class="mt-1 w-full rounded-lg bg-gray-50 px-2 py-1.5 text-sm text-gray-900 dark:bg-gray-850 dark:text-white"
						bind:value={details.description} maxlength="4000" rows="2"></textarea>
				</label>
				<label class="block text-xs text-gray-500">
					{$i18n.t('Research group section')}
					<input class="mt-1 w-full rounded-lg bg-gray-50 px-2 py-1.5 text-sm text-gray-900 dark:bg-gray-850 dark:text-white"
						bind:value={details.section} maxlength="80" />
				</label>
			{/if}
			<div class="grid grid-cols-2 gap-3">
				<label class="min-w-0 text-xs text-gray-500">
					{$i18n.t('Identity')}
					<select class="mt-1 w-full rounded-lg bg-gray-50 px-2 py-1.5 text-sm text-gray-900 dark:bg-gray-850 dark:text-white" bind:value={identity}>
						<option value="">–</option>
						{#each memberIdentities as item}<option value={item}>{item}</option>{/each}
					</select>
				</label>
				<label class="min-w-0 text-xs text-gray-500">
					{$i18n.t('Research group role')}
					<select class="mt-1 w-full rounded-lg bg-gray-50 px-2 py-1.5 text-sm text-gray-900 dark:bg-gray-850 dark:text-white" bind:value={role} disabled={Boolean(createId)}>
						<option value="member">{$i18n.t('Member')}</option>
						{#if current?.role === 'manager'}<option value="manager">{$i18n.t('Manager')}</option>{/if}
						<option value="main">PI</option>
					</select>
				</label>
			</div>
			<div class="flex flex-wrap items-center justify-end gap-2">
				{#if confirming}
					<button type="button" class="rounded-lg px-2 py-1.5 text-xs" on:click={() => confirming = false}>{$i18n.t('Cancel')}</button>
					<button type="button" class="rounded-lg px-2 py-1.5 text-xs text-red-600" on:click={remove}>{$i18n.t('Confirm removal')}</button>
				{:else}
					{#if current}
						<button type="button" class="rounded-lg px-2 py-1.5 text-xs text-red-600" on:click={() => confirming = true}>{$i18n.t('Remove from research group')}</button>
					{/if}
					{#if selection && !current && joins[selection] !== 'pending'}
						<button type="button" class="rounded-lg bg-gray-100 px-2 py-1.5 text-xs dark:bg-gray-850" on:click={() => requestJoin(selection)}>{$i18n.t('Request to join')}</button>
					{/if}
					<button type="button" class="rounded-lg bg-gray-900 px-2 py-1.5 text-xs text-white disabled:opacity-50 dark:bg-white dark:text-gray-900"
						disabled={busy || (editDetails && !details.name.trim())} on:click={() => save()}>{$i18n.t('Save research group membership')}</button>
				{/if}
			</div>
		{/if}
	{:else if busy}
		<span class="text-xs text-gray-500" role="status">{$i18n.t('Loading...')}</span>
	{:else}
		<button type="button" class="rounded-lg bg-gray-100 px-2 py-1.5 text-xs dark:bg-gray-850" on:click={load}>{$i18n.t('Retry')}</button>
	{/if}
</fieldset>
