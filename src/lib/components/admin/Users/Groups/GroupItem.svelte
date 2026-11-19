<script>
	import { toast } from 'svelte-sonner';
	import { onMount, getContext } from 'svelte';
	import { page } from '$app/stores';

	const i18n = getContext('i18n');

	import { deleteGroupById, updateGroupById } from '$lib/apis/groups';

	import Pencil from '$lib/components/icons/Pencil.svelte';
	import EditGroupModal from './EditGroupModal.svelte';

	export let group = {
		name: 'Admins',
		user_ids: [1, 2, 3]
	};
	export let defaultPermissions = {};
	// A research group's roster, managers and join requests are kept in the Research groups tab.
	$: research = Boolean(group?.data?.library?.enabled);

	export let setGroups = () => {};

	let showEdit = false;

	const updateHandler = async (_group) => {
		const res = await updateGroupById(localStorage.token, group.id, _group).catch((error) => {
			toast.error(`${error}`);
			return null;
		});

		if (res) {
			toast.success($i18n.t('Group updated successfully'));
			setGroups();
		}
	};

	const deleteHandler = async () => {
		const res = await deleteGroupById(localStorage.token, group.id).catch((error) => {
			toast.error(`${error}`);
			return null;
		});

		if (res) {
			toast.success($i18n.t('Group deleted successfully'));
			setGroups();
		}
	};

	onMount(() => {
		const groupId = $page.url.searchParams.get('id');
		if (groupId && groupId === group.id) {
			showEdit = true;
		}
	});
</script>

<EditGroupModal
	bind:show={showEdit}
	edit
	{group}
	{defaultPermissions}
	tabs={research ? ['general', 'permissions'] : ['general', 'permissions', 'users']}
	onSubmit={updateHandler}
	onDelete={deleteHandler}
/>

<div class="flex items-center rounded-2xl transition hover:bg-gray-50 dark:hover:bg-gray-850/50">
	<button
		class="flex-1 min-w-0 cursor-pointer text-left px-3.5 py-2.5"
		on:click={() => {
			showEdit = true;
		}}
	>
		<div class="text-sm font-medium line-clamp-1">{group.name}</div>

		<div class="flex items-center gap-2 mt-0.5 line-clamp-1">
			<div class="text-xs text-gray-500 shrink-0">
				{$i18n.t('{{COUNT}} members', { COUNT: group?.member_count ?? 0 })}
			</div>

			{#if group?.description}
				<div class="text-xs text-gray-500 line-clamp-1">
					{group.description}
				</div>
			{/if}
		</div>
	</button>
	{#if research}
		<a
			href={'/admin/users/research-groups?id=' + encodeURIComponent(group.id)}
			class="shrink-0 rounded-lg px-2 py-1 text-xs text-gray-500 hover:bg-gray-100 hover:text-gray-900 dark:hover:bg-gray-850 dark:hover:text-gray-100"
		>
			{$i18n.t('Research group')}
		</a>
	{/if}
	<button
		class="self-stretch shrink-0 pl-2 pr-3.5"
		aria-label={$i18n.t('Edit')}
		on:click={() => {
			showEdit = true;
		}}
	>
		<Pencil className="size-3.5" />
	</button>
</div>
