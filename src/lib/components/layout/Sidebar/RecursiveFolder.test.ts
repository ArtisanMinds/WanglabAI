import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import { parse } from 'svelte/compiler';
import { describe, expect, it, vi } from 'vitest';

const source = readFileSync(new URL('./RecursiveFolder.svelte', import.meta.url), 'utf8');
let row: any;
function visit(node: any) {
	if (!node || typeof node !== 'object') return;
	if (node.type === 'Element' && node.attributes?.some((attribute: any) =>
		attribute.name === 'id' && source.slice(attribute.start, attribute.end).includes('-button')
	)) row = node;
	for (const child of Object.values(node)) {
		if (Array.isArray(child)) child.forEach(visit);
		else if (child && typeof child === 'object') visit(child);
	}
}
visit(parse(source).html);
function handler(name: string) {
	const expression = row.attributes.find((attribute: any) =>
		attribute.type === 'EventHandler' && attribute.name === name).expression;
	return source.slice(expression.start, expression.end);
}

describe('sidebar folder rows', () => {
	it('clicking or activating the row toggles expansion without selecting a workspace', () => {
		const selected = vi.fn();
		const persist = vi.fn();
		const actions = runInNewContext(`
			let open = false;
			const click = ${handler('click')}, keydown = ${handler('keydown')};
			({ click, keydown, expanded: () => open });
		`, { selectFolder: selected, isExpandedUpdateDebounceHandler: persist });
		const element = {};
		const event = { target: element, currentTarget: element, stopPropagation: vi.fn(), preventDefault: vi.fn(), key: 'Enter' };
		actions.click(event);
		expect(actions.expanded()).toBe(true);
		actions.keydown(event);
		expect(actions.expanded()).toBe(false);
		expect(event.preventDefault).toHaveBeenCalledOnce();
		expect(persist).toHaveBeenCalledTimes(2);
		expect(selected).not.toHaveBeenCalled();
	});
});
