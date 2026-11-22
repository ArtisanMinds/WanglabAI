import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { build } from 'esbuild';
import { compile, preprocess } from 'svelte/compiler';
import { vitePreprocess } from '@sveltejs/vite-plugin-svelte';
import { launchChromium } from './chromium.mjs';

const repo = fileURLToPath(new URL('../../../', import.meta.url));
const bundle = await build({
	absWorkingDir: repo, bundle: true, write: false, format: 'iife', platform: 'browser',
	stdin: { resolveDir: repo, contents: `import Tags from './src/lib/components/library/LibrarySidebarTags.svelte';
		import {writable} from 'svelte/store';
		let current;
		window.showTags = (id='owner', group=null, names=['Alpha','Beta','Gamma','Delta']) => {
			current?.$destroy();
			window.filters=[];
			current=new Tags({target:document.querySelector('main'),context:new Map([['i18n',writable({t:(value, args) => value
				.replace('{{tag}}', args?.tag).replace('{{position}}', args?.position)})]]),props:{
				options:names.map(name=>({name,count:1})),selected:[],storageKey:'libraryTagOrder:'+JSON.stringify([id,group]),rowClass:'tag',activeClass:'active',
				onChange: selected => {window.filters.push(selected);current.$set({selected});}
			}});
		};` },
	plugins: [{ name: 'svelte', setup(esbuild) {
		esbuild.onLoad({ filter: /\.svelte$/ }, async ({path: filename}) => {
			const source = await preprocess(fs.readFileSync(filename, 'utf8'), vitePreprocess(), {filename});
			return {contents: compile(source.code, {filename, generate: 'client', css: 'injected', compatibility: {componentApi: 4}}).js.code,
				resolveDir: path.dirname(filename)};
		});
	}}]
});

const browser = await launchChromium();
try {
	const context = await browser.newContext({viewport: {width: 420, height: 400}, hasTouch: true});
	const page = await context.newPage();
	await page.route('https://sidebar.invalid/', route => route.fulfill({contentType: 'text/html', body: `<!doctype html>
		<style>main {height: 150px; width: 230px; overflow-y: auto} .tag {display: block; width: 100%; height: 32px; user-select: none}</style><main></main>`}));
	const mount = async () => {
		await page.addScriptTag({content: bundle.outputFiles[0].text});
		await page.evaluate(() => window.showTags());
	};
	await page.goto('https://sidebar.invalid/');
	await mount();
	const order = () => page.locator('[data-sortable-tag]').evaluateAll(tags => tags.map(tag => tag.dataset.sortableTag));
	const tag = name => page.getByRole('button', {name,exact: true});
	const center = async name => {
		const rect = await tag(name).boundingBox();
		return {x: Math.round(rect.x + rect.width / 2), y: Math.round(rect.y + rect.height / 2)};
	};
	await tag('Beta').click();
	assert.equal(await tag('Beta').getAttribute('aria-pressed'), 'true');
	await tag('Beta').click();
	const alpha = await center('Alpha');
	const delta = await center('Delta');
	await page.mouse.move(alpha.x, alpha.y);
	await page.mouse.down();
	await page.waitForTimeout(275);
	await page.mouse.move(alpha.x, delta.y + 12, {steps: 20});
	await page.mouse.up();
	assert.deepEqual(await order(), ['Beta','Gamma','Delta','Alpha']);
	assert.deepEqual(await page.evaluate(() => window.filters), [['Beta'], []]);
	await page.reload();
	await mount();
	assert.deepEqual(await order(), ['Beta','Gamma','Delta','Alpha']);
	await tag('Alpha').press('Alt+ArrowUp');
	assert.deepEqual(await order(), ['Beta','Gamma','Alpha','Delta']);
	assert.equal(await page.evaluate(() => document.activeElement.dataset.sortableTag), 'Alpha');
	await page.evaluate(() => window.showTags('owner', 'lab'));
	assert.deepEqual(await order(), ['Alpha','Beta','Gamma','Delta']);
	const cdp = await context.newCDPSession(page);
	const touch = (type, point) => cdp.send('Input.dispatchTouchEvent',{type,touchPoints: point ? [point] : []});
	await tag('Gamma').tap();
	assert.equal(await tag('Gamma').getAttribute('aria-pressed'), 'true');
	await touch('touchStart', alpha);
	await page.waitForTimeout(275);
	for (let y = alpha.y + 6; y <= delta.y + 12; y += 6) await touch('touchMove',{x:alpha.x,y});
	await touch('touchEnd');
	assert.deepEqual(await order(), ['Beta','Gamma','Delta','Alpha']);
	assert.deepEqual(await page.evaluate(() => window.filters), [['Gamma']]);
	await page.evaluate(() => window.showTags('owner', 'other-lab', Array.from({length: 18}, (_, index) => `Tag ${index}`)));
	const bottom = await center('Tag 3');
	await touch('touchStart', bottom);
	for (let y = bottom.y - 12; y >= 20; y -= 12) await touch('touchMove',{x:bottom.x,y});
	await touch('touchEnd');
	await page.waitForFunction(() => document.querySelector('main').scrollTop > 0);
	assert.deepEqual((await order()).slice(0,4), ['Tag 0','Tag 1','Tag 2','Tag 3']);
	assert.deepEqual(await page.evaluate(() => window.filters), []);
	await page.evaluate(() => window.showTags('other-account', 'lab'));
	assert.deepEqual(await order(), ['Alpha','Beta','Gamma','Delta']);
	await page.evaluate(() => window.showTags('owner', 'lab'));
	assert.deepEqual(await order(), ['Beta','Gamma','Delta','Alpha']);
	await page.evaluate(() => window.showTags());
	assert.deepEqual(await order(), ['Beta','Gamma','Alpha','Delta']);
	console.log('PASS: long-press mouse and touch reorder, tap filters, touch scrolls, keyboard moves, scoped order survives reload');
} finally {
	await browser.close();
}
