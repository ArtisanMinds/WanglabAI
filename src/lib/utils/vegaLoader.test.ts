import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import * as vega from 'vega';
import { createInlineOnlyVegaLoader } from './index';

// OpenWebUI 5278eb906: chart specs from chat or shared content must not make
// the viewer's browser fetch external resources.
describe('inline-only Vega loader', () => {
	beforeEach(() => {
		vi.stubGlobal('document', { baseURI: 'https://ai.example.org/c/123' });
		vi.stubGlobal('location', new URL('https://ai.example.org/c/123'));
	});
	afterEach(() => {
		vi.unstubAllGlobals();
	});

	it('refuses every data load', async () => {
		const loader = createInlineOnlyVegaLoader(vega);
		await expect(loader.load('https://evil.example.com/data.json')).rejects.toThrow(
			/External resource loading is disabled/
		);
		await expect(loader.load('/api/v1/users/')).rejects.toThrow(/disabled/);
	});

	it.each([
		'https://evil.example.com/pixel.png',
		'//evil.example.com/pixel.png',
		'\thttps://evil.example.com/x.png',
		'/\\evil.example.com/x.png',
		'http://ai.example.org/x.png'
	])('rejects cross-origin image href %s', async (uri) => {
		const loader = createInlineOnlyVegaLoader(vega);
		await expect(loader.sanitize(uri, { context: 'href' })).rejects.toThrow(/disabled/);
	});

	it('keeps data: URIs and same-origin images', async () => {
		const loader = createInlineOnlyVegaLoader(vega);
		const inline = await loader.sanitize('data:image/png;base64,AAAA', { context: 'href' });
		expect(inline.href).toBe('data:image/png;base64,AAAA');
		const local = await loader.sanitize('/static/favicon.png', { context: 'href' });
		expect(local.href).toBe('/static/favicon.png');
	});

	it('renders an inline-values chart and fails a chart that needs a remote URL', async () => {
		const inlineSpec = vega.parse({
			width: 20,
			height: 20,
			data: [{ name: 't', values: [{ v: 1 }] }],
			marks: [{ type: 'rect', from: { data: 't' }, encode: { enter: { width: { value: 5 } } } }]
		});
		const svg = await new vega.View(inlineSpec, {
			loader: createInlineOnlyVegaLoader(vega),
			renderer: 'none'
		}).toSVG();
		expect(svg).toContain('<svg');

		const remoteSpec = vega.parse({
			data: [{ name: 't', url: 'https://evil.example.com/data.json' }]
		});
		const view = new vega.View(remoteSpec, {
			loader: createInlineOnlyVegaLoader(vega),
			renderer: 'none'
		});
		await view.runAsync();
		expect(view.data('t')).toEqual([]);
	});
});
