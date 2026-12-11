<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext, onDestroy } from 'svelte';
	import { toast } from 'svelte-sonner';
	import { deleteNote, saveNote, type LibraryAnnotation, type LibraryNote } from '$lib/apis/library';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import FormattingButtons from '$lib/components/common/RichTextInput/FormattingButtons.svelte';
	import Plus from '$lib/components/icons/Plus.svelte';
	import Trash2 from '$lib/components/icons/GarbageBin.svelte';
	import Download from '$lib/components/icons/ArrowDownTray.svelte';

	export let paperId: string;
	export let paperTitle = '';
	export let initialNoteId: string | null = null;
	export let notes: LibraryNote[] = [];
	export let annotations: LibraryAnnotation[] = [];
	/** Quotes to append, e.g. from 添加到笔记; consumed and cleared here. */
	export let queue: { text: string; page: number }[] = [];
	export let dirty = false;
	/** Also called for the last save after the panel closes, when bindings no longer update. */
	export let onSaved: (note: LibraryNote) => void = () => {};
	const i18n = getContext<Writable<I18n>>('i18n');

	let selected: LibraryNote | null = notes.find((note) => note.id === initialNoteId) ?? notes[0] ?? null;
	let title = selected?.title ?? '';
	let content = selected?.content ?? '';
	let saved = { title, content };
	let editor = null;
	let editorKey = 0;
	let settling = true;
	let settleTimer: ReturnType<typeof setTimeout> | undefined;
	let saveTimer: ReturnType<typeof setTimeout> | undefined;
	let saving = false;
	let again = false;
	let confirmDelete = false;
	let deleting = false;

	$: dirty = title !== saved.title || content !== saved.content;
	$: if (queue.length) append(queue);
	$: settle(editorKey);

	function settle(_: number) {
		// The editor reports its own Markdown once after loading; that is not a user edit.
		settling = true; clearTimeout(settleTimer);
		settleTimer = setTimeout(() => settling = false, 400);
	}
	function changed(markdown: string) {
		if (markdown === content) return;
		content = markdown;
		if (settling && !dirty) saved = { ...saved, content: markdown };
		else schedule();
	}
	function schedule(delay = 1200) { clearTimeout(saveTimer); saveTimer = setTimeout(save, delay); }
	async function save() {
		clearTimeout(saveTimer);
		if (saving) { again = true; return false; }
		if (!dirty || (!selected && !title.trim() && !content.trim())) return true;
		saving = true;
		const snapshot = { title, content };
		try {
			const result = await saveNote(localStorage.token, paperId, { ...selected, title: snapshot.title.trim() || paperTitle, content: snapshot.content });
			selected = result; notes = [result, ...notes.filter((note) => note.id !== result.id)];
			saved = snapshot; onSaved(result);
			return title === snapshot.title && content === snapshot.content;
		} catch (reason) {
			toast.error($i18n.t(reason instanceof Error ? reason.message : String(reason)));
			return false;
		}
		finally { saving = false; if (again) { again = false; schedule(0); } }
	}
	async function choose(note: LibraryNote | null) {
		if (saving || deleting || (note && selected?.id === note.id)) return;
		if (dirty && !await save()) return;
		selected = note; title = note?.title ?? ''; content = note?.content ?? ''; saved = { title, content }; editorKey++;
	}
	function append(items: { text: string; page: number }[]) {
		queue = [];
		const quotes = items.map(({ text, page }) => {
			const label = $i18n.t('Reading page {{number}}', { number: page });
			return `> ${text.trim().replace(/\n+/g, '\n> ')}\n>\n> [${label}](/library/papers/${paperId}?page=${page})`;
		}).join('\n\n');
		content = content.trim() ? `${content.trimEnd()}\n\n${quotes}\n\n` : `${quotes}\n\n`;
		editorKey++; schedule(600);
	}
	async function remove() {
		if (!selected || deleting) return;
		deleting = true; clearTimeout(saveTimer);
		try {
			await deleteNote(localStorage.token, selected.id);
			notes = notes.filter((note) => note.id !== selected?.id);
			selected = notes[0] ?? null; title = selected?.title ?? ''; content = selected?.content ?? ''; saved = { title, content }; editorKey++;
		} catch (reason) { toast.error($i18n.t(reason instanceof Error ? reason.message : String(reason))); }
		finally { deleting = false; }
	}
	function exportNotes() {
		const quotes = annotations.map((item) => `> ${item.anchor.quote}\n\n${$i18n.t('Reading page {{number}}', { number: item.page_index + 1 })}\n${item.content}`);
		const text = `# ${title || paperTitle}\n\n${content}\n\n${quotes.join('\n\n')}`;
		const url = URL.createObjectURL(new Blob([text], { type: 'text/markdown;charset=utf-8' }));
		const link = document.createElement('a'); link.href = url; link.download = `${title || paperTitle || 'notes'}.md`; link.click();
		setTimeout(() => URL.revokeObjectURL(url), 1000);
	}
	onDestroy(() => { clearTimeout(settleTimer); if (dirty) void save(); else clearTimeout(saveTimer); });
</script>

<ConfirmDialog bind:show={confirmDelete} title={$i18n.t('Delete note')} message={$i18n.t('Delete this reading note?')} confirmLabel={$i18n.t('Delete')} onConfirm={remove} />

<div class="space-y-3 p-4">
	<div class="flex flex-wrap items-center gap-1">
		{#each notes as note (note.id)}<button class="h-7 max-w-40 truncate rounded-lg px-2.5 text-xs leading-7 hover:bg-gray-100 dark:hover:bg-gray-850 {selected?.id === note.id ? 'bg-gray-100 dark:bg-gray-850' : ''}" aria-pressed={selected?.id === note.id} on:click={() => choose(note)}>{note.title}</button>{/each}
		<Tooltip content={$i18n.t('New note')}><button class="note-action" aria-label={$i18n.t('New note')} on:click={() => choose(null)}><Plus className="w-[15px] h-[15px]" /></button></Tooltip>
		<span class="ml-auto flex items-center gap-1 text-xs text-gray-400" aria-live="polite">{#if saving}<Spinner className="size-3" />{:else if dirty}{$i18n.t('Unsaved')}{:else if selected}{$i18n.t('Saved')}{/if}</span>
	</div>
	<input class="w-full bg-transparent text-sm font-medium outline-none" bind:value={title} on:input={() => schedule()} maxlength="1000" aria-label={$i18n.t('Note title')} placeholder={$i18n.t('Note title')} />
	<div class="note-toolbar overflow-x-auto">{#if editor}<FormattingButtons {editor} />{/if}</div>
	{#await import('$lib/components/common/RichTextInput.svelte')}<div class="flex min-h-40 items-center justify-center"><Spinner className="size-4" /></div>
	{:then module}
		{#key editorKey}
			<svelte:component this={module.default} bind:editor value={content} showFormattingToolbar={false} onChange={(value) => { if (typeof value?.md === 'string') changed(value.md); }} documentId={`library-note:${paperId}:${selected?.id ?? 'new'}:${editorKey}`} className="input-prose min-h-40 text-sm" placeholder={$i18n.t('Write your reading notes')} />
		{/key}
	{/await}
	<div class="flex items-center gap-1">
		<button class="mr-auto inline-flex h-7 items-center rounded-lg bg-gray-900 px-3 text-xs text-white disabled:opacity-50 dark:bg-white dark:text-gray-900" disabled={saving || deleting || !dirty} on:click={save}>{$i18n.t('Save')}</button>
		{#if selected}<Tooltip content={$i18n.t('Delete note')}><button class="note-action text-gray-500" disabled={saving || deleting} aria-label={$i18n.t('Delete note')} on:click={() => confirmDelete = true}><Trash2 className="w-[15px] h-[15px]" /></button></Tooltip>{/if}
		<Tooltip content={$i18n.t('Export notes')}><button class="note-action" aria-label={$i18n.t('Export notes')} on:click={exportNotes}><Download className="w-[15px] h-[15px]" /></button></Tooltip>
	</div>
</div>

<style>
	.note-action { display: flex; align-items: center; justify-content: center; width: 28px; height: 28px; padding: 0; border-radius: 8px; }
	.note-action:hover:not(:disabled) { background: rgb(128 128 128 / .12); }
	.note-action:disabled { opacity: .4; }
	.note-toolbar :global(> div) { box-shadow: none; border-radius: 10px; }
</style>
