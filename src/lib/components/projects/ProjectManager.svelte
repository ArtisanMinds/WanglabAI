<script lang="ts">
	import { getContext, onDestroy, onMount, tick } from 'svelte';
	import { toast } from 'svelte-sonner';

	import {
		createWanglabProject,
		deleteWanglabProject,
		listWanglabProjectChats,
		listWanglabProjects,
		updateWanglabProject,
		type WanglabProject,
		type WanglabProjectChat
	} from '$lib/apis/projects';
	import Modal from '$lib/components/common/Modal.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import ArchiveBox from '$lib/components/icons/ArchiveBox.svelte';
	import ArrowLeft from '$lib/components/icons/ArrowLeft.svelte';
	import ArrowRight from '$lib/components/icons/ArrowRight.svelte';
	import ChatBubbleOval from '$lib/components/icons/ChatBubbleOval.svelte';
	import Check from '$lib/components/icons/Check.svelte';
	import FolderOpen from '$lib/components/icons/FolderOpen.svelte';
	import GarbageBin from '$lib/components/icons/GarbageBin.svelte';
	import Pencil from '$lib/components/icons/Pencil.svelte';
	import Plus from '$lib/components/icons/Plus.svelte';
	import Search from '$lib/components/icons/Search.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';

	const i18n = getContext('i18n');

	let projects: WanglabProject[] = [];
	let chats: WanglabProjectChat[] = [];
	let selectedProjectId: number | null = null;
	let loading = true;
	let chatsLoading = false;
	let saving = false;
	let error = '';
	let chatsError = '';
	let query = '';
	let detailOpen = false;
	let showForm = false;
	let editingId: number | null = null;
	let name = '';
	let description = '';
	let nameInput: HTMLInputElement;
	let chatRequest: AbortController | null = null;

	$: normalizedQuery = query.trim().toLocaleLowerCase();
	$: visibleProjects = projects.filter(
		(project) =>
			!normalizedQuery ||
			`${project.name} ${project.description ?? ''} ${project.slug}`
				.toLocaleLowerCase()
				.includes(normalizedQuery)
	);
	$: activeProjects = visibleProjects.filter((project) => !project.archived);
	$: archivedProjects = visibleProjects.filter((project) => project.archived);
	$: selectedProject = projects.find((project) => project.id === selectedProjectId) ?? null;

	const formatBytes = (value: number) => {
		if (!Number.isFinite(value) || value <= 0) return '0 B';
		const units = ['B', 'KB', 'MB', 'GB', 'TB'];
		const index = Math.min(Math.floor(Math.log(value) / Math.log(1024)), units.length - 1);
		const amount = value / 1024 ** index;
		return `${amount >= 10 || index === 0 ? amount.toFixed(0) : amount.toFixed(1)} ${units[index]}`;
	};

	const formatDate = (timestamp: number) =>
		new Intl.DateTimeFormat($i18n.language, {
			dateStyle: 'medium',
			timeStyle: 'short'
		}).format(timestamp * 1000);

	const loadProjectChats = async (projectId: number) => {
		chatRequest?.abort();
		const controller = new AbortController();
		chatRequest = controller;
		chats = [];
		chatsError = '';
		chatsLoading = true;
		try {
			chats = await listWanglabProjectChats(localStorage.token, projectId, {
				includeArchived: false,
				limit: 100,
				signal: controller.signal
			});
		} catch (reason) {
			if (controller.signal.aborted) return;
			chatsError = reason instanceof Error ? reason.message : String(reason);
		} finally {
			if (chatRequest === controller) {
				chatRequest = null;
				chatsLoading = false;
			}
		}
	};

	const selectProject = (project: WanglabProject, openDetail = true) => {
		detailOpen = openDetail;
		if (selectedProjectId === project.id) return;
		selectedProjectId = project.id;
		void loadProjectChats(project.id);
	};

	const loadProjects = async () => {
		loading = true;
		error = '';
		try {
			const result = await listWanglabProjects(localStorage.token);
			projects = result.items ?? [];
			const selected =
				projects.find((project) => project.id === selectedProjectId) ??
				projects.find((project) => !project.archived) ??
				projects[0];
			if (selected) {
				selectedProjectId = selected.id;
				await loadProjectChats(selected.id);
			} else {
				selectedProjectId = null;
				chats = [];
			}
		} catch (reason) {
			error = reason instanceof Error ? reason.message : String(reason);
		} finally {
			loading = false;
		}
	};

	const openForm = async (project?: WanglabProject) => {
		editingId = project?.id ?? null;
		name = project?.name ?? '';
		description = project?.description ?? '';
		showForm = true;
		await tick();
		nameInput?.focus();
	};

	const saveProject = async () => {
		const trimmedName = name.trim();
		if (!trimmedName) return;
		saving = true;
		try {
			if (editingId === null) {
				const created = await createWanglabProject(localStorage.token, {
					name: trimmedName,
					description: description.trim() || undefined
				});
				projects = [created, ...projects];
				selectProject(created);
				toast.success($i18n.t('Workspace created'));
			} else {
				const updated = await updateWanglabProject(localStorage.token, editingId, {
					name: trimmedName,
					description: description.trim() || undefined
				});
				projects = projects.map((project) => (project.id === updated.id ? updated : project));
				toast.success($i18n.t('Workspace updated'));
			}
			showForm = false;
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
			if (selectedProjectId === project.id) {
				const next = projects.find((item) => !item.archived) ?? projects[0];
				selectedProjectId = null;
				if (next) selectProject(next, false);
				else chats = [];
			}
			toast.success($i18n.t('Workspace deleted'));
		} catch (reason) {
			toast.error(reason instanceof Error ? reason.message : String(reason));
		}
	};

	onMount(() => {
		void loadProjects();
	});

	onDestroy(() => {
		chatRequest?.abort();
	});
</script>

<svelte:head>
	<title>{$i18n.t('Workspace')} • WanglabAI</title>
</svelte:head>

<Modal size="sm" bind:show={showForm} className="bg-white dark:bg-gray-900 rounded-2xl">
	<form class="p-5" on:submit|preventDefault={saveProject}>
		<div class="mb-5 flex items-center justify-between gap-4">
			<h2 class="text-lg font-medium text-gray-900 dark:text-gray-100">
				{editingId === null ? $i18n.t('Create workspace') : $i18n.t('Edit workspace')}
			</h2>
			<button
				type="button"
				class="flex size-8 items-center justify-center rounded-lg text-gray-500 hover:bg-gray-100 dark:hover:bg-gray-800"
				on:click={() => (showForm = false)}
				aria-label={$i18n.t('Close')}
			>
				<XMark className="size-4" />
			</button>
		</div>
		<label class="mb-4 block">
			<span class="mb-1.5 block text-xs font-medium text-gray-600 dark:text-gray-400"
				>{$i18n.t('Name')}</span
			>
			<input
				bind:this={nameInput}
				bind:value={name}
				maxlength="120"
				autocomplete="off"
				class="h-10 w-full rounded-lg border border-gray-200 bg-transparent px-3 text-sm outline-none focus:border-gray-400 dark:border-gray-700 dark:focus:border-gray-500"
			/>
		</label>
		<label class="block">
			<span class="mb-1.5 block text-xs font-medium text-gray-600 dark:text-gray-400"
				>{$i18n.t('Description')}</span
			>
			<textarea
				bind:value={description}
				maxlength="240"
				rows="3"
				class="w-full resize-none rounded-lg border border-gray-200 bg-transparent px-3 py-2 text-sm outline-none focus:border-gray-400 dark:border-gray-700 dark:focus:border-gray-500"
			></textarea>
		</label>
		<div class="mt-5 flex justify-end gap-2">
			<button
				type="button"
				class="h-9 rounded-lg px-3 text-sm hover:bg-gray-100 dark:hover:bg-gray-800"
				on:click={() => (showForm = false)}
				disabled={saving}>{$i18n.t('Cancel')}</button
			>
			<button
				type="submit"
				class="flex h-9 items-center gap-1.5 rounded-lg bg-gray-900 px-3 text-sm text-white hover:bg-gray-800 disabled:opacity-50 dark:bg-gray-100 dark:text-gray-900 dark:hover:bg-white"
				disabled={saving || !name.trim()}
			>
				{#if saving}<Spinner className="size-4" />{:else}<Check className="size-4" />{/if}
				{$i18n.t('Save')}
			</button>
		</div>
	</form>
</Modal>

<div class="flex h-full min-h-0 w-full min-w-0 flex-col" data-project-navigator>
	<header
		class="flex shrink-0 items-center justify-between gap-4 border-b border-gray-100 px-4 py-3 dark:border-gray-850 md:px-6"
	>
		<div class="min-w-0">
			<h1 class="truncate text-lg font-medium text-gray-900 dark:text-gray-100">
				{$i18n.t('Workspace')}
			</h1>
			<p class="truncate text-xs text-gray-500">
				{$i18n.t('Organize conversations, files, and terminal context in one private workspace.')}
			</p>
		</div>
		<button
			type="button"
			class="flex h-9 shrink-0 items-center gap-1.5 rounded-lg bg-gray-900 px-3 text-sm text-white hover:bg-gray-800 dark:bg-gray-100 dark:text-gray-900 dark:hover:bg-white"
			on:click={() => openForm()}
		>
			<Plus className="size-4" strokeWidth="2" />
			<span class="hidden sm:inline">{$i18n.t('New workspace')}</span>
		</button>
	</header>

	{#if loading}
		<div class="flex min-h-0 flex-1 items-center justify-center" role="status">
			<Spinner className="size-5" />
		</div>
	{:else if error}
		<div class="flex min-h-0 flex-1 flex-col items-center justify-center gap-3 px-6 text-center">
			<p class="max-w-lg text-sm text-red-600 dark:text-red-400">{error}</p>
			<button
				type="button"
				class="h-9 rounded-lg border border-gray-200 px-3 text-sm hover:bg-gray-50 dark:border-gray-700 dark:hover:bg-gray-800"
				on:click={loadProjects}>{$i18n.t('Retry')}</button
			>
		</div>
	{:else if projects.length === 0}
		<div class="flex min-h-0 flex-1 flex-col items-center justify-center px-6 pb-16 text-center">
			<FolderOpen className="mb-3 size-8 text-gray-400" />
			<h2 class="text-sm font-medium text-gray-900 dark:text-gray-100">
				{$i18n.t('No workspaces yet')}
			</h2>
			<p class="mt-1 max-w-sm text-xs leading-5 text-gray-500">
				{$i18n.t('Create a workspace to bind conversations and terminal files.')}
			</p>
			<button
				type="button"
				class="mt-4 flex h-9 items-center gap-1.5 rounded-lg bg-gray-900 px-3 text-sm text-white hover:bg-gray-800 dark:bg-gray-100 dark:text-gray-900"
				on:click={() => openForm()}
			>
				<Plus className="size-4" />{$i18n.t('Create workspace')}
			</button>
		</div>
	{:else}
		<div class="flex min-h-0 flex-1 overflow-hidden">
			<aside
				class="{detailOpen
					? 'hidden md:flex'
					: 'flex'} w-full min-w-0 shrink-0 flex-col border-r border-gray-100 dark:border-gray-850 md:w-[clamp(17rem,30vw,22rem)]"
				aria-label={$i18n.t('Workspace')}
			>
				<label class="relative m-3 flex h-9 shrink-0 items-center">
					<span class="sr-only">{$i18n.t('Search workspaces')}</span>
					<Search className="pointer-events-none absolute left-3 size-3.5 text-gray-400" />
					<input
						type="search"
						bind:value={query}
						placeholder={$i18n.t('Search workspaces')}
						class="h-full w-full rounded-lg bg-gray-100/70 pl-9 pr-8 text-sm outline-none placeholder:text-gray-400 focus:bg-gray-100 dark:bg-gray-850/70 dark:focus:bg-gray-850"
					/>
					{#if query}
						<button
							type="button"
							class="absolute right-2 flex size-6 items-center justify-center rounded-lg text-gray-400 hover:bg-black/5 dark:hover:bg-white/5"
							on:click={() => (query = '')}
							aria-label={$i18n.t('Clear search')}><XMark className="size-3.5" /></button
						>
					{/if}
				</label>

				<div class="min-h-0 flex-1 overflow-y-auto px-2 pb-3">
					<div class="px-2 pb-1 pt-1 text-[0.6875rem] font-medium uppercase text-gray-400">
						{$i18n.t('Active workspaces')} · {activeProjects.length}
					</div>
					{#each activeProjects as project (project.id)}
						<button
							type="button"
							class="group mb-0.5 flex min-h-12 w-full items-center gap-3 rounded-lg px-2.5 py-2 text-left transition {selectedProjectId ===
							project.id
								? 'bg-gray-100 dark:bg-gray-850'
								: 'hover:bg-gray-50 dark:hover:bg-gray-850/60'}"
							on:click={() => selectProject(project)}
							aria-current={selectedProjectId === project.id ? 'true' : undefined}
						>
							<span
								class="flex size-8 shrink-0 items-center justify-center rounded-lg bg-white text-gray-600 shadow-xs ring-1 ring-gray-100 dark:bg-gray-800 dark:text-gray-300 dark:ring-gray-700"
							>
								<FolderOpen className="size-4" />
							</span>
							<span class="min-w-0 flex-1">
								<strong class="block truncate text-sm font-medium text-gray-800 dark:text-gray-200"
									>{project.name}</strong
								>
								<small class="block truncate text-xs text-gray-400"
									>{project.description || project.slug}</small
								>
							</span>
							<ArrowRight className="size-3.5 shrink-0 text-gray-300 md:hidden" />
						</button>
					{/each}

					{#if activeProjects.length === 0 && archivedProjects.length === 0}
						<p class="px-3 py-8 text-center text-xs text-gray-400">
							{$i18n.t('No matching workspaces')}
						</p>
					{/if}

					{#if archivedProjects.length > 0}
						<div
							class="mt-4 border-t border-gray-100 px-2 pb-1 pt-3 text-[0.6875rem] font-medium uppercase text-gray-400 dark:border-gray-850"
						>
							{$i18n.t('Archived')} · {archivedProjects.length}
						</div>
						{#each archivedProjects as project (project.id)}
							<button
								type="button"
								class="mb-0.5 flex min-h-11 w-full items-center gap-3 rounded-lg px-2.5 py-2 text-left opacity-70 transition {selectedProjectId ===
								project.id
									? 'bg-gray-100 dark:bg-gray-850'
									: 'hover:bg-gray-50 dark:hover:bg-gray-850/60'}"
								on:click={() => selectProject(project)}
							>
								<ArchiveBox className="size-4 shrink-0 text-gray-400" />
								<span class="min-w-0 flex-1 truncate text-sm">{project.name}</span>
								<ArrowRight className="size-3.5 shrink-0 text-gray-300 md:hidden" />
							</button>
						{/each}
					{/if}
				</div>
			</aside>

			<main
				class="{detailOpen
					? 'flex'
					: 'hidden md:flex'} min-h-0 min-w-0 flex-1 flex-col overflow-y-auto"
			>
				{#if selectedProject}
					<div class="mx-auto w-full max-w-5xl px-4 py-4 md:px-8 md:py-7">
						<div class="mb-5 flex min-w-0 items-start gap-3">
							<button
								type="button"
								class="flex size-8 shrink-0 items-center justify-center rounded-lg hover:bg-gray-100 dark:hover:bg-gray-850 md:hidden"
								on:click={() => (detailOpen = false)}
								aria-label={$i18n.t('Back')}><ArrowLeft className="size-4" /></button
							>
							<span
								class="flex size-10 shrink-0 items-center justify-center rounded-lg bg-gray-100 text-gray-600 dark:bg-gray-850 dark:text-gray-300"
							>
								<FolderOpen className="size-5" />
							</span>
							<div class="min-w-0 flex-1">
								<h2 class="truncate text-xl font-medium text-gray-900 dark:text-gray-100">
									{selectedProject.name}
								</h2>
								<p class="mt-0.5 line-clamp-2 text-sm text-gray-500">
									{selectedProject.description || selectedProject.slug}
								</p>
							</div>
							<div class="flex shrink-0 items-center gap-0.5">
								<Tooltip content={$i18n.t('Edit workspace')}>
									<button
										type="button"
										class="flex size-8 items-center justify-center rounded-lg text-gray-500 hover:bg-gray-100 dark:hover:bg-gray-850"
										on:click={() => openForm(selectedProject)}
										aria-label={$i18n.t('Edit workspace')}><Pencil className="size-4" /></button
									>
								</Tooltip>
								<Tooltip
									content={selectedProject.archived
										? $i18n.t('Restore')
										: $i18n.t('Archive workspace')}
								>
									<button
										type="button"
										class="flex size-8 items-center justify-center rounded-lg text-gray-500 hover:bg-gray-100 dark:hover:bg-gray-850"
										on:click={() => toggleArchive(selectedProject)}
										aria-label={selectedProject.archived
											? $i18n.t('Restore')
											: $i18n.t('Archive workspace')}><ArchiveBox className="size-4" /></button
									>
								</Tooltip>
								<Tooltip content={$i18n.t('Delete workspace')}>
									<button
										type="button"
										class="flex size-8 items-center justify-center rounded-lg text-gray-400 hover:bg-red-50 hover:text-red-600 dark:hover:bg-red-950/30"
										on:click={() => removeProject(selectedProject)}
										aria-label={$i18n.t('Delete workspace')}
										><GarbageBin className="size-4" /></button
									>
								</Tooltip>
							</div>
						</div>

						<div
							class="mb-7 grid grid-cols-2 border-y border-gray-100 py-3 dark:border-gray-850 sm:grid-cols-3"
						>
							<div class="min-w-0 px-3 first:pl-0">
								<div class="text-[0.6875rem] text-gray-400">{$i18n.t('Conversations')}</div>
								<div class="mt-0.5 truncate text-sm font-medium">
									{chatsLoading ? '—' : chats.length}
								</div>
							</div>
							<div class="min-w-0 border-l border-gray-100 px-3 dark:border-gray-850">
								<div class="text-[0.6875rem] text-gray-400">{$i18n.t('Storage limit')}</div>
								<div class="mt-0.5 truncate text-sm font-medium">
									{formatBytes(selectedProject.quota_bytes)}
								</div>
							</div>
							<div
								class="col-span-2 mt-3 min-w-0 border-t border-gray-100 px-0 pt-3 dark:border-gray-850 sm:col-span-1 sm:mt-0 sm:border-l sm:border-t-0 sm:px-3 sm:pt-0"
							>
								<div class="text-[0.6875rem] text-gray-400">{$i18n.t('Updated')}</div>
								<div class="mt-0.5 truncate text-sm font-medium">
									{formatDate(selectedProject.updated_at)}
								</div>
							</div>
						</div>

						<section aria-labelledby="workspace-conversations-heading">
							<div class="mb-2 flex items-center justify-between gap-3 px-1">
								<h3 id="workspace-conversations-heading" class="text-sm font-medium">
									{$i18n.t('Conversations')}
								</h3>
								<span class="text-xs text-gray-400">{chats.length}</span>
							</div>

							{#if chatsLoading}
								<div class="flex h-28 items-center justify-center" role="status">
									<Spinner className="size-4" />
								</div>
							{:else if chatsError}
								<div class="flex h-28 flex-col items-center justify-center gap-2 text-center">
									<p class="text-xs text-red-600 dark:text-red-400">{chatsError}</p>
									<button
										type="button"
										class="rounded-lg px-2.5 py-1.5 text-xs hover:bg-gray-100 dark:hover:bg-gray-850"
										on:click={() => loadProjectChats(selectedProject.id)}>{$i18n.t('Retry')}</button
									>
								</div>
							{:else if chats.length === 0}
								<div class="flex h-36 flex-col items-center justify-center text-center">
									<ChatBubbleOval className="mb-2 size-5 text-gray-400" />
									<p class="text-sm text-gray-500">
										{$i18n.t('No conversations in this workspace')}
									</p>
								</div>
							{:else}
								<div class="divide-y divide-gray-100 dark:divide-gray-850">
									{#each chats as chat (chat.id)}
										<a
											href={`/c/${encodeURIComponent(chat.id)}`}
											class="group flex min-h-14 items-center gap-3 rounded-lg px-2 py-2 hover:bg-gray-50 dark:hover:bg-gray-850/60"
										>
											<span class="flex size-8 shrink-0 items-center justify-center text-gray-400">
												<ChatBubbleOval className="size-4" />
											</span>
											<span class="min-w-0 flex-1">
												<strong
													class="block truncate text-sm font-normal text-gray-800 dark:text-gray-200"
													>{chat.title || $i18n.t('New Chat')}</strong
												>
												<small class="block truncate text-xs text-gray-400"
													>{formatDate(chat.updated_at)}</small
												>
											</span>
											<ArrowRight
												className="size-3.5 shrink-0 text-gray-300 transition group-hover:translate-x-0.5 group-hover:text-gray-500"
											/>
										</a>
									{/each}
								</div>
							{/if}
						</section>
					</div>
				{:else}
					<div class="flex min-h-0 flex-1 flex-col items-center justify-center px-6 text-center">
						<FolderOpen className="mb-2 size-6 text-gray-400" />
						<p class="text-sm text-gray-500">{$i18n.t('Select a workspace')}</p>
					</div>
				{/if}
			</main>
		</div>
	{/if}
</div>
