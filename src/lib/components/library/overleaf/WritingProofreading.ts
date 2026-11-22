import { StateEffect, StateField } from '@codemirror/state';
import { Decoration, EditorView, hoverTooltip, keymap, showTooltip, type Tooltip } from '@codemirror/view';
import type { LintKind } from '$lib/apis/library/writing';
import { darkWritingTooltip, writingTooltipSurface } from './WritingTooltip';

type Advice = {
	key: string;
	from: number;
	to: number;
	title: string;
	kind: LintKind;
	message: string;
	actions: { label: string; replacement?: string; run: (from: number, to: number) => void }[];
};

export const setProofreading = StateEffect.define<Advice[]>();
export const retainProofreading = StateEffect.define<Set<string>>();
const selectProofreading = StateEffect.define<number>();
export function issueColor(kind: LintKind) {
	if (kind === 'Spelling') return '#df7268';
	if (kind === 'Style' || kind === 'Typography') return '#9882ca';
	return '#dbb548';
}

function popup(advice: Advice, focusAction: boolean): Tooltip {
	return {
		pos: advice.from,
		end: advice.to,
		above: true,
		create(view) {
			const dom = document.createElement('div');
			dom.className = 'cm-writing-proofreading-popup';
			dom.style.setProperty('--proofreading-color', issueColor(advice.kind));
			const heading = document.createElement('strong');
			heading.className = 'cm-writing-proofreading-title';
			heading.textContent = advice.title;
			dom.append(heading);
			const message = document.createElement('p');
			message.textContent = advice.message;
			dom.append(message);
			const actions = document.createElement('div');
			actions.className = 'cm-writing-proofreading-actions';
			for (const { label, replacement, run } of advice.actions) {
				const button = document.createElement('button');
				button.type = 'button';
				button.textContent = replacement?.trim() ? replacement : label;
				if (replacement !== undefined) {
					button.className = 'cm-writing-correction';
					button.setAttribute('aria-label', label);
				}
				button.addEventListener('click', () => run(advice.from, advice.to));
				actions.append(button);
			}
			dom.append(actions);
			dom.addEventListener('keydown', (event) => {
				if (event.key === 'Escape') {
					event.preventDefault();
					view.dispatch({ effects: selectProofreading.of(-1) });
					view.focus();
				}
			});
			return {
				dom,
				mount: () => {
					if (focusAction) (actions.querySelector('button') ?? view.contentDOM).focus({ preventScroll: true });
				}
			};
		}
	};
}

const proofreadingState = StateField.define<{ items: Advice[]; active: number }>({
	create: () => ({ items: [], active: -1 }),
	update(value, transaction) {
		if (transaction.docChanged && value.items.length) {
			const changes: { from: number; to: number }[] = [];
			transaction.changes.iterChanges((from, to) => changes.push({ from, to }));
			const items = value.items.flatMap((item) => {
				const affected = changes.some(({ from, to }) => from === to
					? item.from <= from && from <= item.to
					: item.from < to && from < item.to);
				return affected ? [] : [{
					...item,
					from: transaction.changes.mapPos(item.from, 1),
					to: transaction.changes.mapPos(item.to, -1)
				}];
			});
			value = { items, active: -1 };
		}
		for (const effect of transaction.effects) {
			if (effect.is(setProofreading)) value = { items: effect.value, active: -1 };
			if (effect.is(retainProofreading))
				value = { items: value.items.filter((item) => effect.value.has(item.key)), active: -1 };
			if (effect.is(selectProofreading)) value = { ...value, active: effect.value };
		}
		return value;
	},
	provide: (field) => [
		EditorView.decorations.compute([field], (state) => Decoration.set(
			state.field(field).items.filter(({ from, to }) => from < to).map(({ from, to, kind }) =>
				Decoration.mark({ class: 'cm-writing-proofreading', attributes: { style: '--proofreading-color:' + issueColor(kind) } }).range(from, to)), true
		)),
		showTooltip.compute([field], (state) => {
			const { items, active } = state.field(field);
			return active < 0 ? null : popup(items[active], true);
		})
	]
});

export function nextProofreading(view: EditorView) {
	const { items, active } = view.state.field(proofreadingState);
	if (!items.length) return false;
	const next = (active + 1) % items.length;
	view.dispatch({ effects: [selectProofreading.of(next), EditorView.scrollIntoView(items[next].from, { y: 'center' })] });
	return true;
}

export const showProofreading = (key: string) => (view: EditorView) => {
	const index = view.state.field(proofreadingState).items.findIndex((item) => item.key === key);
	if (index < 0) return false;
	view.dispatch({ effects: [selectProofreading.of(index), EditorView.scrollIntoView(view.state.field(proofreadingState).items[index].from, { y: 'center' })] });
	return true;
};

export const writingProofreading = [
	proofreadingState,
	hoverTooltip((view, pos, side) => {
		const { items, active } = view.state.field(proofreadingState);
		if (active >= 0) return null;
		const advice = items.find(({ from, to }) => (pos > from || pos === from && side > 0) &&
			(pos < to || pos === to && side < 0));
		return advice ? popup(advice, false) : null;
	}, { hideOn: (transaction) => transaction.docChanged ||
		transaction.effects.some(effect => effect.is(setProofreading) || effect.is(retainProofreading) || effect.is(selectProofreading)) }),
	EditorView.domEventHandlers({
		click(event, view) {
			const { items, active } = view.state.field(proofreadingState);
			const target = event.target as Element;
			const pos = target.closest('.cm-writing-proofreading') && view.posAtCoords({ x: event.clientX, y: event.clientY });
			const selected = typeof pos === 'number' ? items.findIndex(({ from, to }) => from <= pos && pos <= to) : -1;
			if (selected !== active) view.dispatch({ effects: selectProofreading.of(selected) });
		}
	}),
	keymap.of([{ key: 'F8', run: nextProofreading }, {
		key: 'Escape',
		run(view) {
			if (view.state.field(proofreadingState).active < 0) return false;
			view.dispatch({ effects: selectProofreading.of(-1) });
			return true;
		}
	}]),
	EditorView.theme({
		'.cm-writing-proofreading': { textDecoration: 'underline 2px var(--proofreading-color)', textUnderlineOffset: '2px' },
		'.cm-tooltip.cm-writing-proofreading-popup, .cm-tooltip.cm-tooltip-hover:has(> .cm-writing-proofreading-popup)': writingTooltipSurface,
		'.cm-writing-proofreading-popup': {
			maxWidth: 'min(23rem, calc(100vw - 2rem))', padding: '.65rem .75rem', fontFamily: 'system-ui', fontSize: '.8rem',
			whiteSpace: 'normal', overflowWrap: 'anywhere'
		},
		'.dark &': darkWritingTooltip,
		'.cm-writing-proofreading-title': { display: 'flex', gap: '.5rem', alignItems: 'center', fontSize: '.875rem', marginBottom: '.35rem' },
		'.cm-writing-proofreading-title::before': { content: '""', width: '.5rem', height: '.5rem',
			borderRadius: '50%', backgroundColor: 'var(--proofreading-color)', flexShrink: 0 },
		'.cm-writing-proofreading-actions': { display: 'flex', flexWrap: 'wrap', gap: '.4rem', marginTop: '.5rem' },
		'.cm-writing-proofreading-actions button': {
			borderRadius: '.4rem', padding: '.3rem .5rem', backgroundColor: 'rgb(128 128 128 / 14%)', whiteSpace: 'pre-wrap'
		},
		'.cm-writing-proofreading-actions .cm-writing-correction': { backgroundColor: '#2563eb', color: '#fff', fontWeight: '600' }
	})
];
