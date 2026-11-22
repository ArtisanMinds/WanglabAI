<script lang="ts">
	import { createEventDispatcher, getContext, onDestroy, tick } from 'svelte';
	import { folders as workspaceFolders } from '$lib/stores';
	import {
		createWorkspaceDirectory,
		uploadWorkspaceFile,
		getWorkspaceFiles,
		renameWorkspaceEntry,
		type WorkspaceFile,
		type WorkspaceScope
	} from '$lib/apis/projects';
	import Modal from '$lib/components/common/Modal.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import IconButton from '$lib/components/common/IconButton.svelte';
	import FileTypeIcon from '$lib/components/common/FileTypeIcon.svelte';
	import ArrowLeft from '$lib/components/icons/ArrowLeft.svelte';
	import ChevronRight from '$lib/components/icons/ChevronRight.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';

	export let show = false;
	export let action: 'create' | 'mkdir' | 'rename' | 'move' = 'mkdir';
	export let scope: WorkspaceScope = { projectId: null };
	export let directory = '.';
	export let location = '';
	export let entry: WorkspaceFile | null = null;
	export let savePath: ((destination: string) => Promise<void>) | undefined = undefined;
	const i18n = getContext('i18n');
	const dispatch = createEventDispatcher();
	let filename = '';
	let input: HTMLInputElement;
	let busy = false;
	let error = '';
	let folders: WorkspaceFile[] = [];
	let targetDirectory = '.';
	let targetLocation = 'source';
	let listing = false;
	let request: AbortController | null = null;
	let opened = false;
	$: title = action === 'create' ? 'New file' : action === 'mkdir' ? 'New folder' : action === 'rename' ? 'Rename' : 'Move to folder';
	$: targetName = targetLocation === 'source' ? location : targetLocation === 'personal'
		? $i18n.t('Conversation files') : $workspaceFolders.find(folder => folder.id === targetLocation)?.name ?? '';
	$: validName =
		filename.trim() && !/[/\\\x00]/.test(filename) && !['.', '..'].includes(filename.trim());
	$: if (show && !opened) {
		opened = true;
		error = '';
		filename = entry?.name ?? '';
		targetDirectory = directory;
		targetLocation = 'source';
		if (action === 'move') void browse(directory);
		else
			void tick().then(() => {
				input?.focus();
				const extension = entry?.type !== 'directory' ? filename.lastIndexOf('.') : -1;
				input?.setSelectionRange(0, extension > 0 ? extension : filename.length);
			});
	} else if (!show) {
		opened = false;
		request?.abort();
	}

	function destinationScope(): WorkspaceScope {
		return targetLocation === 'source' ? scope : targetLocation === 'personal'
			? { projectId: null } : { projectId: null, folderId: targetLocation };
	}

	async function browse(path: string) {
		request?.abort();
		const controller = new AbortController();
		request = controller;
		listing = true;
		error = '';
		try {
			const target = destinationScope();
			const result = await getWorkspaceFiles(localStorage.token, target, path, controller.signal);
			if (controller.signal.aborted) return;
			folders = result.entries
				.filter((folder) => folder.type === 'directory' && (targetLocation !== 'source' || folder.path !== entry?.path))
				.sort((a, b) => a.name.localeCompare(b.name, $i18n.language, { numeric: true }));
			targetDirectory = path;
		} catch (reason) {
			if (!controller.signal.aborted)
				error = reason instanceof Error ? reason.message : String(reason);
		} finally {
			if (request === controller) listing = false;
		}
	}

	async function save() {
		if (busy || listing || (action === 'move' ? targetLocation === 'source' && targetDirectory === directory : !validName)) return;
		busy = true;
		error = '';
		const target = { ...scope };
		try {
			const parent = action === 'move' ? targetDirectory : directory;
			const name = action === 'move' ? entry!.name : filename.trim();
			const destination = parent === '.' ? name : `${parent}/${name}`;
			if (savePath) await savePath(destination);
			else if (action === 'create')
				await uploadWorkspaceFile(localStorage.token, target, parent, new File([], name), { createOnly: true });
			else if (action === 'mkdir')
				await createWorkspaceDirectory(localStorage.token, target, destination);
			else await renameWorkspaceEntry(localStorage.token, target, entry!.path, destination, action === 'move' ? destinationScope() : target, entry?.file_id);
			show = false;
			if (!savePath) dispatch('complete', target);
		} catch (reason) {
			error = $i18n.t(reason instanceof Error ? reason.message : String(reason));
		} finally {
			busy = false;
		}
	}

	onDestroy(() => request?.abort());
</script>

<Modal bind:show size="sm">
	<form class="p-5 text-sm" on:submit|preventDefault={save}>
		<div class="mb-4 flex items-center justify-between gap-3">
			<h2 class="text-base font-medium">{$i18n.t(title)}</h2>
			<IconButton label={$i18n.t('Close')} disabled={busy} on:click={() => (show = false)}
				><XMark className="size-4" /></IconButton
			>
		</div>
		{#if action === 'move'}
			<div class="mb-3 flex items-center gap-2 text-gray-500">
				<FileTypeIcon name={entry?.name} directory={entry?.type === 'directory'} />
				<span class="truncate" title={entry?.name}>{entry?.name}</span>
			</div>
			<select bind:value={targetLocation} aria-label={$i18n.t('Destination folder')} class="mb-3 w-full rounded-md bg-gray-50 px-3 py-2 outline-none dark:bg-gray-900" disabled={busy} on:change={() => browse('.')}>
				<option value="source">{location}</option>
				{#if scope.projectId !== null || scope.folderId || scope.chatId}<option value="personal">{$i18n.t('Conversation files')}</option>{/if}
				{#each $workspaceFolders as folder (folder.id)}
					{#if folder.id !== scope.folderId}<option value={folder.id}>{folder.name}</option>{/if}
				{/each}
			</select>
			<div class="border-y border-gray-100 dark:border-gray-800">
				<div class="flex h-11 items-center gap-2">
					<IconButton
						label={$i18n.t('Back')}
						disabled={targetDirectory === '.' || listing || busy}
						on:click={() => browse(targetDirectory.split('/').slice(0, -1).join('/') || '.')}
						><ArrowLeft className="size-4" /></IconButton
					>
					<span
						class="min-w-0 truncate"
						title={targetDirectory === '.' ? targetName : targetDirectory}
						>{targetDirectory === '.' ? targetName : targetDirectory}</span
					>
					{#if listing}<Spinner className="ml-auto size-4 text-gray-400" />{/if}
				</div>
				<div class="h-52 overflow-y-auto pb-2" aria-busy={listing}>
					{#each folders as folder (folder.path)}
						<button
							type="button"
							class="flex w-full items-center gap-2 rounded-md px-2 py-2 text-left hover:bg-gray-100 dark:hover:bg-gray-800"
							disabled={listing || busy}
							on:click={() => browse(folder.path)}
						>
							<FileTypeIcon name={folder.name} directory />
							<span class="min-w-0 flex-1 truncate">{folder.name}</span><ChevronRight
								className="size-3.5 text-gray-400"
							/>
						</button>
					{:else}
						{#if !listing && !error}<div class="py-8 text-center text-gray-400">
								{$i18n.t('No subfolders')}
							</div>{/if}
					{/each}
				</div>
			</div>
		{:else}
			<input
				bind:this={input}
				bind:value={filename}
				class="w-full rounded-lg bg-gray-100 px-3 py-2.5 outline-none focus:ring-1 focus:ring-gray-300 dark:bg-gray-900 dark:focus:ring-gray-600"
				aria-label={$i18n.t('Name')}
				maxlength="255"
				autocomplete="off"
				required
				disabled={busy}
			/>
		{/if}
		{#if error}<p class="mt-3 break-words text-xs text-red-600 dark:text-red-400" role="alert">
				{error}
			</p>{/if}
		<div class="mt-5 flex justify-end gap-2">
			<button
				type="button"
				class="rounded-lg px-4 py-2 hover:bg-gray-100 dark:hover:bg-gray-800"
				disabled={busy}
				on:click={() => (show = false)}>{$i18n.t('Cancel')}</button
			>
			<button
				type="submit"
				class="inline-flex items-center gap-2 rounded-lg bg-gray-900 px-4 py-2 text-white disabled:opacity-40 dark:bg-gray-100 dark:text-gray-900"
				disabled={busy ||
					listing ||
					(action === 'move' ? targetLocation === 'source' && targetDirectory === directory : !validName)}
			>
				{#if busy}<Spinner className="size-4" />{/if}{$i18n.t(action === 'move' ? 'Move' : 'Save')}
			</button>
		</div>
	</form>
</Modal>
