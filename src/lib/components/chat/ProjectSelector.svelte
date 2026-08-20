<script lang="ts">
	import { onMount, getContext } from 'svelte';
	import { listWanglabProjects, type WanglabProject } from '$lib/apis/projects';
	import { selectedProject } from '$lib/stores';
	import FolderOpen from '$lib/components/icons/FolderOpen.svelte';
	import Settings from '$lib/components/icons/Settings.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';

	const i18n = getContext('i18n');
	export let disabled = false;
	let projects: WanglabProject[] = [];
	let loading = true;

	const load = async () => {
		try {
			projects = (await listWanglabProjects(localStorage.token)).items.filter(
				(project) => !project.archived
			);
			const saved = Number(localStorage.getItem('wanglab.selectedProjectId'));
			const current = projects.find((project) => project.id === saved);
			if (current && !$selectedProject) selectedProject.set(current);
		} catch {
			projects = [];
		} finally {
			loading = false;
		}
	};

	const select = (event: Event) => {
		const id = Number((event.currentTarget as HTMLSelectElement).value);
		const project = projects.find((item) => item.id === id) ?? null;
		selectedProject.set(project);
		if (project) localStorage.setItem('wanglab.selectedProjectId', String(project.id));
		else localStorage.removeItem('wanglab.selectedProjectId');
	};

	onMount(() => {
		void load();
	});
</script>

<div
	class="no-drag flex h-9 min-w-0 max-w-[15rem] items-center gap-1 rounded-lg border border-gray-200/80 bg-white/90 px-1.5 dark:border-gray-700/80 dark:bg-gray-900/90"
	aria-busy={loading}
>
	<FolderOpen className="size-4 shrink-0 text-gray-500 dark:text-gray-400" />
	<select
		class="min-w-0 flex-1 bg-transparent py-0.5 text-xs font-medium text-gray-700 outline-none dark:text-gray-200"
		value={$selectedProject?.id ?? ''}
		on:change={select}
		disabled={disabled || loading}
		aria-label={$i18n.t('Workspace')}
		title={disabled
			? $i18n.t('Workspace is locked for this conversation')
			: $i18n.t('Select workspace')}
	>
		<option value="">{$i18n.t('Conversation workspace')}</option>
		{#each projects as project (project.id)}
			<option value={project.id}>{project.name}</option>
		{/each}
	</select>
	<Tooltip content={$i18n.t('Manage workspaces')}>
		<a
			class="flex size-7 shrink-0 items-center justify-center rounded-md text-gray-500 transition hover:bg-gray-100 hover:text-gray-900 dark:text-gray-400 dark:hover:bg-gray-800 dark:hover:text-gray-100"
			href="/projects"
			on:click|stopPropagation
			aria-label={$i18n.t('Manage workspaces')}
		>
			<Settings className="size-4" />
		</a>
	</Tooltip>
</div>
