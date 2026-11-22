<script lang="ts">
	import { getContext, onMount } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { X } from 'lucide-svelte';
	import * as api from '$lib/apis/library/writing';
	import Modal from '$lib/components/common/Modal.svelte';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import LibraryWritingProjectList from './LibraryWritingProjectList.svelte';

	export let group: string;
	export let show: boolean;
	export let onChange: (restored: boolean) => void;
	const i18n = getContext<Writable<I18n>>('i18n');
	let rows: api.TrashedProject[] = [];
	let pendingDelete: api.ProjectRow | undefined;
	let confirmDelete = false;
	let busy = false;
	let error = '';

	async function run(action: () => Promise<void>) {
		busy = true;
		error = '';
		try { await action(); }
		catch (reason) { error = api.writingErrorMessage(reason, $i18n); }
		finally { busy = false; }
	}
	onMount(() => void run(async () => { rows = (await api.trashedProjects(localStorage.token, group)).items; }));

	async function change(project: api.ProjectRow, restore: boolean) {
		if (restore) await api.restoreProject(localStorage.token, project.id);
		else await api.permanentlyDeleteProject(localStorage.token, project.id);
		rows = rows.filter((row) => row.id !== project.id);
		onChange(restore);
	}
	function manage(project: api.ProjectRow, action: string) {
		if (action === 'restore') void run(() => change(project, true));
		else {
			pendingDelete = project;
			confirmDelete = true;
		}
	}
</script>

<Modal bind:show size="lg">
	<div class="flex max-h-[75dvh] min-h-0 flex-col gap-3 p-5 text-sm">
		<div class="flex shrink-0 items-center justify-between gap-3">
			<h2 class="text-base font-medium">{$i18n.t('Trash')}</h2>
			{#if busy}<Spinner className="ml-auto size-4" />{/if}
			<button type="button" class="rounded-lg p-1 hover:bg-gray-100 dark:hover:bg-gray-850" aria-label={$i18n.t('Close')} on:click={() => show = false}><X size={16} /></button>
		</div>
		{#if error}<p role="alert" class="text-red-700 dark:text-red-300">{error}</p>{/if}
		{#if rows.length}
			<div class="min-h-0 overflow-auto"><LibraryWritingProjectList {rows} {busy} userId={undefined} {manage} trash /></div>
		{:else if !busy && !error}
			<p class="py-3 text-gray-500">{$i18n.t('Trash is empty')}</p>
		{/if}
	</div>
</Modal>
<ConfirmDialog bind:show={confirmDelete} title={$i18n.t('Delete permanently')}
	message={$i18n.t('Permanently delete {{name}}?', { name: pendingDelete?.title ?? '' })}
	confirmLabel={$i18n.t('Delete permanently')} onConfirm={() => pendingDelete && run(() => change(pendingDelete!, false))} />
