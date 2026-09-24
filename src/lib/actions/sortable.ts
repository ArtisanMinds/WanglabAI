import Sortable from 'sortablejs';

type SortableOptions = {
	move: (from: number, to: number) => void;
	handle?: string;
};

/** Restore Sortable's DOM move so keyed Svelte rows remain owned by Svelte. */
export function sortableList(node: HTMLElement, options: SortableOptions) {
	const sortable = new Sortable(node, {
		animation: 150,
		draggable: '> [data-sort-item]',
		handle: options.handle ?? '[data-reorder-handle]',
		delay: 120,
		delayOnTouchOnly: true,
		forceFallback: true,
		fallbackOnBody: true,
		fallbackTolerance: 4,
		onEnd: ({ oldIndex, newIndex, item }) => {
			if (oldIndex == null || newIndex == null || oldIndex === newIndex) return;
			item.remove();
			node.insertBefore(item, node.children[oldIndex] ?? null);
			options.move(oldIndex, newIndex);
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
