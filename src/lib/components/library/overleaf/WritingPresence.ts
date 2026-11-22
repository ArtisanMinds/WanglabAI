import { StateEffect, StateField, type Text } from '@codemirror/state';
import { Decoration, EditorView, WidgetType } from '@codemirror/view';
import { INITIALS_AVATAR_COLOR } from '$lib/utils/avatar';

export type WritingPosition = { path: string; line: number; column: number };
export type WritingPeer = { id: string; name: string; color: number; position: WritingPosition | null };

const memberHues = [174, 9, 238, 322, 132, 207, 269, 29, 94, 351, 190, 294, 153];

export function presenceColor(index: number) {
	if (index === 0) {
		return `color-mix(in srgb, ${INITIALS_AVATAR_COLOR} var(--writing-owner-color-weight, 52%), black)`;
	}
	return `hsl(${memberHues[(index - 1) % memberHues.length]} 30% var(--writing-presence-lightness, 32%))`;
}

// History colours match live presence for online writers, then the owner colour, then a stable member hue per id.
export function writingActorColors(ids: string[], ownerId: string, peers: WritingPeer[]) {
	const used = new Set<number>();
	return new Map(ids.map(id => {
		const live = peers.find(peer => peer.id === id)?.color;
		let color = live ?? (id === ownerId ? 0 : 1 + [...id].reduce((hash, char) => (hash * 31 + char.charCodeAt(0)) >>> 0, 0));
		color = color && 1 + (color - 1) % memberHues.length;
		while (used.has(color) && used.size <= memberHues.length) color = color % memberHues.length + 1;
		used.add(color);
		return [id, presenceColor(color)] as const;
	}));
}

export function writingPositionOffset(doc: Text, position: Pick<WritingPosition, 'line' | 'column'>) {
	const line = doc.line(Math.min(doc.lines, Math.max(1, position.line)));
	return line.from + Math.min(line.length, Math.max(0, position.column));
}

// A moved caret gets a new widget, so its name tag reappears while the peer types and fades once they stop.
class CursorWidget extends WidgetType {
	constructor(private color: string, private name: string, private position: WritingPosition) { super(); }
	eq(other: CursorWidget) {
		return this.color === other.color && this.name === other.name
			&& this.position.line === other.position.line && this.position.column === other.position.column;
	}
	toDOM() {
		const caret = document.createElement('span');
		caret.className = 'cm-writing-peer-caret';
		caret.style.setProperty('--writing-peer-color', this.color);
		caret.setAttribute('aria-hidden', 'true');
		if (this.name) {
			const label = caret.appendChild(document.createElement('span'));
			label.className = this.position.line === 1 ? 'cm-writing-peer-name cm-writing-peer-name-below' : 'cm-writing-peer-name';
			label.textContent = this.name;
		}
		return caret;
	}
}

export const setWritingCursors = StateEffect.define<WritingPeer[]>();
const cursors = StateField.define<WritingPeer[]>({
	create: () => [],
	update(value, transaction) {
		return transaction.effects.find(effect => effect.is(setWritingCursors))?.value ?? value;
	},
	provide: field => EditorView.decorations.compute([field, 'doc'], state => Decoration.set(
		state.field(field).flatMap(peer => peer.position ? [Decoration.widget({
			widget: new CursorWidget(presenceColor(peer.color), peer.name, peer.position), side: 1
		}).range(writingPositionOffset(state.doc, peer.position))] : []), true
	))
});

export const writingCursors = [cursors, EditorView.baseTheme({
	'.cm-writing-peer-caret': {
		position: 'relative', display: 'inline-block', height: '1em', width: 0,
		verticalAlign: '-0.15em', marginRight: '-3px', borderLeft: '3px solid var(--writing-peer-color)', pointerEvents: 'none'
	},
	'.cm-writing-peer-name': {
		position: 'absolute', bottom: '100%', left: '-3px', zIndex: 10, padding: '1px 4px', borderRadius: '3px 3px 3px 0',
		background: 'var(--writing-peer-color)', color: 'white', font: '500 11px/1.3 system-ui, sans-serif',
		whiteSpace: 'nowrap', animation: 'cm-writing-peer-name 3.5s ease-in forwards'
	},
	'.cm-writing-peer-name-below': { bottom: 'auto', top: '100%', borderRadius: '0 3px 3px 3px' },
	'@keyframes cm-writing-peer-name': { '0%, 70%': { opacity: 1 }, '100%': { opacity: 0, visibility: 'hidden' } }
})];
