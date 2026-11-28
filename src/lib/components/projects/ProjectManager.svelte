<script lang="ts">
	import { getContext, onMount } from 'svelte';
	import { folders } from '$lib/stores';
	import { formatFileSize } from '$lib/utils';
	import { folderTree } from '$lib/utils/folderTree';
	import { createNewFolder, getFolders, syncWorkspaceFolders } from '$lib/apis/folders';
	import {
		getWorkspaceOverview,
		type WorkspaceOverview,
		type WorkspaceScope
	} from '$lib/apis/projects';
	import Folder from '$lib/components/icons/Folder.svelte';
	import Document from '$lib/components/icons/Document.svelte';
	import Grid from '$lib/components/icons/Grid.svelte';
	import Search from '$lib/components/icons/Search.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import IconButton from '$lib/components/common/IconButton.svelte';
	import StorageUsageFooter from '$lib/components/common/StorageUsageFooter.svelte';
	import Plus from '$lib/components/icons/Plus.svelte';
	import ChevronRight from '$lib/components/icons/ChevronRight.svelte';
	import ChevronDown from '$lib/components/icons/ChevronDown.svelte';
	import FolderModal from '$lib/components/layout/Sidebar/Folders/FolderModal.svelte';
	import WorkspaceStorage from './WorkspaceStorage.svelte';

	const i18n = getContext('i18n');
	const homeEntries = [
		{ key: 'all', title: 'All workspaces', icon: Grid },
		{ key: 'personal', title: 'Conversation files', icon: Document }
	];
	let selected = 'all';
	let scope: WorkspaceScope = { projectId: null, folderId: null };
	let label = '';
	let query = '';
	let loading = true;
	let error = '';
	let showFolders = false;
	let overview: WorkspaceOverview | null = null;
	let usageRevision = 0;
	let showNewFolder = false;
	let newFolderParent: string | null = null;
	let collapsed = new Set<string>();
	$: folderRows = folderTree($folders, $i18n.language);
	$: usageByKey = new Map(overview?.workspaces.map((item) => [item.key, item]) ?? []);
	$: directories = folderRows.map(({ folder, depth, ancestors, path, hasChildren }) => ({
			key: `folder:${folder.id}`,
			name: folder.name,
			depth, ancestors, path: path.join(' / '), hasChildren,
			scope: { projectId: null, folderId: folder.id } as WorkspaceScope
		}));
	$: visibleDirectories = directories.filter((item) => query.trim()
		? item.path.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase())
		: item.ancestors.every((id) => !collapsed.has(id)));
	$: activeDirectory = directories.find((item) => item.key === selected);
	$: homeEntry = homeEntries.find((entry) => entry.key === selected);
	$: if (!loading && selected.startsWith('folder:') && !activeDirectory) select('all', '', { projectId: null, folderId: null });

	function newFolder(parentId: string | null) {
		newFolderParent = parentId;
		showNewFolder = true;
	}

	async function createFolder(form) {
		const created = await createNewFolder(localStorage.token, form);
		if (!created) return false;
		const updated = await getFolders(localStorage.token);
		folders.set(updated);
		collapsed = new Set([...collapsed].filter((id) => id !== form.parent_id));
		query = '';
		select(`folder:${created.id}`, created.name, { projectId: null, folderId: created.id });
		window.dispatchEvent(new CustomEvent('wangh:folders-changed'));
		void refreshUsage();
		return true;
	}

	function select(key: string, name: string, target: WorkspaceScope) {
		showFolders = false;
		if (selected === key) return;
		selected = key;
		label = name;
		scope = target;
	}

	function openWorkspace({ detail }: CustomEvent<WorkspaceScope>) {
		if (detail.folderId) {
			const directory = directories.find((item) => item.scope.folderId === detail.folderId);
			if (directory) select(directory.key, directory.name, detail);
		} else if (detail.projectId != null) {
			const key = `project:${detail.projectId}`;
			select(key, usageByKey.get(key)?.name ?? key, detail);
		} else {
			select('personal', '', detail);
		}
	}

	function refreshUsage() {
		usageRevision += 1;
	}

	onMount(() => {
		const controller = new AbortController();
		const token = localStorage.token;
		const sync = syncWorkspaceFolders(token, controller.signal)
			.catch((reason) => {
				if (!controller.signal.aborted) error = String(reason?.detail ?? reason);
				return null;
			});
		const initial = getFolders(token, controller.signal)
			.then((folderList) => { if (!controller.signal.aborted) folders.set(folderList); })
			.catch((reason) => { if (!controller.signal.aborted) error = String(reason); })
			.finally(() => { if (!controller.signal.aborted) loading = false; });
		void Promise.all([initial, sync]).then(async ([, result]) => {
			if (!result?.changed || controller.signal.aborted) return;
			const folderList = await getFolders(token, controller.signal);
			if (!controller.signal.aborted) folders.set(folderList);
		}).catch((reason) => { if (!controller.signal.aborted) error = String(reason); });
		return () => controller.abort();
	});
</script>

<FolderModal bind:show={showNewFolder} parentId={newFolderParent} onSubmit={createFolder} />

<svelte:head><title>{$i18n.t('Workspace')} • WanglabAI</title></svelte:head>

<div
	class="workspace-files bg-white text-gray-700 dark:bg-gray-900 dark:text-gray-200"
	class:show-folders={showFolders}
	data-workspace-files
>
	<aside
		class="workspace-nav border-gray-100 dark:border-gray-800"
		aria-label={$i18n.t('File folders')}
	>
		<h1>{$i18n.t('Workspace')}</h1>
		{#each homeEntries as entry (entry.key)}
		<button
			type="button"
			class="directory-link hover:bg-gray-50 aria-[current=page]:bg-gray-100 dark:hover:bg-gray-850 dark:aria-[current=page]:bg-gray-850"
			aria-current={selected === entry.key ? 'page' : undefined}
			on:click={() => select(entry.key, '', { projectId: null, folderId: null })}
		>
			<svelte:component this={entry.icon} className="size-4 shrink-0" /><span class="flex-1">{$i18n.t(entry.title)}</span>
			{#if entry.key === 'personal' && overview}<small class="shrink-0 tabular-nums text-gray-500"
					>{formatFileSize(overview.personal_bytes)}</small
				>{/if}
		</button>
		{/each}
		<div class="folder-heading flex items-center justify-between text-gray-500">
			<span>{$i18n.t('File folders')}</span>
			<IconButton label={$i18n.t('New folder')} disabled={loading} on:click={() => newFolder(null)}><Plus className="size-4" /></IconButton>
		</div>
		<label
			class="folder-search bg-gray-50 text-gray-500 focus-within:ring-1 focus-within:ring-gray-200 dark:bg-gray-850 dark:focus-within:ring-gray-700"
			><Search className="size-3.5 shrink-0" />
			<input
				type="search"
				bind:value={query}
				placeholder={$i18n.t('Search folders')}
				aria-label={$i18n.t('Search folders')}
			/>
		</label>
		<div class="directory-list">
			{#each visibleDirectories as directory (directory.key)}
				<div class="directory-row hover:bg-gray-50 dark:hover:bg-gray-850" class:active={selected === directory.key} style:margin-left={`${Math.min(directory.depth, 6) * 12}px`}>
					{#if directory.hasChildren}
						<button type="button" class="flex h-8 w-5 shrink-0 items-center justify-center rounded-md text-gray-500 hover:bg-gray-100 dark:hover:bg-gray-800" aria-label={`${$i18n.t(collapsed.has(directory.scope.folderId!) ? 'Expand' : 'Collapse')}: ${directory.name}`} aria-expanded={!collapsed.has(directory.scope.folderId!)} on:click={() => {
							const next = new Set(collapsed);
							if (next.has(directory.scope.folderId!)) next.delete(directory.scope.folderId!); else next.add(directory.scope.folderId!);
							collapsed = next;
						}}>
							{#if collapsed.has(directory.scope.folderId!)}<ChevronRight className="size-3" />{:else}<ChevronDown className="size-3" />{/if}
						</button>
					{:else}<span class="w-5 shrink-0"></span>{/if}
				<button
					type="button"
					class="directory-link"
					title={directory.path}
					data-workspace-folder={directory.scope.folderId}
					aria-current={selected === directory.key ? 'page' : undefined}
					on:click={() => select(directory.key, directory.name, directory.scope)}
				>
					<Folder className="size-4 shrink-0" /><span class="flex-1">{directory.name}</span>
					{#if usageByKey.has(directory.key)}<small class="shrink-0 tabular-nums text-gray-500"
							>{formatFileSize(usageByKey.get(directory.key)!.used_bytes)}</small
						>{/if}
				</button>
					{#if directory.scope.folderId}
						<div class="directory-action"><IconButton label={$i18n.t('New subfolder in {{name}}', { name: directory.name })} on:click={() => newFolder(directory.scope.folderId!)}><Plus className="size-3.5" /></IconButton></div>
					{/if}
				</div>
			{/each}
			{#if !loading && !error && !visibleDirectories.length}
				<p class="px-2 py-5 text-center text-xs text-gray-500">{$i18n.t(query.trim() ? 'No results found' : 'Main directory is empty')}</p>
			{/if}
			{#if loading}<div class="nav-status"><Spinner className="size-4" /></div>{/if}
			{#if error}<p class="nav-error text-red-600 dark:text-red-400" role="alert">{error}</p>{/if}
		</div>
		<div class="-mx-2.5 shrink-0">
			<StorageUsageFooter label={$i18n.t('Workspace storage')} load={getWorkspaceOverview}
				refresh={usageRevision} onLoaded={(usage) => { overview = usage; }} />
		</div>
	</aside>
	<main class="workspace-main">
		<WorkspaceStorage
			allWorkspaces={selected === 'all'}
			workspaceDirectories={directories}
			projectId={scope.projectId}
			folderId={scope.folderId}
			name={homeEntry ? $i18n.t(homeEntry.title) : (activeDirectory?.name ?? label)}
			{overview}
			on:openWorkspace={openWorkspace}
			on:change={refreshUsage}
			on:refresh={refreshUsage}
			on:back={() => (showFolders = true)}
		/>
	</main>
</div>

<style>
	.workspace-files {
		display: flex;
		width: 100%;
		height: 100%;
		min-width: 0;
		min-height: 0;
		overflow: hidden;
		letter-spacing: 0;
	}
	.workspace-nav {
		display: flex;
		flex-direction: column;
		flex: 0 0 230px;
		min-width: 0;
		padding: 0 10px;
		border-right-width: 1px;
	}
	h1 {
		display: flex;
		align-items: center;
		flex-shrink: 0;
		height: 56px;
		padding: 0 8px;
		font-size: 16px;
		font-weight: 500;
	}
	.directory-link {
		display: flex;
		align-items: center;
		gap: 10px;
		flex-shrink: 0;
		width: 100%;
		min-width: 0;
		min-height: 36px;
		padding: 8px;
		border-radius: 6px;
		text-align: start;
		font-size: 13px;
	}
	.directory-link span {
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.directory-link[aria-current='page'] {
		font-weight: 500;
	}
	.directory-row { display: grid; grid-template-columns: 20px minmax(0, 1fr) 28px; align-items: center; min-width: 0; min-height: 36px; padding-inline: 2px 4px; border-radius: 6px; }
	.directory-row.active { background: #f3f4f6; }
	:global(.dark) .directory-row.active { background: #262626; }
	.directory-row .directory-link { gap: 8px; padding: 8px 4px; }
	.directory-row small { font-size: 11px; }
	.directory-action { display: flex; align-items: center; justify-content: center; }
	.directory-action :global(button) { width: 28px; height: 28px; }
	.folder-heading {
		flex-shrink: 0;
		padding: 18px 8px 8px;
		font-size: 12px;
	}
	.folder-search {
		display: flex;
		flex-shrink: 0;
		align-items: center;
		gap: 8px;
		height: 34px;
		margin-bottom: 8px;
		padding: 0 8px;
		border-radius: 8px;
	}
	.folder-search input {
		width: 100%;
		min-width: 0;
		outline: none;
		background: transparent;
		font-size: 12px;
		color: inherit;
	}
	.directory-list {
		flex: 1;
		min-height: 0;
		overflow-y: auto;
	}
	.nav-status {
		display: grid;
		place-items: center;
		height: 36px;
	}
	.nav-error {
		padding: 8px;
		overflow-wrap: anywhere;
		font-size: 12px;
	}
	.workspace-main {
		min-width: 0;
		min-height: 0;
		flex: 1;
		overflow: hidden;
	}
	@media (max-width: 767px) {
		.workspace-nav {
			display: none;
			flex-basis: 100%;
			border: 0;
		}
		.show-folders .workspace-nav {
			display: flex;
		}
		.show-folders .workspace-main {
			display: none;
		}
	}
</style>
