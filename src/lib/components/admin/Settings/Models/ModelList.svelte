<script lang="ts">
	import Sortable from 'sortablejs';

	import { getContext, onDestroy, onMount, tick } from 'svelte';
	const i18n = getContext('i18n');

	import { models } from '$lib/stores';
	import EllipsisVertical from '$lib/components/icons/EllipsisVertical.svelte';

	export let modelIds = [];

	let sortable = null;
	let modelListElement: HTMLElement | null = null;

	const cleanupDraggingState = () => {
		document.body.style.cursor = '';
		document.body.style.userSelect = '';
		document.documentElement.style.cursor = '';
	};

	const syncModelIdsFromDom = () => {
		if (!modelListElement) {
			return;
		}

		const nextModelIds = Array.from(modelListElement.children)
			.map((child) => child.getAttribute('data-model-id') ?? '')
			.filter((id) => id !== '');

		if (
			nextModelIds.length === modelIds.length &&
			nextModelIds.every((id, index) => id === modelIds[index])
		) {
			return;
		}

		modelIds = nextModelIds;
	};

	const destroySortable = () => {
		if (sortable) {
			sortable.destroy();
			sortable = null;
		}
		cleanupDraggingState();
	};

	const initSortable = () => {
		destroySortable();

		if (modelListElement) {
			sortable = new Sortable(modelListElement, {
				animation: 150,
				handle: '.model-item-handle',
				sort: true,
				forceFallback: true,
				fallbackOnBody: true,
				fallbackTolerance: 4,
				ghostClass: 'model-item-ghost',
				chosenClass: 'model-item-chosen',
				dragClass: 'model-item-drag',
				onStart: () => {
					document.body.style.cursor = 'grabbing';
					document.body.style.userSelect = 'none';
					document.documentElement.style.cursor = 'grabbing';
				},
				onEnd: (evt) => {
					cleanupDraggingState();
					const { oldIndex, newIndex } = evt;
					if (oldIndex == null || newIndex == null || oldIndex === newIndex) return;
					const item = evt.item;
					const parent = item.parentNode;
					if (parent) {
						parent.removeChild(item);
						const ref = parent.children[oldIndex];
						if (ref) {
							parent.insertBefore(item, ref);
						} else {
							parent.appendChild(item);
						}
					}
					const updated = [...modelIds];
					const [moved] = updated.splice(oldIndex, 1);
					updated.splice(newIndex, 0, moved);
					modelIds = updated;
				}
			});
		}
	};

	onMount(async () => {
		// Wait a tick for the {#if} block to render and bind modelListElement
		await tick();
		initSortable();
	});

	onDestroy(() => {
		destroySortable();
	});
</script>

{#if modelIds.length > 0}
	<div class="flex flex-col -translate-x-1" bind:this={modelListElement}>
		{#each modelIds as modelId (modelId)}
			{@const model = $models.find((item) => item.id === modelId)}
			<div
				class="model-item flex gap-2 w-full justify-between items-center rounded-lg transition-colors"
				id="model-item-{modelId}"
				data-model-id={modelId}
			>
				<div class="flex items-center gap-1 min-w-0">
					<EllipsisVertical className="size-4 cursor-move model-item-handle shrink-0" />

					<div class="text-sm flex-1 py-1 rounded-lg line-clamp-1 min-w-0">
						{#if model}
							{model.name}
						{:else}
							{modelId}
						{/if}
					</div>
				</div>
			</div>
		{/each}
	</div>
{:else}
	<div class="text-gray-500 text-xs text-center py-2">
		{$i18n.t('No models found')}
	</div>
{/if}

<style>
	:global(.model-item-ghost) {
		opacity: 0.18;
	}

	:global(.model-item-chosen .model-item-handle),
	:global(.model-item-drag .model-item-handle) {
		cursor: grabbing !important;
	}
</style>
