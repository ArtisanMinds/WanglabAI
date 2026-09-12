<script lang="ts">
	import { getContext, onMount } from 'svelte';
	import { folders } from '$lib/stores';
	import { formatFileSize } from '$lib/utils';
	import {
		listWanglabProjects,
		getWorkspaceOverview,
		type WorkspaceOverview,
		type WanglabProject,
		type WorkspaceScope
	} from '$lib/apis/projects';
	import FolderOpen from '$lib/components/icons/FolderOpen.svelte';
	import Document from '$lib/components/icons/Document.svelte';
	import Search from '$lib/components/icons/Search.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import WorkspaceStorage from './WorkspaceStorage.svelte';

	const i18n = getContext('i18n');
	let projects: WanglabProject[] = [];
	let selected = 'personal';
	let scope: WorkspaceScope = { projectId: null, folderId: null };
	let label = '';
	let query = '';
	let loading = true;
	let error = '';
	let showFolders = false;
	let overview: WorkspaceOverview | null = null;
	let usageError = '';
	let usageRequest: AbortController | null = null;
	$: usageByKey = new Map(overview?.workspaces.map((item) => [item.key, item]) ?? []);
	$: folderRoots = new Set($folders.map((folder) => folder.meta?.workspace_root));
	$: directories = [
		...$folders.map((folder) => ({
			key: `folder:${folder.id}`,
			name: folder.meta?.workspace_label || folder.name,
			scope: { projectId: null, folderId: folder.id } as WorkspaceScope
		})),
		...projects
			.filter(
				(project) =>
					!project.archived && !folderRoots.has(`/home/user/workspace/.projects/${project.id}`)
			)
			.map((project) => ({
				key: `project:${project.id}`,
				name: project.name,
				scope: { projectId: project.id, folderId: null } as WorkspaceScope
			}))
	];
	$: visibleDirectories = directories.filter((item) =>
		item.name.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase())
	);
	$: activeDirectory = directories.find((item) => item.key === selected);

	function select(key: string, name: string, target: WorkspaceScope) {
		showFolders = false;
		if (selected === key) return;
		selected = key;
		label = name;
		scope = target;
	}

	async function refreshUsage() {
		usageRequest?.abort();
		const controller = new AbortController();
		usageRequest = controller;
		usageError = '';
		try {
			const result = await getWorkspaceOverview(localStorage.token, controller.signal);
			if (!controller.signal.aborted) overview = result;
		} catch (reason) {
			if (!controller.signal.aborted)
				usageError = reason instanceof Error ? reason.message : String(reason);
		}
	}

	onMount(() => {
		void refreshUsage();
		const controller = new AbortController();
		listWanglabProjects(localStorage.token, controller.signal)
			.then((result) => {
				projects = result.items;
			})
			.catch((reason) => {
				if (!controller.signal.aborted) error = String(reason);
			})
			.finally(() => {
				loading = false;
			});
		return () => {
			controller.abort();
			usageRequest?.abort();
		};
	});
</script>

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
		<button
			type="button"
			class="directory-link hover:bg-gray-50 aria-[current=page]:bg-gray-100 dark:hover:bg-gray-850 dark:aria-[current=page]:bg-gray-850"
			aria-current={selected === 'personal' ? 'page' : undefined}
			on:click={() => select('personal', '', { projectId: null, folderId: null })}
		>
			<Document className="size-4 shrink-0" /><span class="flex-1">{$i18n.t('Conversation files')}</span>
			{#if overview}<small class="shrink-0 tabular-nums text-gray-500"
					>{formatFileSize(overview.personal_bytes)}</small
				>{/if}
		</button>
		<div class="folder-heading text-gray-500">{$i18n.t('File folders')}</div>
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
				<button
					type="button"
					class="directory-link hover:bg-gray-50 aria-[current=page]:bg-gray-100 dark:hover:bg-gray-850 dark:aria-[current=page]:bg-gray-850"
					title={directory.name}
					data-workspace-folder={directory.scope.folderId}
					aria-current={selected === directory.key ? 'page' : undefined}
					on:click={() => select(directory.key, directory.name, directory.scope)}
				>
					<FolderOpen className="size-4 shrink-0" /><span class="flex-1">{directory.name}</span>
					{#if usageByKey.has(directory.key)}<small class="shrink-0 tabular-nums text-gray-500"
							>{formatFileSize(usageByKey.get(directory.key)!.used_bytes)}</small
						>{/if}
				</button>
			{/each}
			{#if loading}<div class="nav-status"><Spinner className="size-4" /></div>{/if}
			{#if error}<p class="nav-error text-red-600 dark:text-red-400" role="alert">{error}</p>{/if}
		</div>
		<div
			class="storage-summary border-t border-gray-100 dark:border-gray-800"
			aria-label={$i18n.t('Workspace storage')}
		>
			{#if overview}
				<div class="flex items-center justify-between gap-2">
					<span>{$i18n.t('Workspace storage')}</span><span class="tabular-nums"
						>{formatFileSize(overview.quota_bytes)}</span
					>
				</div>
				<progress
					class="w-full h-1.5 my-2 accent-blue-500"
					value={overview.quota_used_bytes}
					max={overview.quota_bytes || 1}
					aria-label={$i18n.t('Storage used')}
				></progress>
				<div class="flex flex-wrap justify-between gap-1 text-gray-500">
					<span
						>{$i18n.t('{{size}} used', { size: formatFileSize(overview.quota_used_bytes) })}</span
					><span
						>{$i18n.t('{{size}} available', {
							size: formatFileSize(overview.available_bytes)
						})}</span
					>
				</div>
			{:else if !usageError}<Spinner className="size-4" />{/if}
			{#if usageError}<button
					type="button"
					class="text-red-600 dark:text-red-400 text-left"
					title={usageError}
					on:click={refreshUsage}
					>{$i18n.t('Storage usage unavailable')} · {$i18n.t('Retry')}</button
				>{/if}
		</div>
	</aside>
	<main class="workspace-main">
		<WorkspaceStorage
			projectId={scope.projectId}
			folderId={scope.folderId}
			name={selected === 'personal' ? $i18n.t('Conversation files') : (activeDirectory?.name ?? label)}
			{overview}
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
		padding: 0 10px 12px;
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
	.storage-summary {
		flex-shrink: 0;
		margin-top: 12px;
		padding: 14px 8px 0;
		font-size: 11px;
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
