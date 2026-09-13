<script lang="ts">
	import { createEventDispatcher } from 'svelte';
	const dispatch = createEventDispatcher();

	import RecursiveFolder from './RecursiveFolder.svelte';
	import type { ChatLocation } from '$lib/apis/chats';

	export let folderRegistry = {};

	export let folders = {};
	export let shiftKey = false;
	export let locatedChat: ChatLocation | null = null;

	export let onDelete = (folderId) => {};

	let folderList = [];
	// Each project folder owns its conversations and workspace binding.
	$: folderList = Object.keys(folders).filter((id) => !folders[folders[id].parent_id]).sort((a, b) =>
		(folders[a].meta?.workspace_label ?? folders[a].name).localeCompare(
			folders[b].meta?.workspace_label ?? folders[b].name,
			undefined,
			{
				numeric: true,
				sensitivity: 'base'
			}
		)
	);

	const onItemMove = (e) => {
		if (e.originFolderId) {
			folderRegistry[e.originFolderId]?.setFolderItems();
		}
	};
</script>

{#each folderList as folderId (folderId)}
	<RecursiveFolder
		className=""
		bind:folderRegistry
		{folders}
		{folderId}
		{shiftKey}
		{locatedChat}
		{onDelete}
		{onItemMove}
		on:import={(e) => {
			dispatch('import', e.detail);
		}}
		on:update={(e) => {
			dispatch('update', e.detail);
		}}
		on:change={(e) => {
			dispatch('change', e.detail);
		}}
	/>
{/each}
