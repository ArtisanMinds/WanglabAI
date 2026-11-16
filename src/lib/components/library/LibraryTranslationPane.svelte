<script lang="ts">
	import { getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { ChevronLeft, ChevronRight, Pencil, Check, X, Languages, FileSearch } from 'lucide-svelte';
	import { toast } from 'svelte-sonner';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import { updateTranslationArtifact, type LibraryArtifact, type LibraryBlock } from '$lib/apis/library';
	export let paperId: string;
	export let page = 1;
	export let pageCount = 1;
	export let blocks: LibraryBlock[] = [];
	export let translations: LibraryArtifact[] = [];
	export let loading = false;
	export let busy = false;
	export let dirty = false;
	export let onPageChange: (page: number) => void;
	export let onTranslate: () => void;
	export let onSaved: (artifact: LibraryArtifact) => void;
	export let onShowOriginal: (block: LibraryBlock) => void;
	const i18n = getContext<Writable<I18n>>('i18n');
	let editor: LibraryArtifact | null = null;
	let draft = '';
	let saving = false;
	let saveError = '';
	$: dirty = !!editor && (saving || draft !== (editor.data.translation ?? ''));
	$: translationByBlock = translations.reduce((items, artifact) => {
		if (!items.has(artifact.data.block_id)) items.set(artifact.data.block_id, artifact);
		return items;
	}, new Map<string, LibraryArtifact>());
	$: editorOnPage = !!editor && editor.data.page_index === page - 1 && blocks.some((block) => block.id === editor?.data.block_id);
	function beginEdit(artifact: LibraryArtifact) {
		if (saving || (dirty && !window.confirm($i18n.t('Discard unsaved translation?')))) return;
		editor = artifact; draft = artifact.data.translation ?? ''; saveError = '';
	}
	function cancelEdit() {
		if (saving) return;
		if (dirty && !window.confirm($i18n.t('Discard unsaved translation?'))) return;
		editor = null; saveError = '';
	}
	async function save() {
		if (!editor || saving || !draft.trim()) return;
		saving = true; saveError = '';
		try {
			const saved = await updateTranslationArtifact(localStorage.token, paperId, editor, draft);
			onSaved(saved); editor = null; toast.success($i18n.t('Saved'));
		} catch (reason) { saveError = $i18n.t(reason instanceof Error ? reason.message : String(reason)); }
		finally { saving = false; }
	}
</script>

<div class="translation-pane flex h-full min-h-0 flex-col" aria-label={$i18n.t('Translation')}>
	<div class="flex h-9 shrink-0 items-center gap-2 border-b border-gray-100 px-4 py-1 dark:border-gray-850">
		<Languages size={14} class="text-gray-400" /><span class="text-xs font-medium">{$i18n.t('Translation')}</span>
		<div class="ml-auto flex items-center gap-1 text-xs text-gray-500">
			<Tooltip content={$i18n.t('Previous page')}><button class="pane-action" disabled={page <= 1} aria-label={$i18n.t('Previous page')} on:click={() => onPageChange(page - 1)}><ChevronLeft size={16} /></button></Tooltip>
			<span class="min-w-14 text-center tabular-nums">{page} / {pageCount}</span>
			<Tooltip content={$i18n.t('Next page')}><button class="pane-action" disabled={page >= pageCount} aria-label={$i18n.t('Next page')} on:click={() => onPageChange(page + 1)}><ChevronRight size={16} /></button></Tooltip>
		</div>
	</div>
	<div class="min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 py-5 sm:px-6">
		{#if editor && !editorOnPage}
			<div class="mb-4 flex flex-wrap items-center gap-2 rounded-xl bg-gray-50 p-3 text-xs dark:bg-gray-850">
				<span class="mr-auto">{$i18n.t('Editing translation')} · {$i18n.t('Reading page {{number}}', { number: (editor.data.page_index ?? 0) + 1 })}</span>
				<button class="pane-action underline underline-offset-2" on:click={() => onPageChange((editor?.data.page_index ?? 0) + 1)}>{$i18n.t('Return to edit')}</button>
				<button class="pane-action" disabled={saving} on:click={cancelEdit}>{$i18n.t('Cancel')}</button>
			</div>
		{/if}
		{#if loading}<div class="flex justify-center py-8" role="status" aria-label={$i18n.t('Loading')}><Spinner className="size-5" /></div>
		{:else}
			{#each blocks as block (block.id)}
				{@const translated = translationByBlock.get(block.id)}
				<section class="translation-block relative mb-5 text-sm leading-7">
					{#if translated && editor?.id === translated.id}
						<form class="rounded-xl border border-gray-200 bg-white p-3 dark:border-gray-700 dark:bg-gray-900" on:submit|preventDefault={save}>
							<label for={`translation-${translated.id}`} class="mb-2 block text-xs font-medium text-gray-500">{$i18n.t('Edit translation')}</label>
							<textarea id={`translation-${translated.id}`} bind:value={draft} disabled={saving} rows={Math.min(22, Math.max(6, draft.split('\n').length + 2))} class="min-h-40 w-full resize-y bg-transparent text-sm leading-7 outline-none" aria-label={$i18n.t('Translation text')}></textarea>
							{#if saveError}<p class="mb-2 text-xs text-red-500" role="alert">{saveError}</p>{/if}
							<div class="flex items-center justify-end gap-2 border-t border-gray-100 pt-2 dark:border-gray-850">
								<button type="button" class="pane-action gap-1 px-2 text-xs" disabled={saving} on:click={cancelEdit}><X size={14} />{$i18n.t('Cancel')}</button>
								<button type="submit" class="pane-action pane-save gap-1 bg-gray-900 px-3 text-xs text-white dark:bg-white dark:text-gray-900" disabled={saving || !draft.trim()}>{#if saving}<Spinner className="size-3" />{:else}<Check size={14} />{/if}{$i18n.t('Save')}</button>
							</div>
						</form>
					{:else if translated}
						<div class="translation-actions absolute right-0 top-0 z-10 flex items-center gap-1 rounded-lg bg-white/95 text-xs text-gray-500 dark:bg-gray-900/95">
							{#if block.bbox}<Tooltip content={$i18n.t('Show original passage')}><button class="pane-action edit-action" aria-label={$i18n.t('Show original passage')} on:click={() => onShowOriginal(block)}><FileSearch size={13} /></button></Tooltip>{/if}
							<Tooltip content={$i18n.t(translated.data.manually_edited ? 'Edit saved translation' : 'Edit translation')}><button class="pane-action edit-action" aria-label={$i18n.t('Edit translation')} disabled={saving} on:click={() => beginEdit(translated)}><Pencil size={13} /></button></Tooltip>
						</div>
						<div class="translation-content min-w-0">
							{#await import('$lib/components/chat/Messages/Markdown.svelte')}<p class="whitespace-pre-wrap">{translated.data.translation ?? ''}</p>{:then module}<svelte:component this={module.default} content={translated.data.translation ?? ''} preview={true} />{/await}
						</div>
					{:else}<p class="py-1 text-sm text-gray-400">{$i18n.t('Not translated yet')}</p>{/if}
				</section>
			{:else}<p class="py-8 text-center text-sm text-gray-500">{$i18n.t('Text becomes available after PDF processing')}</p>{/each}
			{#if blocks.some((block) => !translationByBlock.has(block.id)) || !blocks.length}
				<div class="flex justify-center py-4"><button class="pane-action gap-2 bg-gray-100 px-4 text-xs dark:bg-gray-850" disabled={busy} on:click={onTranslate}><Languages size={14} />{$i18n.t('Translate this page')}</button></div>
			{/if}
		{/if}
	</div>
</div>

<style>
	.pane-action { display: inline-flex; align-items: center; justify-content: center; min-height: 28px; padding: 5px; border-radius: 7px; transition: background-color .15s, opacity .15s; }
	.pane-action:hover:not(:disabled) { background-color: rgb(128 128 128 / .16); }
	.pane-action:active:not(:disabled) { background-color: rgb(128 128 128 / .24); }
	.pane-action:focus-visible { outline: 2px solid #6b7280; outline-offset: 2px; }
	.pane-action:disabled { opacity: .4; cursor: not-allowed; }
	.pane-save:hover:not(:disabled) { background: #374151; }
	.pane-save:active:not(:disabled) { background: #4b5563; }
	:global(.dark) .pane-save:hover:not(:disabled) { background: #e5e7eb; }
	:global(.dark) .pane-save:active:not(:disabled) { background: #d1d5db; }
	.translation-pane :global(table) { display: block; max-width: 100%; overflow-x: auto; }
	.translation-content { overflow-wrap: anywhere; }
	.translation-content::before { content: ''; float: right; width: 58px; height: 30px; }
	@media (hover: hover) { .translation-actions { opacity: .6; } .translation-block:hover .translation-actions, .translation-block:focus-within .translation-actions { opacity: 1; } }
</style>
