import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { build } from 'esbuild';
import { compile, preprocess } from 'svelte/compiler';
import { vitePreprocess } from '@sveltejs/vite-plugin-svelte';
import { launchChromium } from './chromium.mjs';

const repo = fileURLToPath(new URL('../../../', import.meta.url));
const mocks = {
	'$app/navigation': 'export const goto = async () => {};',
	'$lib/constants': 'export const WEBUI_API_BASE_URL = "/api/v1", APP_NAME = "Library";',
	'svelte-sonner': 'export const toast = { error: console.error, info() {} };'
};
const bundle = await build({
	absWorkingDir: repo, bundle: true, write: false, format: 'iife', platform: 'browser', conditions: ['svelte'],
	define: { 'import.meta.url': '"https://library.invalid/fixture.js"' },
	stdin: { resolveDir: repo, contents: `
		import Graph from './src/lib/components/library/LibraryGraph.svelte';
		import Sigma from 'sigma';
		import {writable} from 'svelte/store';
		import {user} from '$lib/stores';
		const getCamera = Sigma.prototype.getCamera;
		Sigma.prototype.getCamera = function () {
			window.renderer = this;
			return getCamera.call(this);
		};
		const releaseLayouts = new Map();
		window.releaseLayouts = releaseLayouts;
		window.Worker = class {
			postMessage({id, nodes}) {
				const finish = () => this.onmessage({data:{id,points:nodes.map((_, i) => [i * 60, (i % 2) * 60])}});
				const institution = nodes.find(node => node.id.startsWith('institution:'));
				if (institution) releaseLayouts.set(institution.id, finish);
				else queueMicrotask(finish);
			}
		};
		window.switchAccount = account => {
			if (account) localStorage.token = account;
			else localStorage.removeItem('token');
			user.set(account ? {id:account, token:account} : undefined);
		};
		window.mountGraph = () => window.graphComponent = new Graph({
			target:document.querySelector('main'),
			context:new Map([['i18n', writable({t:(key='',args={})=>key.replace(/{{(\\w+)}}/g,(_,name)=>args[name] ?? '')})]]),
			props:{scope:{folder_id:'same-folder'},focus:{paperIds:['paper-one']}}
		});` },
	plugins: [{ name: 'library-graph-search', setup(esbuild) {
		esbuild.onResolve({ filter: /.*/ }, ({path: name}) => name in mocks ? {path: name, namespace: 'mock'} : undefined);
		esbuild.onLoad({ filter: /.*/, namespace: 'mock' }, ({path: name}) => ({contents: mocks[name], resolveDir: repo}));
		esbuild.onLoad({ filter: /\.svelte$/ }, async ({path: filename}) => {
			const processed = await preprocess(fs.readFileSync(filename, 'utf8'), vitePreprocess(), {filename});
			return {contents: compile(processed.code, {filename, generate:'client', css:'injected', compatibility:{componentApi:4}}).js.code,
				resolveDir: path.dirname(filename)};
		});
	}}]
});

const graph = account => {
	const institution = `institution:${account}`;
	const node = (id, name, kind, paper_ids, extra = {}) => ({id, name, kind, paper_ids, ...extra});
	const edge = (id, source, target, kind) => ({id, source, target, kind, weight:1});
	return {
		nodes:[
			node('concept', `Phase map ${account}`, 'knowledge', ['paper-one']),
			node('method', 'Method lattice', 'knowledge', ['paper-two'], {entity_type:'method'}),
			node('paper:one', 'Test paper', 'paper', ['paper-one']),
			node('paper:two', 'Other paper', 'paper', ['paper-two']),
			node('author:one', 'Test author', 'author', ['paper-one'], {aliases:['林晓宁']}),
			node(institution, `Regional Science Institute ${account}`, 'institution', ['paper-one'], {aliases:[`RSI-${account}`], name_detail:'Nanjing'}),
			node(institution + '-second', `Regional Science Institute ${account}`, 'institution', ['paper-two'], {name_detail:'Dhaka'})
		],
		edges:[
			edge('knowledge', 'concept', 'method', 'knowledge'),
			edge('authorship', 'paper:one', 'author:one', 'authorship'),
			edge('affiliation', 'author:one', institution, 'affiliation'),
			edge('second-affiliation', 'author:one', institution + '-second', 'affiliation'),
			edge('citation', 'paper:one', 'paper:two', 'citation')
		],
		papers:[],
		summary:{graph_papers:2, shown_papers:2}
	};
};

const browser = await launchChromium({args:['--enable-unsafe-swiftshader']});
try {
	const page = await browser.newPage({viewport:{width:1000,height:700}});
	page.setDefaultTimeout(6000);
	const errors = [];
	const requests = [];
	const indexRequests = [];
	const slow = Promise.withResolvers();
	const slowFinished = Promise.withResolvers();
	page.on('pageerror', error => errors.push(error.message));
	await page.route('https://library.invalid/**', async route => {
		const endpoint = new URL(route.request().url()).pathname;
		if (endpoint === '/') return route.fulfill({contentType:'text/html',body:'<!doctype html><style>main{width:760px}[role=application]{height:400px}.hidden{display:none}svg{width:16px}</style><main></main>'});
		if (!['/api/v1/library/graph', '/api/v1/library/graph/index-status'].includes(endpoint)) return route.fulfill({status:404});
		const account = route.request().headers().authorization.slice('Bearer '.length);
		if (endpoint === '/api/v1/library/graph/index-status') {
			indexRequests.push(account);
			const indexed = account === 'One' ? indexRequests.filter(item => item === 'One').length : 3;
			return route.fulfill({json:{status:indexed < 3 ? 'partial' : 'ready', indexed_blocks:indexed, total_blocks:3}});
		}
		requests.push(account);
		if (account === 'Two' && requests.filter(item => item === 'Two').length === 1) {
			await slow.promise;
			try {
				return await route.fulfill({json:graph(account)});
			} finally {
				slowFinished.resolve();
			}
		}
		return route.fulfill({json:graph(account)});
	});
	await page.goto('https://library.invalid/');
	await page.addScriptTag({content:bundle.outputFiles[0].text});
	await page.evaluate(() => {
		window.switchAccount('One');
		localStorage.token = 'different-tab';
		window.mountGraph();
	});
	const mode = name => page.getByRole('button', {name, exact:true});
	const category = name => page.getByRole('group', {name:'Categories'}).getByRole('button', {name});
	const heading = name => page.getByRole('heading', {name, exact:true});
	const search = page.getByRole('textbox', {name:'Find in graph'});
	const frame = id => page.waitForFunction(id => {
		const renderer = window.renderer;
		const point = renderer?.getNodeDisplayData(id);
		if (!point) return false;
		const camera = renderer.getCamera().getState();
		return Math.abs(camera.x - point.x) < .001 && Math.abs(camera.y - point.y) < .001 && camera.ratio <= .4001;
	}, id, {timeout:6000});

	await heading('Phase map One').waitFor();
	const coverage = page.locator('dt').filter({hasText:'Semantic index'}).locator('..');
	await coverage.getByText('1/3', {exact:true}).waitFor();
	assert.equal(await mode('Knowledge').getAttribute('aria-pressed'), 'true');
	await category(/Methods & tasks/).click();
	await search.fill('rsi-one');
	await page.getByRole('button', {name:/Regional Science Institute One.*RSI-One.*Institution/}).click();
	assert.equal(await mode('Authors').getAttribute('aria-pressed'), 'true');
	await page.waitForFunction(() => window.releaseLayouts.has('institution:One'));
	assert.equal(await heading('Regional Science Institute One · Nanjing').count(), 0);
	await page.evaluate(() => window.releaseLayouts.get('institution:One')());
	await heading('Regional Science Institute One · Nanjing').waitFor();
	await frame('institution:One');
	assert.match(await page.locator('aside').innerText(), /Also known as RSI-One/);
	await category(/^Authors/).click();
	await mode('Knowledge').click();
	await heading('Phase map One').waitFor();
	await frame('concept');
	assert.equal(await category(/Methods & tasks/).getAttribute('aria-pressed'), 'false');
	await search.fill('Regional Science Institute');
	await search.press('Enter');
	await heading('Regional Science Institute One · Nanjing').waitFor();
	assert.equal(await category(/^Authors/).getAttribute('aria-pressed'), 'false');
	await search.fill('Dhaka');
	await page.getByRole('button', {name:/Regional Science Institute One · Dhaka/}).click();
	await heading('Regional Science Institute One · Dhaka').waitFor();
	await frame('institution:One-second');
	await mode('Knowledge').click();
	await search.fill('林晓宁');
	await page.getByRole('button', {name:/Test author.*林晓宁/}).click();
	await heading('Test author').waitFor();
	await frame('author:one');
	await mode('References').click();
	await heading('Test paper').waitFor();
	await search.fill('RSI-One');
	await page.getByText('No results found', {exact:true}).waitFor();
	console.log('PASS: Knowledge institution alias and name search, pending layout camera focus, view filters and host focus');

	await Promise.all([
		page.waitForRequest(request => request.headers().authorization === 'Bearer Two'),
		page.evaluate(() => window.switchAccount('Two'))
	]);
	await heading('Test paper').waitFor({state:'hidden'});
	assert.equal(await search.isDisabled(), true);
	await page.evaluate(() => window.switchAccount('Three'));
	await mode('Knowledge').click();
	await heading('Phase map Three').waitFor();
	slow.resolve();
	await slowFinished.promise;
	await search.fill('RSI-Two');
	await page.getByText('No results found', {exact:true}).waitFor();
	await search.fill('RSI-One');
	await page.getByText('No results found', {exact:true}).waitFor();
	await search.fill('RSI-Three');
	await page.getByRole('button', {name:/Regional Science Institute Three/}).click();
	await page.waitForFunction(() => window.releaseLayouts.has('institution:Three'));
	await mode('Knowledge').click();
	await page.evaluate(() => window.releaseLayouts.get('institution:Three')());
	await heading('Phase map Three').waitFor();
	await frame('concept');
	await page.evaluate(() => window.switchAccount(undefined));
	await heading('Phase map Three').waitFor({state:'hidden'});
	assert.equal(await search.isDisabled(), true);
	await page.evaluate(() => window.switchAccount('One'));
	await heading('Phase map One').waitFor();
	await coverage.getByText('2/3', {exact:true}).waitFor();
	await page.evaluate(() => window.graphComponent.$set({indexRevision:'completed-embed'}));
	await coverage.getByText('3/3', {exact:true}).waitFor();
	await heading('Phase map One').waitFor();
	assert.deepEqual(requests, ['One', 'Two', 'Three']);
	assert.deepEqual(indexRequests, ['One', 'Three', 'One', 'One']);
	assert.deepEqual(errors, []);
	console.log('PASS: Same-scope account switches, stale response fencing, logout, and obsolete layout focus');
} finally {
	await browser.close();
}
