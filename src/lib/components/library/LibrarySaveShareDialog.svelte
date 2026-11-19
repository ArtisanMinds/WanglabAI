<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext, onMount } from 'svelte';
	import { toast } from 'svelte-sonner';
	import X from '$lib/components/icons/XMark.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Selector from '$lib/components/common/Selector.svelte';
	import { folderTree } from '$lib/utils/folderTree';
	import { listLibraryFolders, saveShareToLibrary, type LibraryPaper } from '$lib/apis/library';
	const i18n = getContext<Writable<I18n>>('i18n');

	export let shareId: string;
	export let title = '';
	export let onClose: () => void;
	export let onSaved: (paper: LibraryPaper & { already: boolean }) => void = () => {};

	let shelves: { value: string; label: string }[] = [];
	let folderId = '';
	let saving = false;
	let error = '';
	const message = (reason: unknown) => $i18n.t(reason instanceof Error ? reason.message : String(reason));

	onMount(async () => {
		try {
			const result = await listLibraryFolders(localStorage.token);
			shelves = folderTree(result.items.map((folder) => folder.is_default ? { ...folder, name: $i18n.t('Default bookshelf') } : folder), $i18n.language)
				.map((row) => ({ value: row.folder.id, label: row.path.join(' / ') }));
			folderId = result.root_id;
		} catch (reason) { error = message(reason); }
	});

	async function save() {
		if (saving || !folderId) return;
		saving = true; error = '';
		try {
			const paper = await saveShareToLibrary(localStorage.token, shareId, folderId);
			toast.success($i18n.t(paper.already ? 'Already in your library' : 'Added to my bookshelf'));
			onSaved(paper);
			onClose();
		} catch (reason) { error = message(reason); }
		finally { saving = false; }
	}
</script>

<form class="space-y-4 p-5 text-sm" on:submit|preventDefault={save}>
	<div class="flex items-center justify-between gap-3"><h2 class="text-base font-medium">{$i18n.t('Add to my bookshelf')}</h2><button type="button" class="rounded-lg p-1 hover:bg-gray-100 dark:hover:bg-gray-850" disabled={saving} aria-label={$i18n.t('Close')} on:click={onClose}><X className="size-4" /></button></div>
	{#if title}<p class="truncate text-gray-500" {title}>{title}</p>{/if}
	<Selector bind:value={folderId} items={shelves} ariaLabel={$i18n.t('Destination bookshelf')} placeholder={$i18n.t('Choose folder')} searchPlaceholder={$i18n.t('Search bookshelves')} />
	<p class="text-xs text-gray-400">{$i18n.t('Your notes and reading progress come along. The group copy stays as it is.')}</p>
	{#if error}<p class="text-xs text-red-500" role="alert">{error}</p>{/if}
	<div class="flex justify-end gap-2"><button type="button" class="rounded-lg px-3 py-2 hover:bg-gray-100 dark:hover:bg-gray-850" disabled={saving} on:click={onClose}>{$i18n.t('Cancel')}</button><button type="submit" class="flex items-center gap-2 rounded-lg bg-gray-900 px-3 py-2 text-white disabled:opacity-50 dark:bg-white dark:text-gray-900" disabled={saving || !folderId}>{#if saving}<Spinner className="size-3.5" />{/if}{$i18n.t('Add')}</button></div>
</form>
