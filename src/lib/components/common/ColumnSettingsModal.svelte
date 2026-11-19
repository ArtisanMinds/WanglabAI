<script lang="ts">
	import { createEventDispatcher, getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import Sortable from 'sortablejs';
	import Modal from './Modal.svelte';
	import Checkbox from './Checkbox.svelte';

	export let show = false;
	export let columns: Array<{ id: string; title: string }> = [];
	export let settings: Array<{ id: string; visible: boolean }> = [];
	export let defaults: Array<{ id: string; visible: boolean }> = [];
	export let minimumVisible = 1;
	export let fallbackColumn = '';
	const i18n = getContext<Writable<I18n>>('i18n');
	const dispatch = createEventDispatcher<{ apply: { settings: typeof settings; reset: boolean } }>();
	let draft: typeof settings = [];
	let opened = false;
	let reset = false;
	$: if (show && !opened) { draft = settings.map((column) => ({ ...column })); reset = false; opened = true; }
	$: if (!show) opened = false;
	$: all = draft.every((column) => column.visible);
	$: some = !all && draft.some((column) => column.visible);
	function toggle(id: string) {
		const next = draft.map((column) => column.id === id ? { ...column, visible: !column.visible } : column);
		if (next.filter((column) => column.visible).length >= minimumVisible) draft = next;
	}
	function selectAll(checked: boolean) {
		draft = columns.map((column, index) => ({ id: column.id, visible: checked || (minimumVisible > 0 && (fallbackColumn ? column.id === fallbackColumn : index === 0)) }));
	}
	function cleanupDrag() { document.body.style.cursor = ''; document.body.style.userSelect = ''; document.documentElement.style.cursor = ''; }
	function sortable(node: HTMLElement) {
		const instance = new Sortable(node, {
			animation: 150, handle: '.column-item-handle', sort: true, forceFallback: true,
			fallbackOnBody: true, fallbackTolerance: 4, ghostClass: 'column-item-ghost', chosenClass: 'column-item-chosen', dragClass: 'column-item-drag',
			onStart: () => { document.body.style.cursor = 'grabbing'; document.body.style.userSelect = 'none'; document.documentElement.style.cursor = 'grabbing'; },
			onEnd: ({ oldIndex, newIndex, item }) => {
				cleanupDrag();
				if (oldIndex == null || newIndex == null || oldIndex === newIndex) return;
				// Restore the DOM before updating state so Svelte owns the final order.
				const parent = item.parentNode;
				if (parent) { parent.removeChild(item); parent.insertBefore(item, parent.children[oldIndex] ?? null); }
				const next = [...draft], [moved] = next.splice(oldIndex, 1); next.splice(newIndex, 0, moved); draft = next;
			}
		});
		return { destroy: () => { instance.destroy(); cleanupDrag(); } };
	}
	function apply() { dispatch('apply', { settings: draft.map((column) => ({ ...column })), reset }); show = false; }
</script>

<Modal size="sm" bind:show>
	<div class="px-5 pb-4 pt-4 dark:text-gray-200">
		<div class="flex items-center justify-between"><div class="text-lg font-medium">{$i18n.t('Column Settings')}</div><button type="button" class="text-gray-500 hover:text-gray-800 dark:hover:text-gray-100" aria-label={$i18n.t('Close')} on:click={() => show = false}>X</button></div>
		<div class="mt-4 flex items-center justify-between gap-2 text-sm">
			<label class="flex select-none items-center gap-2"><Checkbox state={all ? 'checked' : 'unchecked'} indeterminate={some} ariaLabel={$i18n.t('Select all')} on:change={(event) => selectAll(event.detail === 'checked')} /><span>{$i18n.t('Select all')}</span></label>
			<button type="button" class="rounded-full bg-gray-100 px-3 py-1.5 text-sm transition hover:bg-gray-200 dark:bg-gray-850 dark:hover:bg-gray-800" on:click={() => { draft = defaults.map((column) => ({ ...column })); reset = true; }}>{$i18n.t('Reset')}</button>
		</div>
		<div class="mt-3 space-y-1" use:sortable>
			{#each draft as column (column.id)}
				<div class="flex items-center justify-between gap-3 rounded-xl px-2.5 py-2 text-sm hover:bg-gray-50 dark:hover:bg-gray-850">
					<div class="flex min-w-0 items-center gap-2"><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20" fill="currentColor" class="column-item-handle size-4 shrink-0 cursor-move"><path fill-rule="evenodd" d="M2 4.75A.75.75 0 0 1 2.75 4h14.5a.75.75 0 0 1 0 1.5H2.75A.75.75 0 0 1 2 4.75ZM2 10a.75.75 0 0 1 .75-.75h14.5a.75.75 0 0 1 0 1.5H2.75A.75.75 0 0 1 2 10Zm0 5.25a.75.75 0 0 1 .75-.75h14.5a.75.75 0 0 1 0 1.5H2.75a.75.75 0 0 1-.75-.75Z" clip-rule="evenodd" /></svg><div class="truncate">{$i18n.t(columns.find((item) => item.id === column.id)?.title ?? column.id)}</div></div>
					<Checkbox state={column.visible ? 'checked' : 'unchecked'} ariaLabel={$i18n.t(columns.find((item) => item.id === column.id)?.title ?? column.id)} on:change={() => toggle(column.id)} />
				</div>
			{/each}
		</div>
		<div class="mt-4 flex justify-end gap-2"><button type="button" class="rounded-full bg-gray-100 px-3 py-1.5 text-sm transition hover:bg-gray-200 dark:bg-gray-850 dark:hover:bg-gray-800" on:click={() => show = false}>{$i18n.t('Cancel')}</button><button type="button" class="rounded-full bg-black px-3 py-1.5 text-sm text-white transition hover:bg-black/90 dark:bg-white dark:text-black dark:hover:bg-white/90" on:click={apply}>{$i18n.t('Apply')}</button></div>
	</div>
</Modal>
