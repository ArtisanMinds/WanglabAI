import { readFileSync } from 'node:fs';
import { compile } from 'svelte/compiler';
import * as server from 'svelte/internal/server';
import { render } from 'svelte/server';
import { Marked, type Tokens } from 'marked';
import katex from 'katex';
import { describe, expect, it, vi } from 'vitest';
import markedKatexExtension from '$lib/utils/marked/katex-extension';
import citationExtension from '$lib/utils/marked/citation-extension';

// Compile the actual recursive template; leaf renderers expose their received props.
const source = readFileSync(new URL('./MarkdownInlineTokens.svelte', import.meta.url), 'utf8');
const { js } = compile(source, { generate: 'server', filename: 'MarkdownInlineTokens.svelte' });
const createComponent = new Function('$', 'dependencies', `
const { getContext, KatexRenderer, SourceToken, TextToken, CodespanToken } = dependencies;
${js.code.replace(/^import .*;\n/gm, '').replace('export default function', 'function')}
return MarkdownInlineTokens;
`);
const markdown = new Marked(markedKatexExtension(), citationExtension());

function view(text: string, done = true) {
	const formulas = vi.fn((renderer, props) => renderer.push(katex.renderToString(props.content, {
		displayMode: props.displayMode, throwOnError: false
	})));
	const citations = vi.fn((renderer, props) => renderer.push(`<span>${props.sourceIds[props.token.ids[0] - 1]}</span>`));
	const code = vi.fn((renderer, props) => renderer.push(`<code>${props.token.text}</code>`));
	const component = createComponent(server, {
		getContext: () => ({ t: (value: string) => value }),
		KatexRenderer: formulas, SourceToken: citations, CodespanToken: code,
		TextToken: (renderer, props) => renderer.push(server.escape(props.token.text))
	});
	const onSourceClick = vi.fn();
	const paragraph = markdown.lexer(text)[0] as Tokens.Paragraph;
	const html = render(component, { props: { id: 'paper', tokens: paragraph.tokens,
		sourceIds: ['Paper source'], onSourceClick, done } }).body;
	return { html, formulas, citations, code, onSourceClick };
}

describe('Markdown inline rendering', () => {
	it('renders same-line numbered display equations in display mode and preserves inline math', () => {
		const { html, formulas } = view('Equation $$E = mc^2 \\tag{1}$$. Inline $x_i$.');
		expect(formulas.mock.calls.map(([, props]) => props.displayMode)).toEqual([true, false]);
		expect(html).toContain('katex-display');
		expect(html).not.toContain('katex-error');
		expect(html).toContain('(1)');
	});

	it.each(['**[1]**', '*[1]*', '~~[1]~~', '[see [1]](https://example.test)', '**_~~[1]~~_**'])
		('preserves the source and click handler inside %s', (text) => {
			const { html, citations, onSourceClick } = view(text);
			expect(citations).toHaveBeenCalledOnce();
			expect(citations.mock.calls[0][1]).toMatchObject({ sourceIds: ['Paper source'], onClick: onSourceClick });
			expect(html).toContain('Paper source');
		});

	it.each(['**`streaming`**', '*`streaming`*', '~~`streaming`~~', '[`streaming`](https://example.test)'])
		('preserves streaming state inside %s', (text) => {
			const { code } = view(text, false);
			expect(code.mock.calls[0][1].done).toBe(false);
		});
});
