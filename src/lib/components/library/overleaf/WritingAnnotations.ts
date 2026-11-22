import { StateEffect, StateField } from '@codemirror/state';
import { Decoration, EditorView } from '@codemirror/view';

type Anchor = { id: string; from: number; to: number };

export const setAnnotations = StateEffect.define<Anchor[]>();
export const selectAnnotation = StateEffect.define<string>();

const annotationState = StateField.define<{ items: Anchor[]; active: string }>({
	create: () => ({ items: [], active: '' }),
	update(value, transaction) {
		if (transaction.docChanged && value.items.length) {
			const items = value.items
				.map((item) => ({ ...item, from: transaction.changes.mapPos(item.from, 1), to: transaction.changes.mapPos(item.to, -1) }))
				.filter(({ from, to }) => from < to);
			value = { ...value, items };
		}
		for (const effect of transaction.effects) {
			if (effect.is(setAnnotations)) value = { ...value, items: effect.value };
			if (effect.is(selectAnnotation)) value = { ...value, active: effect.value };
		}
		return value;
	},
	provide: (field) => EditorView.decorations.compute([field], (state) => {
		const { items, active } = state.field(field);
		return Decoration.set(items.map(({ id, from, to }) => Decoration.mark({
			class: id === active ? 'cm-writing-annotation cm-writing-annotation-active' : 'cm-writing-annotation',
			attributes: { 'data-annotation': id }
		}).range(from, to)), true);
	})
});

export function annotationAt(view: EditorView, id: string) {
	return view.state.field(annotationState).items.find((item) => item.id === id);
}

export const writingAnnotations = (select: (id: string) => void) => [
	annotationState,
	EditorView.domEventHandlers({
		click(event) {
			const id = (event.target as Element).closest('[data-annotation]')?.getAttribute('data-annotation');
			if (id) select(id);
		}
	}),
	EditorView.theme({
		'.cm-writing-annotation': { backgroundColor: 'rgb(245 158 11 / 18%)', borderBottom: '2px solid rgb(245 158 11 / 70%)', cursor: 'pointer' },
		'.cm-writing-annotation-active': { backgroundColor: 'rgb(245 158 11 / 38%)' }
	})
];
