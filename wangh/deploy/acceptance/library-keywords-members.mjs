import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { fileURLToPath } from 'node:url';
import { build } from 'esbuild';
import { compile, preprocess } from 'svelte/compiler';
import { vitePreprocess } from '@sveltejs/vite-plugin-svelte';
import { compile as compileTailwind } from '@tailwindcss/node';
import { launchChromium } from './chromium.mjs';

const repo = fileURLToPath(new URL('../../../', import.meta.url));
const sourceDir = path.join(repo, 'src');
const tailwind = await compileTailwind(fs.readFileSync(path.join(sourceDir, 'tailwind.css'), 'utf8'), {
	base: sourceDir, onDependency() {}
});
const graphTheme = tailwind.build(['text-gray-700', 'dark:text-gray-300']);
const mocks = {
	'$app/navigation': 'export const goto = async () => {};',
	'$lib/constants': 'export const WEBUI_API_BASE_URL = "/api/v1";',
	'$lib/utils': 'export const formatFileSize = String;',
	'svelte-sonner': 'export const toast = { error: console.error, success() {} };',
	'lucide-svelte': `export {default as List} from 'lucide-svelte/icons/list';
		export {default as ListTree} from 'lucide-svelte/icons/list-tree';
		export {default as Paperclip} from 'lucide-svelte/icons/paperclip';
		export {default as Waypoints} from 'lucide-svelte/icons/waypoints';`
};
const realComponents = new Set([
	'LibraryGroup.svelte', 'LibraryKeywordGraph.svelte', 'LibraryWeekPeriod.svelte',
	'LibraryListToolbar.svelte', 'LibraryTagFilter.svelte', 'LibraryTagList.svelte', 'LibraryViewToggle.svelte',
	'Badge.svelte', 'MultiSelect.svelte', 'SegmentedControl.svelte', 'Selector.svelte', 'Tooltip.svelte'
]);
const stubs = {
	'LibraryGroupAnalysis.svelte': '<script module>export const openAnalysis = () => {};</script>',
	'LibraryGroupLog.svelte': '<script module>export const logFieldLabels = {}; export const logValue = String;</script>',
	'LibrarySupplementBadge.svelte': '<script module>export const summarize = () => {};</script>',
	'LibraryOutputFields.svelte': '<script module>export const authorMarks = () => [];</script>',
	'LibraryOutputTag.svelte': '<script module>export const outputRoleLabels = {};</script>'
};
const bundle = await build({
	absWorkingDir: repo, bundle: true, write: false, format: 'iife', platform: 'browser', conditions: ['svelte'],
	stdin: { resolveDir: repo, contents: `import Group from './src/lib/components/library/LibraryGroup.svelte';
		import Graph from './src/lib/components/library/LibraryKeywordGraph.svelte';
		import {getInstanceByDom} from './src/lib/utils/echarts';
		import {writable} from 'svelte/store';
		const context = new Map([['i18n', writable({language:'en', t:(key='',args={})=>key.replace(/{{(\\w+)}}/g,(_,name)=>args[name] ?? '')})]]);
		window.mountGroup = () => {
			window.groupScreen = new Group({target:document.querySelector('#group'),context,props:{groupId:'lab',initialTab:'members'}});
		};
		window.mountGraph = (keywords, edges) => {
			window.keywordGraph = new Graph({target:document.querySelector('#graph'),context,props:{keywords,edges}});
		};
		window.chart = () => getInstanceByDom(document.querySelector('#graph [role=img]'));
		window.graphColors = () => {
			const chart = window.chart();
			const series = chart.getModel().getSeriesByIndex(0);
			const data = series.getData();
			const locked = data.getItemGraphicEl(data.indexOfName('Alpha')).getSymbolPath();
			const neighbor = data.getItemGraphicEl(data.indexOfName('Beta')).getSymbolPath();
			return {text: locked.getTextContent().style.fill, node: neighbor.style.fill,
				outline: locked.style.stroke, outlineWidth: locked.style.lineWidth,
				edge: series.getEdgeData().getItemGraphicEl(0).getLinePath().style.stroke,
				cssText: getComputedStyle(chart.getDom()).color};
		};` },
	plugins: [{ name: 'library-keywords-members', setup(esbuild) {
		esbuild.onResolve({ filter: /.*/ }, ({path: name}) => name in mocks ? {path: name, namespace: 'mock'} : undefined);
		esbuild.onLoad({ filter: /.*/, namespace: 'mock' }, ({path: name}) => ({contents: mocks[name], resolveDir: repo}));
		esbuild.onLoad({ filter: /\.svelte$/ }, async ({path: filename}) => {
			const name = path.basename(filename);
			const source = realComponents.has(name) || /\/(node_modules|icons)\//.test(filename)
				? fs.readFileSync(filename, 'utf8') : (stubs[name] ?? '');
			const processed = await preprocess(source, vitePreprocess(), {filename});
			return {contents: compile(processed.code, {filename, generate:'client', css:'injected', compatibility:{componentApi:4}}).js.code,
				resolveDir: path.dirname(filename)};
		});
	}}]
});

const members = [
	['Amir', 'Unassigned', 8, 'Spectroscopy', 0],
	['Carmen', 'PhD', 4, 'Analysis', 1730800000],
	['Berta', 'Postdoc', 1, 'Diffraction', 1730900000],
	['Daria', 'PhD', 4, 'Analysis', 1730800000]
].map(([name, identity, shares, topic, last_shared_at]) => ({
	name, user_id: name.toLowerCase(), email: `${name.toLowerCase()}@example.test`, role: 'member',
	profile: {identity}, contributions: {shares, topics: [{name:topic,count:1}], last_shared_at}
}));
const keywords = ['Alpha','Beta','Gamma','Delta'].map((name,index) => ({name,translation:'',count:index + 1}));
const edges = [{source:'Alpha',target:'Beta',count:2}];
const labPapers = [
	{id:'alpha', title:'Alpha bibliography', tags:['Methods'], shared_day:'2026-11-20'},
	{id:'beta', title:'Beta spectroscopy', tags:['Results'], shared_day:'2026-11-18'}
];
const otherPapers = [{id:'other', title:'Other lab manuscript', tags:['Other'], shared_day:'2026-11-15'}];
const resultPaper = {id:'search', title:'Matched bibliography', tags:['Methods']};
const stalePaper = {id:'stale', title:'Outdated search result', tags:['Results']};
const shareResponse = (catalog, items, group) => ({
	items:items.map(paper => ({group_id:group, version:1, created_at:1795132800, shared_day:'2026-11-20', ...paper})),
	total:items.length,
	tags:catalog.flatMap(paper => paper.tags.map(name => ({name,count:1}))),
	day_counts:Object.fromEntries(items.map(paper => [paper.shared_day ?? '2026-11-20', 1]))
});
const browser = await launchChromium();
try {
	const page = await browser.newPage({viewport:{width:1000,height:700}});
	const errors = [];
	const shareRequests = [];
	const holdResponses = new Map();
	const holdResponse = query => {
		const hold = {release:Promise.withResolvers(), done:Promise.withResolvers()};
		holdResponses.set(query, hold);
		return hold;
	};
	page.on('pageerror', error => errors.push(error.message));
	page.on('console', message => { if (message.type() === 'error') errors.push(message.text()); });
	await page.route('https://library.invalid/**', async route => {
		const url = new URL(route.request().url());
		switch (url.pathname) {
			case '/': return route.fulfill({contentType:'text/html',body:`<!doctype html>
				<style>#graph{width:670px} #graph .sticky{position:relative;z-index:1;height:0;display:flex;justify-content:end}
				#graph button{height:24px} table{width:100%} td,th{text-align:left} svg{width:16px;height:16px}</style>
				<main id="graph"></main><main id="group"></main>`});
			case '/api/v1/library/groups/lab': return route.fulfill({json:{id:'lab',name:'Research group',role:'manager',can_share:true}});
			case '/api/v1/library/groups/other': return route.fulfill({json:{id:'other',name:'Other group',role:'member',can_share:true}});
			case '/api/v1/library/groups/lab/shares':
			case '/api/v1/library/groups/other/shares': {
				const group = url.pathname.split('/').at(-2);
				const query = url.searchParams.get('query') ?? '';
				const tags = url.searchParams.getAll('tags');
				shareRequests.push({group, query, tags});
				const hold = holdResponses.get(query);
				if (hold) await hold.release.promise;
				const papers = group === 'lab' ? labPapers : otherPapers;
				const items = query ? [query === 'bibliography' ? resultPaper : stalePaper]
					: papers.filter(paper => tags.every(tag => paper.tags.includes(tag)));
				try {
					await route.fulfill({json:shareResponse(papers, items, group)});
				} finally {
					hold?.done.resolve();
				}
				return;
			}
			case '/api/v1/library/groups/lab/join-requests': return route.fulfill({json:{items:[]}});
			case '/api/v1/library/groups/lab/members':
				assert.equal(url.searchParams.get('period'), '1w');
				return route.fulfill({json:{items:members}});
			default: return route.fulfill({status:404});
		}
	});
	await page.goto('https://library.invalid/');
	await page.addStyleTag({content:graphTheme});
	await page.addScriptTag({content:bundle.outputFiles[0].text});
	await page.evaluate(() => { localStorage.token = 'fixture'; window.mountGroup(); });
	const rows = page.locator('tbody tr');
	await rows.last().waitFor({timeout:5000}).catch(error => { throw new Error(`${error.message}\n${errors.join('\n')}`); });
	const order = () => rows.locator('td:first-child .truncate').allTextContents();
	const checkSort = async (name, direction, expected) => {
		assert.equal(await page.getByRole('columnheader', {name}).getAttribute('aria-sort'), direction);
		assert.deepEqual(await order(), expected);
	};
	const clickSort = name => page.getByRole('columnheader',{name}).getByRole('button').click();
	assert.equal((await rows.filter({hasText:'Amir'}).locator('td:nth-child(2) button').innerText()).trim(), 'Unassigned');
	await checkSort('Identity','ascending',['Berta','Carmen','Daria','Amir']);
	const sortingCases = [
		['Identity','descending',['Amir','Carmen','Daria','Berta'],'ascending',['Berta','Carmen','Daria','Amir']],
		['Name','ascending',['Amir','Berta','Carmen','Daria'],'descending',['Daria','Carmen','Berta','Amir']],
		['Shared paper count','descending',['Amir','Carmen','Daria','Berta'],'ascending',['Berta','Carmen','Daria','Amir']],
		['Top topics','ascending',['Carmen','Daria','Berta','Amir'],'descending',['Amir','Berta','Carmen','Daria']],
		['Last share','descending',['Berta','Carmen','Daria','Amir'],'ascending',['Amir','Carmen','Daria','Berta']]
	];
	for (const [name, firstDirection, firstOrder, secondDirection, secondOrder] of sortingCases) {
		await clickSort(name);
		await checkSort(name, firstDirection, firstOrder);
		await clickSort(name);
		await checkSort(name, secondDirection, secondOrder);
	}
	console.log('PASS: Unassigned identity, identity default sorting, both directions for all five member columns');

	await page.evaluate(({keywords,edges}) => window.mountGraph(keywords, edges), {keywords,edges});
	await page.waitForFunction(() => window.chart()?.getOption()?.series?.[0]?.data?.length === 4, null, {timeout:5000});
	const clickNode = async keyword => {
		const point = await page.evaluate(name => {
			const chart = window.chart();
			const data = chart.getModel().getSeriesByIndex(0).getData();
			const index = data.indexOfName(name);
			const symbol = data.getItemGraphicEl(index).getSymbolPath();
			const rect = symbol.getBoundingRect().clone();
			rect.applyTransform(symbol.getComputedTransform());
			const container = chart.getDom().getBoundingClientRect();
			return {x:container.x + rect.x + rect.width / 2, y:container.y + rect.y + rect.height / 2};
		}, keyword);
		await page.mouse.click(point.x, point.y);
	};
	const clear = page.getByRole('button',{name:'Clear selection',exact:true});
	const opacities = () => page.evaluate(() => window.chart().getOption().series[0].data.map(node => node.itemStyle.opacity));
	const checkSelection = async (text, expected) => {
		assert.equal(await clear.innerText(), text);
		assert.deepEqual(await opacities(), expected);
	};
	const checkClear = async () => {
		await clear.waitFor({state:'hidden',timeout:5000});
		assert.ok((await opacities()).every(opacity => opacity === 1));
	};
	await clickNode('Alpha');
	await checkSelection('Alpha · 1',[1,1,.25,.25]);
	await page.mouse.move(900, 650);
	await page.waitForFunction(() => window.graphColors().node === '#479a98', null, {timeout:5000});
	const light = await page.evaluate(() => window.graphColors());
	assert.deepEqual(light, {text:light.cssText,node:'#479a98',outline:'#235e63',outlineWidth:2,edge:'#86afbb',cssText:light.cssText});
	await page.evaluate(() => document.documentElement.classList.add('dark'));
	await page.waitForFunction(() => window.graphColors().node === '#80c8bf', null, {timeout:5000});
	const dark = await page.evaluate(() => window.graphColors());
	assert.deepEqual(dark, {text:dark.cssText,node:'#80c8bf',outline:'#d7f4ee',outlineWidth:2,edge:'#9ebbc4',cssText:dark.cssText});
	assert.notEqual(dark.text, light.text);
	await checkSelection('Alpha · 1',[1,1,.25,.25]);
	await checkSort('Last share','ascending',['Amir','Carmen','Daria','Berta']);
	await page.evaluate(() => document.documentElement.classList.remove('dark'));
	await page.waitForFunction(() => window.graphColors().node === '#479a98', null, {timeout:5000});
	assert.deepEqual(await page.evaluate(() => window.graphColors()), light);
	await checkSelection('Alpha · 1',[1,1,.25,.25]);
	await checkSort('Last share','ascending',['Amir','Carmen','Daria','Berta']);
	console.log('PASS: live dark and light canvas colors preserve keyword lock and member sort');
	await clickNode('Gamma');
	await checkSelection('Gamma · 3',[.25,.25,1,.25]);
	await clickNode('Gamma');
	await checkClear();
	await clickNode('Alpha');
	await checkSelection('Alpha · 1',[1,1,.25,.25]);
	const graph = await page.locator('#graph [role=img]').boundingBox();
	await page.mouse.click(graph.x + 10, graph.y + 60);
	await checkClear();
	await clickNode('Beta');
	await checkSelection('Beta · 2',[1,1,.25,.25]);
	await clear.click();
	await checkClear();
	await clickNode('Gamma');
	await checkSelection('Gamma · 3',[.25,.25,1,.25]);
	await page.keyboard.press('Escape');
	await checkClear();
	await clickNode('Gamma');
	await checkSelection('Gamma · 3',[.25,.25,1,.25]);
	await page.evaluate(remaining => window.keywordGraph.$set({keywords:remaining}), keywords.filter(keyword => keyword.name !== 'Gamma'));
	await checkClear();
	console.log('PASS: keyword selection and adjacency, direct switch, deselect by node, background, button, Escape, and data update');

	await page.getByRole('button',{name:'Papers',exact:true}).click();
	await page.getByRole('button',{name:'List view',exact:true}).click();
	const search = page.getByRole('textbox',{name:'Search shared papers'});
	const searchButton = page.getByRole('button',{name:'Search',exact:true});
	const clearSearch = page.getByRole('button',{name:'Clear',exact:true});
	const waitForPaint = () => page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
	const checkPapers = async titles => {
		await page.waitForFunction(expected => {
			const actual = Array.from(document.querySelectorAll('#group button > .line-clamp-2'), item => item.textContent);
			return JSON.stringify(actual) === JSON.stringify(expected);
		}, titles, {timeout:5000});
	};
	const labTitles = labPapers.map(paper => paper.title);
	const measureClear = async titles => {
		const before = shareRequests.length;
		await page.evaluate(expected => {
			document.querySelector('#group button[aria-label="Clear"]').addEventListener('click', () => {
				const start = performance.now();
				window.shareClearDuration = new Promise(resolve => {
					const observer = new MutationObserver(() => {
						const titles = Array.from(document.querySelectorAll('#group button > .line-clamp-2'), item => item.textContent);
						if (JSON.stringify(titles) !== JSON.stringify(expected)) return;
						observer.disconnect();
						requestAnimationFrame(() => resolve(performance.now() - start));
					});
					observer.observe(document.querySelector('#group'), {childList:true,subtree:true});
				});
			}, {capture:true,once:true});
		}, titles);
		await clearSearch.click();
		await checkPapers(titles);
		const duration = await page.evaluate(() => window.shareClearDuration);
		assert.equal(await search.inputValue(), '');
		assert.equal(shareRequests.length - before, 0);
		return duration;
	};
	const completeSearch = async () => {
		await search.fill('bibliography');
		await search.press('Enter');
		await checkPapers([resultPaper.title]);
	};
	await checkPapers(labTitles);
	await completeSearch();
	const completeDuration = await measureClear(labTitles);
	const beforeEmptySubmit = shareRequests.length;
	await search.press('Enter');
	await searchButton.click();
	await waitForPaint();
	await checkPapers(labTitles);
	assert.equal(shareRequests.length - beforeEmptySubmit, 0);

	await completeSearch();
	const slow = holdResponse('slow bibliographic match');
	await search.fill('slow bibliographic match');
	await Promise.all([
		page.waitForRequest(request => new URL(request.url()).searchParams.get('query') === 'slow bibliographic match', {timeout:5000}),
		searchButton.click()
	]);
	const slowServer = delay(1000);
	const slowDuration = await measureClear(labTitles);
	const beforeTag = shareRequests.length;
	await page.getByRole('button',{name:'Methods',exact:true}).click();
	await checkPapers([labTitles[0]]);
	assert.deepEqual(shareRequests.slice(beforeTag), [{group:'lab',query:'',tags:['Methods']}]);
	await slowServer;
	slow.release.resolve();
	await slow.done.promise;
	await waitForPaint();
	await checkPapers([labTitles[0]]);

	await completeSearch();
	assert.deepEqual(shareRequests.at(-1), {group:'lab',query:'bibliography',tags:['Methods']});
	const taggedDuration = await measureClear([labTitles[0]]);
	await page.getByRole('button',{name:'Members',exact:true}).click();
	await rows.last().waitFor({timeout:5000});
	await page.getByRole('button',{name:'Papers',exact:true}).click();
	await checkPapers([labTitles[0]]);

	await page.evaluate(() => {
		const read = Response.prototype.json;
		let release;
		const hold = new Promise(resolve => { release = resolve; });
		window.releaseShareJson = release;
		Response.prototype.json = async function () {
			const body = await read.call(this);
			if (new URL(this.url).searchParams.get('query') === 'parsed old result') {
				window.shareJsonArrived = true;
				await hold;
			}
			return body;
		};
	});
	await search.fill('parsed old result');
	await searchButton.click();
	await page.waitForFunction(() => window.shareJsonArrived, null, {timeout:5000});
	const beforeGroup = shareRequests.length;
	await page.evaluate(() => window.groupScreen.$set({groupId:'other'}));
	await checkPapers(otherPapers.map(paper => paper.title));
	assert.deepEqual(shareRequests.slice(beforeGroup), [{group:'other',query:'',tags:[]}]);
	assert.equal(await search.inputValue(), '');
	await page.evaluate(() => window.releaseShareJson());
	await waitForPaint();
	await checkPapers(otherPapers.map(paper => paper.title));
	assert.deepEqual(errors, []);
	console.log(`PASS: clearing restored completed, pending and tag-filtered searches in ${completeDuration.toFixed(1)}, ${slowDuration.toFixed(1)} and ${taggedDuration.toFixed(1)} ms with 0 /shares requests each`);
	console.log('PASS: empty Enter and Search made 0 /shares requests; tag switch and group switch each loaded once; late HTTP and parsed results did not overwrite the current list');
} finally {
	await browser.close();
}
