<script lang="ts">
	import { getContext, onMount, tick } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import Sortable from 'sortablejs';

	type Facet = { name: string; count: number };
	export let options: Facet[];
	export let selected: string[];
	export let storageKey: string;
	export let rowClass: string;
	export let activeClass: string;
	export let onChange: (next: string[]) => void;

	const i18n = getContext<Writable<I18n>>('i18n');
	const limit = 12;
	let mounted = false;
	let showAll = false;
	let savedOrder: string[] = [];
	let announcement = '';
	let list: HTMLDivElement;

	onMount(() => { mounted = true; });
	$: if (mounted) savedOrder = readOrder(storageKey);
	$: names = new Set(options.map(tag => tag.name));
	$: order = [...new Set([...savedOrder, ...names, ...selected])];
	$: available = order.filter(name => names.has(name));
	$: shown = [...available.filter((name, index) => showAll || index < limit || selected.includes(name)),
		...selected.filter(name => !names.has(name))];

	function readOrder(key: string): string[] {
		if (!key) return [];
		try {
			const value = JSON.parse(localStorage.getItem(key) ?? '[]');
			return Array.isArray(value) ? value.filter(item => typeof item === 'string') : [];
		} catch (error) {
			if (error instanceof SyntaxError) return [];
			throw error;
		}
	}

	function reorder(from: number, to: number) {
		if (from === to || !available.includes(shown[from]) || !available.includes(shown[to])) return;
		const rearranged = [...shown];
		const [moved] = rearranged.splice(from, 1);
		rearranged.splice(to, 0, moved);
		const visibleNames = new Set(shown.filter(name => names.has(name)));
		let index = 0;
		savedOrder = order.map(name => visibleNames.has(name) ? rearranged[index++] : name);
		if (storageKey) localStorage.setItem(storageKey, JSON.stringify(savedOrder));
		announcement = $i18n.t('{{tag}} moved to position {{position}}', { tag: moved, position: to + 1 });
	}

	function sortable(node: HTMLDivElement) {
		const instance = new Sortable(node, {
			animation: 150, delay: 250, touchStartThreshold: 7, fallbackTolerance: 4,
			forceFallback: true, fallbackOnBody: true, draggable: '[data-sortable-tag]',
			ghostClass: 'library-tag-ghost', chosenClass: 'library-tag-chosen',
			onEnd: ({ oldDraggableIndex, newDraggableIndex, item, oldIndex }) => {
				if (oldIndex == null || oldDraggableIndex == null || newDraggableIndex == null || oldDraggableIndex === newDraggableIndex) return;
				// Restore the DOM before updating state so Svelte owns the final order.
				item.remove();
				node.insertBefore(item, node.children[oldIndex] ?? null);
				reorder(oldDraggableIndex, newDraggableIndex);
			},
		});
		return { destroy: () => instance.destroy() };
	}

	async function moveByKey(event: KeyboardEvent, name: string, index: number) {
		if (!event.altKey || !['ArrowUp', 'ArrowDown'].includes(event.key)) return;
		event.preventDefault();
		reorder(index, index + (event.key === 'ArrowUp' ? -1 : 1));
		await tick();
		Array.from(list.querySelectorAll<HTMLButtonElement>('[data-sortable-tag]')).find(button => button.dataset.sortableTag === name)?.focus();
	}
</script>

<div bind:this={list} use:sortable class="library-sortable-tags">
	{#each shown as name, index (name)}
		{@const active = selected.includes(name)}
		<button type="button" class="{rowClass} select-none {active ? activeClass : ''}" aria-pressed={active} title={name}
			data-sortable-tag={names.has(name) ? name : undefined} aria-keyshortcuts={names.has(name) ? 'Alt+ArrowUp Alt+ArrowDown' : undefined}
			on:keydown={(event) => moveByKey(event, name, index)}
			on:click={() => onChange(active ? selected.filter(item => item !== name) : [...selected, name])}>
			<span class="mx-[3.5px] size-2 shrink-0 rounded-full {active ? 'bg-blue-500' : 'border border-gray-300 dark:border-gray-600'}"></span>
			<span class="truncate">{name}</span>
		</button>
	{/each}
</div>
{#if options.length > limit}
	<button type="button" class="flex h-7 w-full items-center pl-[22px] text-left text-xs text-gray-400 hover:text-gray-600 dark:hover:text-gray-300" on:click={() => showAll = !showAll}>{$i18n.t(showAll ? 'Show less' : 'More')}</button>
{/if}
<span class="sr-only" role="status">{announcement}</span>

<style>
	.library-sortable-tags :global(.library-tag-ghost) { opacity: 0.35; }
	:global(.library-tag-chosen) { cursor: grabbing; }
</style>
