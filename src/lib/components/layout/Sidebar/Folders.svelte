<script lang="ts">
	import { createEventDispatcher } from 'svelte';
	const dispatch = createEventDispatcher();

	import { getContext } from 'svelte';
	import RecursiveFolder from './RecursiveFolder.svelte';
	import type { ChatLocation } from '$lib/apis/chats';
	import { sidebarFolderRows, type FolderNode } from '$lib/utils/folderTree';
	import { selectedFolder } from '$lib/stores';

	const i18n = getContext('i18n');

	export let folderRegistry = {};

	export let folders: Record<string, FolderNode & { chat_count?: number; new?: boolean }> = {};
	export let shiftKey = false;
	export let locatedChat: ChatLocation | null = null;

	export let onDelete = (folderId) => {};

	$: folderList = sidebarFolderRows(Object.values(folders), new Set([
		...Object.values(folders).filter((folder) => folder.new).map((folder) => folder.id),
		locatedChat?.folder_id, $selectedFolder?.id
	].filter(Boolean)), $i18n.language);
</script>

{#each folderList as { id: folderId, label } (folderId)}
	<RecursiveFolder
		className=""
		bind:folderRegistry
		{folders}
		{folderId}
		{label}
		{shiftKey}
		{locatedChat}
		{onDelete}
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
