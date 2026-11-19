<script lang="ts">
	import { getContext, tick } from 'svelte';
	import { folders } from '$lib/stores';
	import { folderTree, type FolderNode } from '$lib/utils/folderTree';
	import { getFolderById } from '$lib/apis/folders';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Modal from '$lib/components/common/Modal.svelte';
	import IconButton from '$lib/components/common/IconButton.svelte';
	import Folder from '$lib/components/icons/Folder.svelte';
	import ChevronRight from '$lib/components/icons/ChevronRight.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';

	const i18n = getContext('i18n');
	export let show = false;
	export let onSubmit: Function = () => {};
	export let folderId: string | null = null;
	export let parentId: string | null = null;
	export let edit = false;
	export let availableFolders: FolderNode[] | null = null;
	export let rootId: string | null = null;
	export let createLabel = 'Create Folder';
	export let editLabel = 'Edit Folder';
	let name = '';
	let meta: Record<string, unknown> = {};
	let data: Record<string, unknown> = {};
	let targetParent: string | null = null;
	let loading = false;
	let initializing = false;
	let initialized = false;
	let composing = false;
	let error = '';
	let opened = false;
	let generation = 0;
	let input: HTMLInputElement;
	$: rows = folderTree(availableFolders ?? $folders, $i18n.language);
	$: rootLabel = rows.find((row) => row.folder.id === rootId)?.folder.name ?? $i18n.t('Main directory');
	$: parent = rows.find((row) => row.folder.id === targetParent);
	$: children = rows.filter((row) => (row.folder.parent_id ?? null) === targetParent);
	$: breadcrumbs = parent ? [...parent.ancestors, parent.folder.id].filter((id) => id !== rootId).map((id) => rows.find((row) => row.folder.id === id)!.folder) : [];
	$: validName = Boolean(name.trim()) && !/[/\\\x00]/.test(name) && !['.', '..'].includes(name.trim());
	$: if (show && !opened) {
		opened = true;
		void init();
	} else if (!show && opened) {
		opened = false;
		generation++;
	}

	async function init() {
		const current = ++generation;
		initialized = false;
		loading = false;
		composing = false;
		error = '';
		name = '';
		meta = {};
		data = {};
		targetParent = parentId ?? rootId;
		initializing = edit;
		try {
			if (edit) {
				if (!folderId) throw new Error($i18n.t('Folder not found'));
				const folder = await getFolderById(localStorage.token, folderId);
				if (current !== generation) return;
				if (!folder) throw new Error($i18n.t('Folder not found'));
				name = folder.name;
				meta = { ...folder.meta };
				delete meta.background_image_url;
				data = folder.data ?? {};
			}
			if (current === generation) initialized = true;
		} catch (reason) {
			if (current === generation) error = String(reason);
		} finally {
			if (current === generation) {
				initializing = false;
				await tick();
				input?.focus();
				input?.select();
			}
		}
	}

	async function submitHandler() {
		if (loading || !initialized || composing || !validName) return;
		const current = generation;
		loading = true;
		error = '';
		try {
			const saved = await onSubmit({ name: name.trim(), meta, data, parent_id: edit ? undefined : targetParent });
			if (current === generation && saved !== false) show = false;
		} catch (reason) {
			if (current === generation) error = reason instanceof Error ? reason.message : String(reason);
		} finally {
			if (current === generation) loading = false;
		}
	}
</script>

<Modal size="sm" bind:show>
	<form class="p-5 text-sm text-gray-700 dark:text-gray-200" on:submit|preventDefault={submitHandler}>
		<div class="mb-4 flex items-center justify-between gap-3">
			<h2 class="text-base font-medium">{$i18n.t(edit ? editLabel : createLabel)}</h2>
			<IconButton label={$i18n.t('Close')} disabled={loading} on:click={() => (show = false)}><XMark className="size-4" /></IconButton>
		</div>
		{#if !edit}
			<div class="mb-2 text-xs text-gray-500">{$i18n.t('Create in')}</div>
			<nav class="mb-2 flex min-h-9 flex-wrap items-center gap-1 text-xs" aria-label={$i18n.t('Folder location')}>
				<button type="button" class="rounded-md px-2 py-1.5 hover:bg-gray-100 dark:hover:bg-gray-800" disabled={loading} on:click={() => (targetParent = rootId)}>{rootLabel}</button>
				{#each breadcrumbs as crumb (crumb.id)}
					<ChevronRight className="size-3 shrink-0 text-gray-400" />
					<button type="button" class="max-w-full truncate rounded-md px-2 py-1.5 hover:bg-gray-100 dark:hover:bg-gray-800" disabled={loading} title={crumb.name} on:click={() => (targetParent = crumb.id)}>{crumb.name}</button>
				{/each}
			</nav>
			<div class="mb-4 h-40 overflow-y-auto border-y border-gray-100 py-1 dark:border-gray-800" aria-label={$i18n.t('Subfolders')}>
				{#each children as row (row.folder.id)}
					<button type="button" class="flex w-full items-center gap-2 rounded-md p-2 text-left hover:bg-gray-100 dark:hover:bg-gray-800" disabled={loading} on:click={() => (targetParent = row.folder.id)}>
						<Folder className="size-4 shrink-0 text-gray-500" /><span class="min-w-0 flex-1 truncate">{row.folder.name}</span><ChevronRight className="size-3.5 shrink-0 text-gray-400" />
					</button>
				{:else}
					<div class="flex h-full items-center justify-center text-xs text-gray-500">{$i18n.t(targetParent ? 'This folder is empty' : 'Main directory is empty')}</div>
				{/each}
			</div>
		{/if}
		<label class="block">
			<span class="mb-2 block text-xs text-gray-500">{$i18n.t('Folder Name')}</span>
			<input bind:this={input} bind:value={name} class="w-full rounded-lg bg-gray-100 px-3 py-2.5 outline-none focus:ring-1 focus:ring-gray-300 dark:bg-gray-900 dark:focus:ring-gray-600" type="text" required maxlength="255" placeholder={$i18n.t('Enter folder name')} autocomplete="off" disabled={loading || !initialized} on:compositionstart={() => (composing = true)} on:compositionend={() => (composing = false)} on:keydown={(event) => { if (event.key === 'Enter' && (composing || event.isComposing)) event.preventDefault(); }} />
		</label>
		{#if error}<p class="mt-3 break-words text-xs text-red-600 dark:text-red-400" role="alert">{error}</p>{/if}
		<div class="mt-5 flex justify-end gap-2">
			<button type="button" class="rounded-lg px-4 py-2 hover:bg-gray-100 dark:hover:bg-gray-800" disabled={loading} on:click={() => (show = false)}>{$i18n.t('Cancel')}</button>
			<button type="submit" class="inline-flex items-center gap-2 rounded-lg bg-gray-900 px-4 py-2 text-white disabled:opacity-40 dark:bg-gray-100 dark:text-gray-900" disabled={loading || !initialized || !validName}>
				{#if loading || initializing}<Spinner className="size-4" />{/if}{$i18n.t(edit ? 'Save' : 'Create')}
			</button>
		</div>
	</form>
</Modal>
