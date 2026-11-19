import Sortable from 'sortablejs';

type SortableOptions = {
	move: (from: number, to: number) => void;
	handle?: string;
};

/** Restore Sortable's DOM move so keyed Svelte rows remain owned by Svelte. */
export function sortableList(node: HTMLElement, options: SortableOptions) {
	let originalNextSibling: ChildNode | null = null;
	const sortable = new Sortable(node, {
		animation: 150,
		draggable: '> [data-sort-item]',
		handle: options.handle ?? '[data-reorder-handle]',
		delay: 120,
		delayOnTouchOnly: true,
		forceFallback: true,
		fallbackOnBody: true,
		fallbackTolerance: 4,
		onStart: ({ item }) => {
			originalNextSibling = item.nextSibling;
		},
		onEnd: ({ oldDraggableIndex, newDraggableIndex, item }) => {
			// Keep Svelte's text/comment anchors in place, including the end of a keyed each block.
			// Restoring by element index can put the last row after that anchor.
			node.insertBefore(item, originalNextSibling);
			originalNextSibling = null;
			if (oldDraggableIndex == null || newDraggableIndex == null ||
				oldDraggableIndex < 0 || newDraggableIndex < 0 || oldDraggableIndex === newDraggableIndex) return;
			options.move(oldDraggableIndex, newDraggableIndex);
		}
	});
	return {
		update(next: SortableOptions) {
			options = next;
			sortable.option('handle', options.handle ?? '[data-reorder-handle]');
		},
		destroy() {
			sortable.destroy();
		}
	};
}
