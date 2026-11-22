<script lang="ts">
	import { getContext, onMount, onDestroy } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { goto } from '$app/navigation';
	import { toast } from 'svelte-sonner';
	import { Undo2, ExternalLink } from 'lucide-svelte';
	import { sharedReadingNotes, sharedNoteContent, withdrawReadingNote, openGroupShare } from '$lib/apis/library';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	const i18n = getContext<Writable<I18n>>('i18n');
	export let shareId: string;
	export let group: string;
	export let onWithdraw: (counts: { notes: number; annotations: number; updated_at: number }) => void;
	let result: Awaited<ReturnType<typeof sharedReadingNotes>>;
	let error = '', active = '', removing = '', confirm = false, opening = false, disposed = false;
	let content: Promise<{ content: string }>;
	const message = (reason: unknown) => $i18n.t(reason instanceof Error ? reason.message : String(reason));
	onMount(async () => {
		try { result = await sharedReadingNotes(localStorage.token, shareId); }
		catch (reason) { error = message(reason); }
	});
	onDestroy(() => disposed = true);
	async function open(page?: number) {
		if (opening) return;
		opening = true;
		try {
			const paper = await openGroupShare(localStorage.token, shareId);
			if (disposed) return;
			const params = new URLSearchParams({ group, share: shareId, from: `/library/notes?group=${encodeURIComponent(group)}` });
			if (page) params.set('page', String(page));
			await goto(`/library/papers/${encodeURIComponent(paper.id)}?${params}`);
		} catch (reason) { toast.error(message(reason)); }
		finally { opening = false; }
	}
	async function withdraw() {
		const id = removing;
		try {
			const updated = await withdrawReadingNote(localStorage.token, shareId, id);
			if (disposed) return;
			result = updated;
			if (active === id) active = '';
			onWithdraw({ notes: updated.notes.length, annotations: updated.annotations.length, updated_at: updated.updated_at });
		}
		catch (reason) { toast.error(message(reason)); }
	}
</script>
<div class="mt-2 border-l border-gray-200 px-3 dark:border-gray-700">
	{#if error}<p role="alert" class="text-red-600">{error}</p>
	{:else if !result}<Spinner className="size-4" />
	{:else}
		<button class="my-1 inline-flex items-center gap-1 text-xs text-gray-500 hover:underline" disabled={opening} on:click={() => open()}><ExternalLink class="size-3" />{$i18n.t('Open paper')}</button>
		{#each result.notes as note (note.id)}
			<div class="flex items-center gap-2 py-1">
				<button class="min-w-0 flex-1 text-left" aria-expanded={active === note.id} on:click={() => {
					active = active === note.id ? '' : note.id;
					if (active) content = sharedNoteContent(localStorage.token, shareId, note.id);
				}}><span class="break-words">{note.title || $i18n.t('Notes')}</span><span class="ml-2 text-xs text-gray-500">{note.author}{#if note.older_version} · {$i18n.t('Previous version')}{/if}</span></button>
				{#if note.can_withdraw}<Tooltip content={$i18n.t('Withdraw note')}><button aria-label={$i18n.t('Withdraw note')} class="rounded-md p-1.5 hover:bg-gray-100 dark:hover:bg-gray-850" on:click={() => { removing = note.id; confirm = true; }}><Undo2 class="size-4" /></button></Tooltip>{/if}
			</div>
			{#if active === note.id}
				{#await content}<Spinner className="size-4" />
				{:then body}{#await import('$lib/components/chat/Messages/Markdown.svelte') then renderer}
					<div class="prose prose-sm max-w-none overflow-x-auto dark:prose-invert"><svelte:component this={renderer.default} id={note.id} content={body.content} editCodeBlock={false} /></div>
				{/await}
				{:catch reason}<p class="text-red-600" role="alert">{message(reason)}</p>{/await}
			{/if}
		{/each}
		{#each result.annotations as row}
			<button class="my-1 block w-full break-words text-left hover:underline" disabled={opening} on:click={() => open(row.page)}>
				<span class="text-xs text-gray-500">{$i18n.t('Reading page {{number}}', { number: row.page })}</span>
				{#if row.quote}<blockquote class="line-clamp-3 border-l-2 border-gray-200 pl-2 dark:border-gray-700">{row.quote}</blockquote>{/if}
				{#if row.content}<span>{row.content}</span>{/if}
			</button>
		{/each}
	{/if}
</div>
<ConfirmDialog bind:show={confirm} title={$i18n.t('Withdraw note')} message={$i18n.t('Withdraw this note from the group?')} onConfirm={withdraw} />
