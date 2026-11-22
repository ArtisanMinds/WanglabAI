import { StateEffect, StateField } from '@codemirror/state';
import { EditorView } from '@codemirror/view';

type Paste = { text: string; from: number; to: number };
const setPaste = StateEffect.define<Paste | null>();
const pendingPaste = StateField.define<Paste | null>({
	create: () => null,
	update(value, transaction) {
		for (const effect of transaction.effects) if (effect.is(setPaste)) return effect.value;
		if (!value || !transaction.docChanged) return value;
		return {
			...value,
			from: transaction.changes.mapPos(value.from, 1),
			to: transaction.changes.mapPos(value.to, 1)
		};
	}
});

export const deferredWritingPaste = (connecting: () => boolean) => [
	pendingPaste,
	EditorView.domEventHandlers({
		paste(event, view) {
			if (!view.state.readOnly || !connecting()) return false;
			const text = event.clipboardData?.getData('text/plain') || event.clipboardData?.getData('text/uri-list');
			if (!text) return false;
			const { from, to } = view.state.selection.main;
			view.dispatch({ effects: setPaste.of({ text: text.replace(/\r\n?/g, '\n'), from, to }) });
			return true;
		}
	})
];

export function clearDeferredWritingPaste(view: EditorView) {
	if (!view.state.field(pendingPaste, false)) return false;
	view.dispatch({ effects: setPaste.of(null) });
	return true;
}

export function applyDeferredWritingPaste(view: EditorView) {
	const paste = view.state.field(pendingPaste, false);
	if (!paste || view.state.readOnly) return false;
	const { text, from, to } = paste;
	view.dispatch({
		changes: { from, to, insert: text }, selection: { anchor: from + text.length },
		effects: setPaste.of(null), userEvent: 'input.paste', scrollIntoView: true
	});
	return true;
}
