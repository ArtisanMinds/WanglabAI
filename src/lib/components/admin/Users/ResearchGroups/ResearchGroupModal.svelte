<script lang="ts">
	import { getContext } from 'svelte';
	import { toast } from 'svelte-sonner';
	import dayjs from 'dayjs';
	import {
		addResearchGroupMembers, decideResearchGroupJoin, getResearchGroupDetail, memberIdentities, removeResearchGroupMember,
		requestResearchGroupJoins, setGroupMainManager, setGroupMemberIdentity, setResearchGroupRole, updateResearchGroup,
		type LibraryJoinRequest, type ResearchGroupDetail, type ResearchGroupRosterMember
	} from '$lib/apis/library';
	import Modal from '$lib/components/common/Modal.svelte';
	import Selector from '$lib/components/common/Selector.svelte';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';
	import Switch from '$lib/components/common/Switch.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import ProfileImage from '$lib/components/chat/Messages/ProfileImage.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';
	import Plus from '$lib/components/icons/Plus.svelte';
	import Search from '$lib/components/icons/Search.svelte';
	import ChevronLeft from '$lib/components/icons/ChevronLeft.svelte';
	import GarbageBin from '$lib/components/icons/GarbageBin.svelte';
	import UserPicker from './UserPicker.svelte';

	const i18n = getContext<any>('i18n');

	export let show = false;
	export let groupId = '';
	export let onChanged: () => void = () => {};

	let detail: ResearchGroupDetail | null = null;
	let tab: 'members' | 'joins' | 'settings' = 'members';
	let adding = false;
	let filter = '';
	let picked: { id: string; name: string; email: string }[] = [];
	let busy = '';
	let form = { name: '', section: '', description: '' };

	let newPi: ResearchGroupRosterMember | null = null;
	let showPiConfirm = false;
	let removing: ResearchGroupRosterMember | null = null;
	let showRemoveConfirm = false;
	let showDisableConfirm = false;

	$: if (show && groupId) void open(groupId);
	async function open(id: string) {
		detail = null; tab = 'members'; adding = false; filter = ''; picked = []; busy = '';
		try {
			const result = await getResearchGroupDetail(localStorage.token, id);
			if (id === groupId) setDetail(result);
		} catch (error) {
			fail(error);
			show = false;
		}
	}
	function setDetail(result: ResearchGroupDetail) {
		if (detail?.id !== result.id || detail.name !== result.name || detail.section !== result.section || detail.description !== result.description)
			form = { name: result.name, section: result.section, description: result.description };
		detail = result;
	}
	function fail(error: unknown) {
		toast.error($i18n.t(String((error as Error)?.message ?? error)));
	}
	/** Every change returns the whole group; a refused one puts the selectors back. */
	async function apply(key: string, change: () => Promise<ResearchGroupDetail>, changed = true) {
		if (busy) return false;
		busy = key;
		try {
			setDetail(await change());
			if (changed) onChanged();
			return true;
		} catch (error) {
			fail(error);
			detail = detail && { ...detail };
			return false;
		} finally {
			busy = '';
		}
	}

	$: members = detail?.members ?? [];
	$: enabled = Boolean(detail?.enabled);
	$: pi = members.find((member) => member.role === 'main') ?? null;
	$: pending = (detail?.join_requests ?? []).filter((item) => item.status === 'pending');
	$: shown = filter.trim()
		? members.filter((member) => `${member.name} ${member.email}`.toLowerCase().includes(filter.trim().toLowerCase()))
		: members;
	$: formChanged = Boolean(detail) && (form.name.trim() !== detail?.name || form.section.trim() !== detail?.section
		|| form.description.trim() !== detail?.description);

	$: roleItems = [{ value: 'main', label: 'PI' }, { value: 'manager', label: $i18n.t('Manager') }, { value: 'member', label: $i18n.t('Member') }];
	$: identityItems = [{ value: '', label: '–' }, ...memberIdentities.map((value) => ({ value, label: value }))];
	const roleLabel = (role: string) => role === 'main' ? 'PI' : $i18n.t(role === 'manager' ? 'Manager' : 'Member');
	const decidedBy: Record<string, string> = { approved: '{{name}} approved', rejected: '{{name}} rejected', joined: 'Added directly' };

	async function setIdentity(member: ResearchGroupRosterMember, identity: string) {
		if (!detail || identity === member.identity) return;
		const id = detail.id;
		try {
			const saved = await setGroupMemberIdentity(localStorage.token, id, member.user_id, identity);
			if (detail?.id === id) detail = { ...detail, members: detail.members.map((item) => item.user_id === member.user_id ? { ...item, identity: saved.identity } : item) };
		} catch (error) {
			fail(error);
			detail = detail && { ...detail };
		}
	}
	function setRole(member: ResearchGroupRosterMember, role: string) {
		if (!detail || role === member.role) return;
		if (role === 'main') {
			detail = { ...detail };
			newPi = member;
			showPiConfirm = true;
			return;
		}
		const id = detail.id;
		void apply(member.user_id, () => setResearchGroupRole(localStorage.token, id, member.user_id, role as 'manager' | 'member'));
	}
	function confirmPi() {
		if (!detail || !newPi) return;
		const id = detail.id, userId = newPi.user_id;
		void apply(userId, async () => {
			await setGroupMainManager(localStorage.token, id, userId);
			return getResearchGroupDetail(localStorage.token, id);
		});
	}
	function confirmRemove() {
		if (!detail || !removing) return;
		const id = detail.id, userId = removing.user_id;
		void apply(userId, () => removeResearchGroupMember(localStorage.token, id, userId));
	}
	async function addPicked(request: boolean) {
		if (!detail || !picked.length) return;
		const id = detail.id, ids = picked.map((person) => person.id);
		const done = await apply(request ? 'request' : 'add', () => request
			? requestResearchGroupJoins(localStorage.token, id, ids)
			: addResearchGroupMembers(localStorage.token, id, ids));
		if (!done) return;
		picked = []; adding = false;
		if (request) { tab = 'joins'; toast.success($i18n.t('Sent to the group managers for review')); }
	}
	function decide(item: LibraryJoinRequest, approve: boolean) {
		if (!detail) return;
		const id = detail.id;
		void apply(item.id, () => decideResearchGroupJoin(localStorage.token, id, item.id, approve));
	}
	function saveDetails() {
		if (!detail || !formChanged || !form.name.trim()) return;
		const id = detail.id;
		void apply('details', () => updateResearchGroup(localStorage.token, id, {
			name: form.name, section: form.section, description: form.description }));
	}
	function setEnabled(value: boolean) {
		if (!detail || value === detail.enabled) return;
		if (!value) { detail = { ...detail }; showDisableConfirm = true; return; }
		const id = detail.id;
		void apply('enabled', () => updateResearchGroup(localStorage.token, id, { enabled: true }));
	}
	function disable() {
		if (!detail) return;
		const id = detail.id;
		void apply('enabled', () => updateResearchGroup(localStorage.token, id, { enabled: false }));
	}

	const compactSelector = '!h-7 !rounded-lg !px-2 !py-0 !bg-transparent hover:!bg-gray-100 dark:hover:!bg-gray-850 [&>*]:!text-xs';
	const compactMenu = 'min-w-36 [&_[role=option]]:py-1.5 [&_[role=option]]:text-xs';
	const field = 'mt-1 w-full rounded-lg bg-gray-50 px-2.5 py-1.5 text-sm text-gray-900 outline-none dark:bg-gray-850 dark:text-white';
	const rowGrid = 'grid grid-cols-[minmax(0,1fr)_7.5rem_6.5rem_1.75rem] items-center gap-2';
</script>

<ConfirmDialog bind:show={showPiConfirm} title={$i18n.t('Change PI')}
	message={pi ? $i18n.t('Make {{name}} the PI? {{previous}} stays a manager.', { name: newPi?.name, previous: pi.name })
		: $i18n.t('Make {{name}} the PI?', { name: newPi?.name })}
	cancelLabel={$i18n.t('Cancel')} confirmLabel={$i18n.t('Confirm')} on:confirm={confirmPi} />
<ConfirmDialog bind:show={showRemoveConfirm} title={$i18n.t('Remove member')} message={removing?.name ?? ''}
	cancelLabel={$i18n.t('Cancel')} confirmLabel={$i18n.t('Confirm')} on:confirm={confirmRemove} />
<ConfirmDialog bind:show={showDisableConfirm} title={$i18n.t('Disable research group')}
	message={$i18n.t('Members no longer see this research group. Its papers and roster are kept.')}
	cancelLabel={$i18n.t('Cancel')} confirmLabel={$i18n.t('Confirm')} on:confirm={disable} />

<Modal size="lg" bind:show>
	<div class="flex h-[min(36rem,85vh)] flex-col px-5 pb-4 pt-4 dark:text-gray-200">
		<div class="flex items-start justify-between gap-3">
			<div class="min-w-0">
				<h2 class="h-7 truncate text-lg font-medium">{detail?.name ?? ''}</h2>
				<p class="flex h-4 items-center gap-1.5 truncate text-xs text-gray-500">
					{#if detail}
						{#if detail.section}<span>{detail.section}</span><span>·</span>{/if}
						{#if pi}<span>PI · {pi.name}</span>{:else}<span class="text-amber-600 dark:text-amber-400">{$i18n.t('No PI')}</span>{/if}
						{#if !enabled}<span>·</span><span>{$i18n.t('Disabled')}</span>{/if}
					{/if}
				</p>
			</div>
			<button type="button" class="rounded-lg p-1 hover:bg-gray-100 dark:hover:bg-gray-850" aria-label={$i18n.t('Close')} on:click={() => (show = false)}>
				<XMark className="size-5" />
			</button>
		</div>

		<div class="mt-3 flex h-8 items-center gap-2">
			{#if adding}
				<button type="button" class="flex items-center gap-1 rounded-lg px-1.5 py-1 text-xs text-gray-600 hover:bg-gray-100 dark:text-gray-300 dark:hover:bg-gray-850"
					on:click={() => { adding = false; picked = []; }}>
					<ChevronLeft className="size-3.5" strokeWidth="2.5" />{$i18n.t('Members')}
				</button>
				<span class="text-sm font-medium">{$i18n.t('Add members')}</span>
			{:else}
				<SegmentedControl>
					<button type="button" aria-pressed={tab === 'members'} on:click={() => (tab = 'members')}>{$i18n.t('Members')}<span class="ml-1 tabular-nums">{members.length}</span></button>
					<button type="button" aria-pressed={tab === 'joins'} on:click={() => (tab = 'joins')}>
						{$i18n.t('Join requests')}{#if pending.length}<span class="ml-1 tabular-nums font-medium text-amber-600 dark:text-amber-400">{pending.length}</span>{/if}
					</button>
					<button type="button" aria-pressed={tab === 'settings'} on:click={() => (tab = 'settings')}>{$i18n.t('Settings')}</button>
				</SegmentedControl>
				<div class="ml-auto flex items-center gap-1.5">
					{#if tab === 'members'}
						<div class="flex w-40 items-center gap-1.5 rounded-lg bg-gray-50 px-2 dark:bg-gray-850">
							<Search className="size-3 shrink-0 text-gray-400" />
							<input class="min-w-0 flex-1 bg-transparent py-1 text-xs outline-none" bind:value={filter}
								placeholder={$i18n.t('Search')} aria-label={$i18n.t('Search')} />
						</div>
					{/if}
					{#if enabled && tab !== 'settings'}
						<button type="button" class="flex items-center gap-1 rounded-lg bg-gray-100 px-2 py-1.5 text-xs font-medium dark:bg-gray-850"
							on:click={() => { adding = true; picked = []; }}>
							<Plus className="size-3" strokeWidth="2.5" />{$i18n.t('Add members')}
						</button>
					{/if}
				</div>
			{/if}
		</div>

		<div class="mt-2 flex min-h-0 flex-1 flex-col">
			{#if !detail}
				<div class="flex h-full items-center justify-center"><Spinner className="size-5" /></div>
			{:else if adding}
				<div class="min-h-0 flex-1"><UserPicker bind:selected={picked} members={members.map((member) => member.user_id)}
					pending={pending.map((item) => item.user_id)} /></div>
				<div class="flex shrink-0 items-center justify-end gap-2 pt-3">
					<span class="mr-auto text-xs tabular-nums text-gray-500">{$i18n.t('{{count}} selected', { count: picked.length })}</span>
					<Tooltip content={$i18n.t('The group managers approve or decline')}>
						<button type="button" class="flex items-center gap-1.5 rounded-full bg-gray-100 px-3.5 py-1.5 text-sm font-medium disabled:opacity-40 dark:bg-gray-850"
							disabled={!picked.length || Boolean(busy)} on:click={() => addPicked(true)}>
							{#if busy === 'request'}<Spinner className="size-3.5" />{/if}{$i18n.t('Request to join')}
						</button>
					</Tooltip>
					<Tooltip content={$i18n.t('Joins at once')}>
						<button type="button" class="flex items-center gap-1.5 rounded-full bg-black px-3.5 py-1.5 text-sm font-medium text-white disabled:opacity-40 dark:bg-white dark:text-black"
							disabled={!picked.length || Boolean(busy)} on:click={() => addPicked(false)}>
							{#if busy === 'add'}<Spinner className="size-3.5" />{/if}{$i18n.t('Add directly')}
						</button>
					</Tooltip>
				</div>
			{:else if tab === 'members'}
				<div class="{rowGrid} h-7 shrink-0 px-2 text-xs text-gray-500">
					<span>{$i18n.t('Name')}</span><span class="px-2">{$i18n.t('Identity')}</span><span class="px-2">{$i18n.t('Role')}</span><span></span>
				</div>
				<div class="min-h-0 flex-1 overflow-y-auto">
				{#each shown as member (member.user_id)}
					<div class="{rowGrid} h-10 rounded-lg px-2 hover:bg-gray-50 dark:hover:bg-gray-850/50">
						<div class="flex min-w-0 items-center gap-2.5 text-sm">
							<ProfileImage userId={member.user_id} className="size-6 shrink-0" />
							<span class="truncate font-medium">{member.name}</span>
							<span class="truncate text-xs text-gray-500">{member.email}</span>
						</div>
						{#if enabled}
							<Selector value={member.identity} items={identityItems} searchEnabled={false} placeholder="–"
								triggerClassName={compactSelector} contentClassName={compactMenu} ariaLabel={`${member.name} · ${$i18n.t('Identity')}`}
								onSelect={(value) => setIdentity(member, value)} />
							{#if member.role === 'main'}
								<Tooltip content={$i18n.t('Make another member PI to change this')} placement="top-start">
									<span class="flex h-7 items-center px-2 text-xs font-medium">PI</span>
								</Tooltip>
							{:else}
								<Selector value={member.role} items={roleItems} searchEnabled={false}
									triggerClassName={compactSelector} contentClassName={compactMenu} ariaLabel={`${member.name} · ${$i18n.t('Role')}`}
									onSelect={(value) => setRole(member, value)} />
							{/if}
							{#if busy === member.user_id}
								<Spinner className="size-3.5" />
							{:else if member.role !== 'main'}
								<Tooltip content={$i18n.t('Remove member')}>
									<button type="button" class="rounded-lg p-1.5 text-gray-400 hover:bg-gray-100 hover:text-gray-700 dark:hover:bg-gray-850 dark:hover:text-gray-200"
										aria-label={`${$i18n.t('Remove member')} · ${member.name}`}
										on:click={() => { removing = member; showRemoveConfirm = true; }}>
										<GarbageBin className="size-3.5" />
									</button>
								</Tooltip>
							{:else}<span></span>{/if}
						{:else}
							<span class="px-2 text-xs">{member.identity || '–'}</span>
							<span class="px-2 text-xs">{roleLabel(member.role)}</span>
							<span></span>
						{/if}
					</div>
				{:else}
					<p class="py-10 text-center text-xs text-gray-500">{$i18n.t('No users were found.')}</p>
				{/each}
				</div>
			{:else if tab === 'joins'}
				<div class="min-h-0 flex-1 overflow-y-auto">
				{#each detail.join_requests as item (item.id)}
					<div class="flex h-10 items-center gap-2.5 rounded-lg px-2 text-sm hover:bg-gray-50 dark:hover:bg-gray-850/50">
						<ProfileImage userId={item.user_id} className="size-6 shrink-0" />
						<span class="truncate font-medium">{item.name}</span>
						<span class="truncate text-xs text-gray-500">{item.email}</span>
						{#if item.status === 'pending'}
							<span class="ml-auto shrink-0 text-xs tabular-nums text-gray-400">{dayjs(item.created_at * 1000).format('YYYY-MM-DD HH:mm')}</span>
							{#if enabled}
								<span class="flex shrink-0 gap-1">
									<button type="button" class="rounded-lg px-2.5 py-1 text-xs hover:bg-gray-100 disabled:opacity-40 dark:hover:bg-gray-850"
										disabled={Boolean(busy)} on:click={() => decide(item, false)}>{$i18n.t('Reject')}</button>
									<button type="button" class="flex items-center gap-1 rounded-lg bg-gray-900 px-2.5 py-1 text-xs text-white disabled:opacity-50 dark:bg-white dark:text-gray-900"
										disabled={Boolean(busy)} on:click={() => decide(item, true)}>{#if busy === item.id}<Spinner className="size-3" />{/if}{$i18n.t('Approve')}</button>
								</span>
							{/if}
						{:else}
							<span class="ml-auto flex shrink-0 gap-1.5 text-xs text-gray-500">
								<span>{$i18n.t(decidedBy[item.status] ?? item.status, { name: item.decided_by_name })}</span>
								{#if item.decided_at}<span>·</span><span class="tabular-nums">{dayjs(item.decided_at * 1000).format('YYYY-MM-DD HH:mm')}</span>{/if}
							</span>
						{/if}
					</div>
				{:else}
					<p class="py-10 text-center text-xs text-gray-500">{$i18n.t('No join requests')}</p>
				{/each}
				</div>
			{:else}
				<form class="flex max-w-xl flex-col gap-3 overflow-y-auto" on:submit|preventDefault={saveDetails}>
					<div class="flex h-9 items-center justify-between gap-3 text-sm">
						<span id="research-group-enabled">{$i18n.t('Research group enabled')}</span>
						{#key detail}
							<Switch state={enabled} ariaLabelledbyId="research-group-enabled" disabled={busy === 'enabled'}
								on:change={(event) => setEnabled(event.detail)} />
						{/key}
					</div>
					<label class="text-xs text-gray-500">{$i18n.t('Research group name')}
						<input class={field} bind:value={form.name} maxlength="200" required />
					</label>
					<label class="text-xs text-gray-500">{$i18n.t('Research group section')}
						<input class={field} bind:value={form.section} maxlength="80" placeholder={$i18n.t('Optional')} />
					</label>
					<label class="text-xs text-gray-500">{$i18n.t('Research group description')}
						<textarea class="{field} resize-none" rows="4" bind:value={form.description} maxlength="4000" placeholder={$i18n.t('Optional')}></textarea>
					</label>
					<div class="flex justify-end">
						<button type="submit" disabled={!formChanged || !form.name.trim() || Boolean(busy)}
							class="flex items-center gap-2 rounded-full bg-black px-3.5 py-1.5 text-sm font-medium text-white transition hover:bg-gray-900 disabled:opacity-40 dark:bg-white dark:text-black dark:hover:bg-gray-100">
							{$i18n.t('Save')}{#if busy === 'details'}<Spinner className="size-3.5" />{/if}
						</button>
					</div>
				</form>
			{/if}
		</div>
	</div>
</Modal>
