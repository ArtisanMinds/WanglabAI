<script lang="ts">
	import { getContext, onMount } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { toast } from 'svelte-sonner';
	import { noteShareTargets, publishReadingNote, type PersonalNoteRow } from '$lib/apis/library';
	import Modal from '$lib/components/common/Modal.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	const i18n = getContext<Writable<I18n>>('i18n');
	export let note: PersonalNoteRow;
	export let show = true;
	let targets: Awaited<ReturnType<typeof noteShareTargets>>['items'] = [];
	let target = '';
	let loading = true;
	let busy = false;
	let error = '';
	onMount(async () => {
		try {
			targets = (await noteShareTargets(localStorage.token, note.id)).items;
			target = targets[0]?.id ?? '';
		} catch (reason) { error = reason instanceof Error ? reason.message : String(reason); }
		finally { loading = false; }
	});
	async function publish() {
		if (!target || busy) return;
		busy = true;
		try {
			await publishReadingNote(localStorage.token, target, note);
			toast.success($i18n.t('Note shared')); show = false;
		} catch (reason) { error = reason instanceof Error ? reason.message : String(reason); }
		finally { busy = false; }
	}
</script>

<Modal bind:show size="sm"><div class="space-y-3 p-5 text-sm">
	<h2 class="font-medium">{$i18n.t('Share note')}</h2>
	<p class="truncate text-gray-500">{note.title || note.paper_title}</p>
	{#if loading}<Spinner className="size-4" />
	{:else if targets.length}
		<select bind:value={target} aria-label={$i18n.t('Research groups')} class="w-full rounded-lg border border-gray-200 bg-transparent p-2 dark:border-gray-700">
			{#each targets as row (row.id)}<option value={row.id}>{row.group_name} · {row.title} · {new Date(row.created_at * 1000).toLocaleDateString($i18n.language)}</option>{/each}
		</select>
	{:else if !error}<p>{$i18n.t('Share this paper with a research group first.')}</p>{/if}
	{#if error}<p role="alert" class="text-red-600">{$i18n.t(error)}</p>{/if}
	<div class="flex justify-end gap-2">
		<button class="rounded-lg px-3 py-1.5 hover:bg-gray-100 dark:hover:bg-gray-800" on:click={() => show = false}>{$i18n.t('Cancel')}</button>
		<button class="rounded-lg bg-gray-900 px-3 py-1.5 text-white disabled:opacity-40 dark:bg-white dark:text-gray-900" disabled={busy || !target} on:click={publish}>{$i18n.t('Share')}</button>
	</div>
</div></Modal>
