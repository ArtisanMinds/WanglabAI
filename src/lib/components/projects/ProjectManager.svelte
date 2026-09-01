<script lang="ts">
	import { getContext, onMount } from 'svelte';
	import { toast } from 'svelte-sonner';
	import { createEventDispatcher } from 'svelte';

	import {
		createWanglabProject,
		deleteWanglabProject,
		listWanglabProjects,
		updateWanglabProject,
		type WanglabProject
	} from '$lib/apis/projects';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Folder from '$lib/components/icons/Folder.svelte';
	import Search from '$lib/components/icons/Search.svelte';
	import Plus from '$lib/components/icons/Plus.svelte';
	import Pencil from '$lib/components/icons/Pencil.svelte';
	import GarbageBin from '$lib/components/icons/GarbageBin.svelte';
	import ArchiveBox from '$lib/components/icons/ArchiveBox.svelte';
	import Check from '$lib/components/icons/Check.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';

	const i18n = getContext('i18n');
	const dispatch = createEventDispatcher<{ changed: WanglabProject[] }>();
	const DEFAULT_QUOTA = 2 * 1024 ** 3;

	let projects: WanglabProject[] = [];
	let loading = true;
	let saving = false;
	let error = '';
	let query = '';
	let showForm = false;
	let editingId: number | null = null;
	let name = '';
	let description = '';

	$: visibleProjects = projects.filter((project) => {
		const normalized = query.trim().toLocaleLowerCase();
		return (
			!normalized ||
			`${project.name} ${project.description ?? ''}`.toLocaleLowerCase().includes(normalized)
		);
	});
	$: activeProjects = visibleProjects.filter((project) => !project.archived);
	$: archivedProjects = visibleProjects.filter((project) => project.archived);

	const formatBytes = (value: number) => {
		if (!Number.isFinite(value) || value <= 0) return '0 B';
		const units = ['B', 'KB', 'MB', 'GB', 'TB'];
		const index = Math.min(Math.floor(Math.log(value) / Math.log(1024)), units.length - 1);
		const amount = value / 1024 ** index;
		return `${amount >= 10 || index === 0 ? amount.toFixed(0) : amount.toFixed(1)} ${units[index]}`;
	};

	const loadProjects = async () => {
		loading = true;
		error = '';
		try {
			const result = await listWanglabProjects(localStorage.token);
			projects = result.items ?? [];
			dispatch('changed', projects);
		} catch (reason) {
			error = reason instanceof Error ? reason.message : String(reason);
		} finally {
			loading = false;
		}
	};

	const beginCreate = () => {
		editingId = null;
		name = '';
		description = '';
		showForm = true;
	};

	const beginEdit = (project: WanglabProject) => {
		editingId = project.id;
		name = project.name;
		description = project.description ?? '';
		showForm = true;
	};

	const cancelForm = () => {
		if (saving) return;
		showForm = false;
		editingId = null;
	};

	const saveProject = async () => {
		const trimmed = name.trim();
		if (!trimmed) {
			toast.error($i18n.t('Workspace name is required'));
			return;
		}
		saving = true;
		try {
			if (editingId === null) {
				const created = await createWanglabProject(localStorage.token, {
					name: trimmed,
					description: description.trim() || undefined,
					quota_bytes: DEFAULT_QUOTA
				});
				projects = [created, ...projects];
				toast.success($i18n.t('Workspace created'));
			} else {
				const updated = await updateWanglabProject(localStorage.token, editingId, {
					name: trimmed,
					description: description.trim() || undefined
				});
				projects = projects.map((project) => (project.id === updated.id ? updated : project));
				toast.success($i18n.t('Workspace updated'));
			}
			showForm = false;
			editingId = null;
			dispatch('changed', projects);
		} catch (reason) {
			toast.error(reason instanceof Error ? reason.message : String(reason));
		} finally {
			saving = false;
		}
	};

	const toggleArchive = async (project: WanglabProject) => {
		try {
			const updated = await updateWanglabProject(localStorage.token, project.id, {
				archived: !project.archived
			});
			projects = projects.map((item) => (item.id === updated.id ? updated : item));
			toast.success(
				updated.archived ? $i18n.t('Workspace archived') : $i18n.t('Workspace restored')
			);
			dispatch('changed', projects);
		} catch (reason) {
			toast.error(reason instanceof Error ? reason.message : String(reason));
		}
	};

	const removeProject = async (project: WanglabProject) => {
		if (
			!confirm(
				$i18n.t('Delete {{name}}? This only removes the workspace link.', { name: project.name })
			)
		)
			return;
		try {
			await deleteWanglabProject(localStorage.token, project.id);
			projects = projects.filter((item) => item.id !== project.id);
			toast.success($i18n.t('Workspace deleted'));
			dispatch('changed', projects);
		} catch (reason) {
			toast.error(reason instanceof Error ? reason.message : String(reason));
		}
	};

	onMount(() => {
		void loadProjects();
	});
</script>

<svelte:head>
	<title>{$i18n.t('Workspace')} • WanglabAI</title>
</svelte:head>

<div class="dsh-projects" data-project-navigator>
	<header class="navigator-header">
		<div class="navigator-crumbs" aria-label={$i18n.t('Workspace')}>
			<span>{$i18n.t('WanglabAI')}</span><span aria-hidden="true">/</span><span
				>{$i18n.t('Workspace')}</span
			>
		</div>
		<div class="navigator-title-row">
			<div class="navigator-title-copy">
				<h1>{$i18n.t('Workspace')}</h1>
				<p>
					{$i18n.t('Organize conversations, files, and terminal context in one private workspace.')}
				</p>
			</div>
			<button
				type="button"
				class="command-button command-button-primary"
				on:click={beginCreate}
				disabled={saving}
			>
				<Plus className="size-4" strokeWidth="2" />
				<span>{$i18n.t('New workspace')}</span>
			</button>
		</div>
	</header>

	<div class="navigator-toolbar">
		<label class="search-field">
			<span class="sr-only">{$i18n.t('Search workspaces')}</span>
			<Search className="search-icon" />
			<input type="search" bind:value={query} placeholder={$i18n.t('Search workspaces')} />
		</label>
		<span class="navigator-count"
			>{$i18n.t('{{count}} active workspaces', { count: activeProjects.length })}</span
		>
	</div>

	{#if showForm}
		<section class="project-form" aria-labelledby="project-form-title">
			<div class="project-form-heading">
				<h2 id="project-form-title">
					{editingId === null ? $i18n.t('Create workspace') : $i18n.t('Edit workspace')}
				</h2>
				<button
					type="button"
					class="icon-button"
					on:click={cancelForm}
					aria-label={$i18n.t('Close')}
					title={$i18n.t('Close')}
				>
					<XMark className="size-4" />
				</button>
			</div>
			<div class="project-form-fields">
				<label>
					<span>{$i18n.t('Name')}</span>
					<input bind:value={name} maxlength="120" autocomplete="off" />
				</label>
				<label>
					<span>{$i18n.t('Description')}</span>
					<input bind:value={description} maxlength="240" autocomplete="off" />
				</label>
			</div>
			<div class="project-form-actions">
				<button type="button" class="command-button" on:click={cancelForm} disabled={saving}
					>{$i18n.t('Cancel')}</button
				>
				<button
					type="button"
					class="command-button command-button-primary"
					on:click={saveProject}
					disabled={saving}
				>
					{#if saving}<Spinner className="size-4" />{:else}<Check className="size-4" />{/if}
					<span>{$i18n.t('Save')}</span>
				</button>
			</div>
		</section>
	{/if}

	{#if loading}
		<div class="navigator-state" role="status"><Spinner className="size-5" /></div>
	{:else if error}
		<section class="navigator-state navigator-error" role="alert">
			<p>{error}</p>
			<button type="button" class="command-button" on:click={loadProjects}
				>{$i18n.t('Retry')}</button
			>
		</section>
	{:else if projects.length === 0}
		<section class="navigator-state navigator-empty">
			<Folder className="empty-icon" />
			<h2>{$i18n.t('No workspaces yet')}</h2>
			<p>{$i18n.t('Create a workspace to bind conversations and terminal files.')}</p>
			<button type="button" class="command-button command-button-primary" on:click={beginCreate}>
				<Plus className="size-4" /><span>{$i18n.t('Create workspace')}</span>
			</button>
		</section>
	{:else}
		<div class="navigator-layout">
			<aside class="project-tree" aria-label={$i18n.t('Workspace')}>
				<div class="tree-heading">
					<h2>{$i18n.t('Workspace')}</h2>
					<span>{activeProjects.length}</span>
				</div>
				<div class="tree-list">
					{#if activeProjects.length === 0}
						<p class="tree-empty">{$i18n.t('No matching workspaces')}</p>
					{/if}
					{#each activeProjects as project (project.id)}
						<div class="tree-row">
							<div class="tree-select">
								<span class="project-glyph" aria-hidden="true"><Folder className="size-4" /></span>
								<span class="tree-copy">
									<strong>{project.name}</strong>
									<small>{project.description || project.slug}</small>
								</span>
							</div>
							<div class="tree-meta"><span>{formatBytes(project.quota_bytes)}</span></div>
							<div class="tree-actions">
								<button
									type="button"
									class="icon-button"
									on:click={() => beginEdit(project)}
									aria-label={$i18n.t('Edit workspace')}
									title={$i18n.t('Edit workspace')}><Pencil className="size-4" /></button
								>
								<button
									type="button"
									class="icon-button"
									on:click={() => toggleArchive(project)}
									aria-label={$i18n.t('Archive workspace')}
									title={$i18n.t('Archive workspace')}><ArchiveBox className="size-4" /></button
								>
								<button
									type="button"
									class="icon-button danger"
									on:click={() => removeProject(project)}
									aria-label={$i18n.t('Delete workspace')}
									title={$i18n.t('Delete workspace')}><GarbageBin className="size-4" /></button
								>
							</div>
						</div>
					{/each}
				</div>
				{#if archivedProjects.length > 0}
					<div class="archived-tree">
						<div class="tree-heading">
							<h3>{$i18n.t('Archived')}</h3>
							<span>{archivedProjects.length}</span>
						</div>
						{#each archivedProjects as project (project.id)}
							<div class="archived-row">
								<span class="project-glyph archived-glyph" aria-hidden="true"
									><Folder className="size-4" /></span
								>
								<span class="tree-copy"
									><strong>{project.name}</strong><small>{project.slug}</small></span
								>
								<button type="button" class="command-button" on:click={() => toggleArchive(project)}
									>{$i18n.t('Restore')}</button
								>
								<button
									type="button"
									class="icon-button danger"
									on:click={() => removeProject(project)}
									aria-label={$i18n.t('Delete workspace')}
									title={$i18n.t('Delete workspace')}><GarbageBin className="size-4" /></button
								>
							</div>
						{/each}
					</div>
				{/if}
			</aside>
		</div>
	{/if}
</div>

<style>
	.dsh-projects {
		--project-border: var(--dsw-alias-border-l2, rgb(229 231 235 / 0.95));
		--project-border-strong: var(--dsw-alias-border-l1, rgb(209 213 219 / 0.95));
		--project-surface: var(--dsw-alias-bg-base, #fff);
		--project-layer: var(--dsw-alias-bg-layer-1, #fbfbfc);
		--project-subtle: var(--dsw-alias-bg-module-platform, #f7f7f8);
		--project-code: var(--dsw-alias-markdown-code-block, #f3f4f5);
		--project-text: var(--dsw-alias-label-primary, #202124);
		--project-secondary: var(--dsw-alias-label-secondary, #52555b);
		--project-muted: var(--dsw-alias-label-tertiary, #73767d);
		--project-hover: var(--dsw-alias-interactive-bg-hover, #f0f1f2);
		--project-hover-solid: var(--dsw-alias-interactive-bg-hover-solid, #e9eaec);
		--project-focus: var(--dsw-alias-brand-primary, #1769e0);
		--project-danger: var(--dsw-alias-state-error-primary, #c8362e);
		--project-danger-hover: var(--dsw-alias-interactive-bg-hover-danger, #fff0ef);
		--project-primary: var(--dsw-alias-button-primary-fill, #202124);
		--project-primary-hover: var(--dsw-alias-button-primary-hover, #383a3e);
		--project-primary-text: var(--dsw-alias-label-primary-foreground, #fff);
		display: flex;
		width: 100%;
		min-width: 0;
		min-height: calc(100dvh - 3.5rem);
		flex-direction: column;
		background: var(--project-surface);
		color: var(--project-text);
		font-size: 0.8125rem;
	}

	.dsh-projects :global(*) {
		box-sizing: border-box;
	}

	.dsh-projects :global(button),
	.dsh-projects :global(input) {
		font: inherit;
		letter-spacing: 0;
	}

	.dsh-projects :global(button:focus-visible),
	.dsh-projects :global(input:focus-visible) {
		outline: 2px solid var(--project-focus);
		outline-offset: 1px;
	}

	.navigator-header {
		display: grid;
		gap: 0.375rem;
		padding: 0.875rem 1rem 0.75rem;
		border-bottom: 1px solid var(--project-border);
		background: var(--project-surface);
	}

	.navigator-crumbs {
		display: flex;
		min-width: 0;
		align-items: center;
		gap: 0.375rem;
		overflow: hidden;
		color: var(--project-muted);
		font-size: 0.6875rem;
		line-height: 1rem;
		white-space: nowrap;
	}

	.navigator-crumbs span {
		overflow: hidden;
		text-overflow: ellipsis;
	}

	.navigator-title-row,
	.navigator-title-copy,
	.navigator-toolbar,
	.project-form-heading,
	.project-form-actions,
	.tree-heading,
	.archived-row {
		display: flex;
		min-width: 0;
		align-items: center;
	}

	.navigator-title-row {
		justify-content: space-between;
		gap: 1rem;
	}

	.navigator-title-copy {
		align-items: flex-start;
		flex-direction: column;
		gap: 0.125rem;
	}

	.navigator-title-copy h1,
	.navigator-title-copy p,
	.project-form-heading h2,
	.navigator-state h2,
	.navigator-state p,
	.tree-heading h2,
	.tree-heading h3,
	.tree-empty {
		margin: 0;
	}

	.navigator-title-copy h1 {
		font-size: 1rem;
		font-weight: 600;
		line-height: 1.375rem;
	}

	.navigator-title-copy p {
		max-width: 48rem;
		color: var(--project-muted);
		font-size: 0.75rem;
		line-height: 1.125rem;
	}

	.command-button,
	.icon-button {
		display: inline-flex;
		flex: none;
		align-items: center;
		justify-content: center;
		border: 1px solid var(--project-border);
		background: var(--project-surface);
		color: var(--project-secondary);
		cursor: pointer;
	}

	.command-button {
		min-height: 1.875rem;
		gap: 0.375rem;
		padding: 0.25rem 0.625rem;
		border-radius: 6px;
		font-size: 0.75rem;
		font-weight: 500;
		line-height: 1rem;
		white-space: nowrap;
	}

	.command-button:hover:not(:disabled),
	.icon-button:hover:not(:disabled) {
		background: var(--project-hover);
		color: var(--project-text);
	}

	.command-button-primary {
		border-color: var(--project-primary);
		background: var(--project-primary);
		color: var(--project-primary-text);
	}

	.command-button-primary:hover:not(:disabled) {
		border-color: var(--project-primary-hover);
		background: var(--project-primary-hover);
		color: var(--project-primary-text);
	}

	.command-button:disabled,
	.icon-button:disabled {
		cursor: default;
		opacity: 0.45;
	}

	.icon-button {
		width: 1.625rem;
		height: 1.625rem;
		padding: 0;
		border-color: transparent;
		border-radius: 6px;
	}

	.icon-button.danger {
		color: var(--project-muted);
	}

	.icon-button.danger:hover {
		background: var(--project-danger-hover);
		color: var(--project-danger);
	}

	.navigator-toolbar {
		gap: 0.75rem;
		padding: 0.5rem 1rem;
		border-bottom: 1px solid var(--project-border);
		background: var(--project-subtle);
	}

	.search-field {
		position: relative;
		display: flex;
		width: min(24rem, 100%);
		min-width: 0;
		align-items: center;
	}

	.search-field :global(.search-icon) {
		position: absolute;
		left: 0.5rem;
		width: 0.875rem;
		height: 0.875rem;
		color: var(--project-muted);
		pointer-events: none;
	}

	.search-field input {
		width: 100%;
		height: 1.875rem;
		min-width: 0;
		padding: 0 0.625rem 0 1.75rem;
		border: 1px solid var(--project-border);
		border-radius: 6px;
		background: var(--project-surface);
		color: var(--project-text);
		font-size: 0.75rem;
		outline: none;
	}

	.search-field input::placeholder {
		color: var(--project-muted);
	}

	.search-field input:focus {
		border-color: var(--project-focus);
		box-shadow: 0 0 0 1px var(--project-focus);
	}

	.navigator-count {
		margin-left: auto;
		color: var(--project-muted);
		font-size: 0.6875rem;
		line-height: 1rem;
		white-space: nowrap;
	}

	.project-form {
		display: grid;
		gap: 0.75rem;
		padding: 0.75rem 1rem;
		border-bottom: 1px solid var(--project-border);
		background: var(--project-layer);
	}

	.project-form-heading {
		justify-content: space-between;
		gap: 0.75rem;
	}

	.project-form-heading h2,
	.navigator-state h2 {
		font-size: 0.8125rem;
		font-weight: 600;
		line-height: 1.125rem;
	}

	.project-form-fields {
		display: grid;
		grid-template-columns: minmax(0, 0.75fr) minmax(0, 1.25fr);
		gap: 0.75rem;
	}

	.project-form-fields label {
		display: grid;
		min-width: 0;
		gap: 0.25rem;
		color: var(--project-secondary);
		font-size: 0.6875rem;
		font-weight: 500;
		line-height: 1rem;
	}

	.project-form-fields input {
		width: 100%;
		height: 2rem;
		min-width: 0;
		padding: 0 0.625rem;
		border: 1px solid var(--project-border-strong);
		border-radius: 5px;
		background: var(--project-surface);
		color: var(--project-text);
		font-size: 0.75rem;
		outline: none;
	}

	.project-form-fields input:focus {
		border-color: var(--project-focus);
		box-shadow: 0 0 0 1px var(--project-focus);
	}

	.project-form-actions {
		justify-content: flex-end;
		gap: 0.5rem;
	}

	.navigator-state {
		display: flex;
		min-height: 18rem;
		align-items: center;
		justify-content: center;
		gap: 0.625rem;
		padding: 2rem 1rem;
		color: var(--project-muted);
		text-align: center;
	}

	.navigator-error,
	.navigator-empty {
		flex-direction: column;
	}

	.navigator-error p {
		max-width: 40rem;
		color: var(--project-danger);
		font-size: 0.75rem;
		line-height: 1.125rem;
	}

	.navigator-empty p {
		max-width: 32rem;
		font-size: 0.75rem;
		line-height: 1.125rem;
	}

	.navigator-state :global(.empty-icon) {
		width: 1.5rem;
		height: 1.5rem;
		color: var(--project-muted);
	}

	.navigator-layout {
		display: grid;
		min-width: 0;
		min-height: 0;
		flex: 1;
		grid-template-columns: minmax(15rem, 28rem);
		background: var(--project-surface);
	}

	.project-tree {
		display: flex;
		min-width: 0;
		min-height: 0;
		flex-direction: column;
		border-right: 1px solid var(--project-border);
		background: var(--project-subtle);
	}

	.tree-heading {
		height: 2.25rem;
		flex: none;
		justify-content: space-between;
		gap: 0.5rem;
		padding: 0 0.75rem;
		border-bottom: 1px solid var(--project-border);
		color: var(--project-muted);
	}

	.tree-heading h2,
	.tree-heading h3,
	.tree-heading span {
		font-size: 0.6875rem;
		font-weight: 500;
		line-height: 1rem;
	}

	.tree-heading span {
		font-family: var(--ds-font-family-code, ui-monospace, SFMono-Regular, Menlo, monospace);
		font-variant-numeric: tabular-nums;
	}

	.tree-list {
		display: grid;
		flex: 1;
		align-content: start;
		gap: 0.125rem;
		min-height: 0;
		padding: 0.375rem;
		overflow-y: auto;
	}

	.tree-empty {
		padding: 0.625rem 0.5rem;
		color: var(--project-muted);
		font-size: 0.75rem;
		line-height: 1.125rem;
	}

	.tree-row {
		position: relative;
		display: grid;
		min-width: 0;
		grid-template-columns: minmax(0, 1fr) auto;
		grid-template-areas: 'select meta';
		align-items: center;
		border: 1px solid transparent;
		border-radius: 6px;
		background: transparent;
		color: var(--project-text);
	}

	.tree-row:hover,
	.tree-row:focus-within {
		background: var(--project-hover);
	}

	.tree-select {
		grid-area: select;
		display: flex;
		width: 100%;
		min-width: 0;
		min-height: 2.75rem;
		align-items: center;
		gap: 0.5rem;
		padding: 0.375rem 0.25rem 0.375rem 0.5rem;
		border: 0;
		background: transparent;
		color: inherit;
		text-align: left;
	}

	.project-glyph {
		display: grid;
		width: 1.25rem;
		height: 1.25rem;
		flex: none;
		place-items: center;
		color: var(--project-muted);
	}

	.tree-copy {
		display: flex;
		min-width: 0;
		flex: 1;
		align-items: flex-start;
		flex-direction: column;
		gap: 0.0625rem;
	}

	.tree-copy strong,
	.tree-copy small {
		width: 100%;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}

	.tree-copy strong {
		font-size: 0.75rem;
		font-weight: 500;
		line-height: 1.125rem;
	}

	.tree-copy small {
		color: var(--project-muted);
		font-size: 0.6875rem;
		line-height: 1rem;
	}

	.tree-meta {
		grid-area: meta;
		padding-right: 0.5rem;
		color: var(--project-muted);
		font-family: var(--ds-font-family-code, ui-monospace, SFMono-Regular, Menlo, monospace);
		font-size: 0.625rem;
		font-variant-numeric: tabular-nums;
		line-height: 1rem;
		white-space: nowrap;
	}

	.tree-actions {
		position: absolute;
		top: 50%;
		right: 0.25rem;
		display: none;
		align-items: center;
		gap: 0.0625rem;
		padding: 0.125rem;
		border: 1px solid var(--project-border);
		border-radius: 6px;
		background: var(--project-surface);
		transform: translateY(-50%);
	}

	.tree-row:hover .tree-actions,
	.tree-row:focus-within .tree-actions {
		display: flex;
	}

	.tree-row:hover .tree-meta,
	.tree-row:focus-within .tree-meta {
		visibility: hidden;
	}

	.archived-tree {
		flex: none;
		max-height: 13rem;
		overflow-y: auto;
		border-top: 1px solid var(--project-border);
		background: var(--project-layer);
	}

	.archived-tree .tree-heading {
		position: sticky;
		top: 0;
		z-index: 1;
		background: var(--project-layer);
	}

	.archived-row {
		gap: 0.375rem;
		min-height: 2.5rem;
		padding: 0.25rem 0.375rem 0.25rem 0.625rem;
		border-bottom: 1px solid var(--project-border);
		color: var(--project-muted);
	}

	.archived-row:last-child {
		border-bottom: 0;
	}

	.archived-row .tree-copy {
		min-width: 4rem;
	}

	.archived-row .command-button {
		min-height: 1.625rem;
		padding: 0.125rem 0.45rem;
		font-size: 0.6875rem;
	}

	.archived-glyph {
		opacity: 0.65;
	}

	.tree-list,
	.archived-tree {
		scrollbar-color: var(--dsw-alias-scrollbar-bg-l2, #c8c9cc) transparent;
		scrollbar-width: thin;
	}

	:global(.dark) .dsh-projects {
		--project-border: var(--dsw-alias-border-l2, rgb(63 63 70 / 0.95));
		--project-border-strong: var(--dsw-alias-border-l1, rgb(82 82 91 / 0.95));
		--project-surface: var(--dsw-alias-bg-base, #18181b);
		--project-layer: var(--dsw-alias-bg-layer-1, #1d1d20);
		--project-subtle: var(--dsw-alias-bg-module-platform, #202024);
		--project-code: var(--dsw-alias-markdown-code-block, #252529);
		--project-text: var(--dsw-alias-label-primary, #f4f4f5);
		--project-secondary: var(--dsw-alias-label-secondary, #c4c4ca);
		--project-muted: var(--dsw-alias-label-tertiary, #a1a1aa);
		--project-hover: var(--dsw-alias-interactive-bg-hover, #29292d);
		--project-hover-solid: var(--dsw-alias-interactive-bg-hover-solid, #303035);
		--project-focus: var(--dsw-alias-brand-primary, #6aa5ff);
		--project-danger: var(--dsw-alias-state-error-primary, #ff817a);
		--project-danger-hover: var(--dsw-alias-interactive-bg-hover-danger, #3a2424);
		--project-primary: var(--dsw-alias-button-primary-fill, #f4f4f5);
		--project-primary-hover: var(--dsw-alias-button-primary-hover, #d4d4d8);
		--project-primary-text: var(--dsw-alias-label-primary-foreground, #18181b);
	}

	@media (max-width: 900px) {
		.navigator-layout {
			grid-template-columns: minmax(13.5rem, 28rem);
		}

		.tree-row {
			grid-template-columns: minmax(0, 1fr);
			grid-template-areas: 'select';
		}

		.tree-meta {
			display: none;
		}
	}

	@media (max-width: 720px) {
		.dsh-projects {
			min-height: 100dvh;
		}

		.navigator-title-row {
			align-items: flex-start;
			flex-direction: column;
		}

		.navigator-title-row .command-button,
		.navigator-toolbar,
		.search-field {
			width: 100%;
		}

		.navigator-toolbar {
			align-items: stretch;
			flex-direction: column;
			gap: 0.375rem;
		}

		.navigator-count {
			margin-left: 0;
		}

		.project-form-fields,
		.navigator-layout {
			grid-template-columns: minmax(0, 1fr);
		}

		.project-tree {
			max-height: min(44dvh, 24rem);
			border-right: 0;
			border-bottom: 1px solid var(--project-border);
		}

		.tree-actions {
			display: flex;
		}

		.tree-meta {
			display: none;
		}

		.tree-select {
			padding-right: 7.75rem;
		}

		.archived-row {
			flex-wrap: wrap;
		}
	}

	@media (prefers-reduced-motion: reduce) {
		.dsh-projects :global(*) {
			scroll-behavior: auto;
		}
	}
</style>
