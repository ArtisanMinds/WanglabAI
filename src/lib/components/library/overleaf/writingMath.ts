import { StateField, type EditorState } from '@codemirror/state';
import { EditorView, showTooltip, repositionTooltips, type Tooltip } from '@codemirror/view';
import { loadKatex } from '$lib/utils/loadKatex';
import { darkWritingTooltip, writingTooltipSurface } from './WritingTooltip';

// The cursor tooltip follows Overleaf's math-preview extension. Use the Library's KaTeX renderer.
const delimiters = /\\begin\{(equation\*?|align\*?|gather\*?|multline\*?|displaymath|math)\}|\\end\{(equation\*?|align\*?|gather\*?|multline\*?|displaymath|math)\}|\\[()[\]]|\$\$?/g;

export function mathAtCursor(text: string, offset: number) {
	const clean = text.replace(/(\\[%\\])|%[^\n]*/g, (value, escaped) => escaped ?? ' '.repeat(value.length));
	let opening: {start:number; from:number; close:string; environment?:string} | undefined;
	for (const match of clean.matchAll(delimiters)) {
		const mark = match[0], pos = match.index!;
		let backslashes = 0;
		for (let i = pos - 1; i >= 0 && clean[i] === '\\'; i--) backslashes++;
		if (backslashes % 2) continue;
		if (opening) {
			if (mark !== opening.close) continue;
			if (offset >= opening.start && offset <= pos + mark.length) {
				let content = clean.slice(opening.from, pos).replace(/\\label\{[^}]*\}/g, '').trim();
				if (!content) return;
				if (/^(align|gather|multline)/.test(opening.environment ?? '')) {
					const env = opening.environment!.startsWith('align') ? 'aligned' : 'gathered';
					content = '\\begin{' + env + '}' + content + '\\end{' + env + '}';
				}
				return {pos:opening.start, content, display: !['$', '\\('].includes(clean.slice(opening.start, opening.from))};
			}
			opening = undefined;
		} else {
			if (pos > offset) return;
			const close = match[1] ? '\\end{' + match[1] + '}' :
				({'$':'$', '$$':'$$', '\\(':'\\)', '\\[':'\\]'} as Record<string,string>)[mark];
			if (close) opening = {start:pos, from:pos + mark.length, close, environment:match[1]};
		}
	}
}

function tooltip(state: EditorState): Tooltip | null {
	const caret = state.selection.main;
	if (!caret.empty) return null;
	const line = state.doc.lineAt(caret.head);
	// Limit the work on cursor moves to the surrounding portion of the manuscript.
	const from = state.doc.line(Math.max(1, line.number - 80)).from;
	const to = state.doc.line(Math.min(state.doc.lines, line.number + 80)).to;
	const math = mathAtCursor(state.sliceDoc(from, to), caret.head - from);
	if (!math) return null;
	return {pos: math.pos + from, above:true, create(view) {
		const dom = document.createElement('div');
		dom.className = 'writing-math-tooltip';
		void loadKatex().then(katex => {
			if (!dom.isConnected) return;
			katex.render(math.content, dom, {displayMode:math.display, throwOnError:false, trust:false, strict:'ignore'});
			repositionTooltips(view);
		});
		return {dom};
	}};
}

export const writingMath = [
	StateField.define<Tooltip | null>({
		create: tooltip,
		update: (current, tr) => tr.docChanged || tr.selection ? tooltip(tr.state) : current,
		provide: field => showTooltip.compute([field], state => state.field(field))
	}),
	EditorView.theme({
		'.cm-tooltip.writing-math-tooltip': {
			...writingTooltipSurface,
			maxWidth: 'min(36rem, 78vw)', overflowX: 'auto', padding: '6px 12px'
		},
		'.writing-math-tooltip .katex-display': { margin: '.3em 0' },
		'.dark &': darkWritingTooltip
	})
];
