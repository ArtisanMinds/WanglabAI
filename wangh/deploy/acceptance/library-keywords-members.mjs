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
const graphTheme = tailwind.build(['text-gray-700', 'dark:text-gray-300', 'w-3.5', 'h-3.5', 'w-full', 'table-fixed', 'min-w-[44rem]', 'w-32', 'w-28', 'w-40', 'overflow-x-auto', 'inline-flex', 'max-w-full', 'items-center', 'gap-1', 'shrink-0', 'invisible', 'size-3', 'pr-3', 'text-left', 'text-right', 'flex-wrap', 'truncate']);
const mocks = {
	'$app/navigation': 'export const goto = async () => {};',
	'$app/stores': "import { writable } from 'svelte/store'; export const page = writable({url: new URL(window.location.href)});",
	'$lib/constants': 'export const WEBUI_API_BASE_URL = "/api/v1", APP_NAME = "Library";',
	'$lib/utils': 'export const formatFileSize = String;',
	'svelte-sonner': 'export const toast = { error: console.error, success() {} };',
	'lucide-svelte': `export {default as List} from 'lucide-svelte/icons/list';
		export {default as ListTree} from 'lucide-svelte/icons/list-tree';
		export {default as Paperclip} from 'lucide-svelte/icons/paperclip';
		export {default as Waypoints} from 'lucide-svelte/icons/waypoints';`
};
const realComponents = new Set([
	'LibraryCatalog.svelte', 'LibraryGroup.svelte', 'LibraryKeywordGraph.svelte', 'LibraryWeekPeriod.svelte', 'LibraryTimeline.svelte', 'LibraryDayHeader.svelte',
	'LibraryListToolbar.svelte', 'LibraryTagFilter.svelte', 'LibraryTagList.svelte', 'LibraryViewToggle.svelte',
	'Badge.svelte', 'Checkbox.svelte', 'MultiSelect.svelte', 'SegmentedControl.svelte', 'Selector.svelte', 'Tooltip.svelte'
]);
const stubs = {
	'Modal.svelte': '<script>export let show=false;</script>{#if show}<div role="dialog"><slot /></div>{/if}',
	'LibraryGraph.svelte': '<script>export let scope={};export let paperIds=[];</script><div data-test-graph-scope={JSON.stringify(scope)}></div>',

	'LibraryGroupAnalysis.svelte': '<script module>export const openAnalysis = () => {};</script>',
	'LibraryGroupLog.svelte': '<script module>export const logFieldLabels = {}; export const logValue = String;</script>',
	'LibrarySupplementBadge.svelte': '<script module>export const summarize = () => {};</script>',
	'LibraryOutputFields.svelte': '<script module>export const authorMarks = () => [];</script>',
	'LibraryOutputTag.svelte': '<script module>export const outputRoleLabels = {};</script>'
};
const bundle = await build({
	absWorkingDir: repo, bundle: true, write: false, format: 'iife', platform: 'browser', conditions: ['svelte'],
	stdin: { resolveDir: repo, contents: `import Group from './src/lib/components/library/LibraryGroup.svelte';
		import Catalog from './src/lib/components/library/LibraryCatalog.svelte';
		import Graph from './src/lib/components/library/LibraryKeywordGraph.svelte';
		import {getInstanceByDom} from './src/lib/utils/echarts';
		import {writable} from 'svelte/store';
		const context = new Map([['i18n', writable({language:'en', t:(key='',args={})=>key.replace(/{{(\\w+)}}/g,(_,name)=>args[name] ?? '')})]]);
		window.mountGroup = () => {
			window.groupScreen = new Group({target:document.querySelector('#group'),context,props:{groupId:'lab',initialTab:'members'}});
		};
		window.mountCatalog = () => new Catalog({target:document.querySelector('#catalog'),context,props:{loadGroups:async () => {}}});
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
members.push({name:'Graduate',user_id:'graduate',email:'graduate@example.test',role:'member',profile:{identity:'PhD',status:'alumni'},contributions:{shares:7,topics:[],last_shared_at:null}});
const keywords = ['Alpha','Beta','Gamma','Delta'].map((name,index) => ({name,translation:'',count:index + 1}));
const edges = [{source:'Alpha',target:'Beta',count:2}];
const labPapers = [
	{id:'alpha', title:'Alpha bibliography', tags:['Methods'], shared_day:'2026-11-20'},
	{id:'beta', title:'Beta spectroscopy', tags:['Results'], shared_day:'2026-11-18'},
	{id:'gamma', title:'Gamma experiments', tags:['October'], shared_day:'2026-10-26'},
	{id:'delta', title:'Delta experiments', tags:['October'], shared_day:'2026-10-02'}
];
const otherPapers = [{id:'other', bib:{article_type:'review'}, title:'Other lab manuscript', tags:['Other'], shared_day:'2026-11-15'}];
const resultPaper = {id:'search', title:'Matched bibliography', tags:['Methods']};
const stalePaper = {id:'stale', title:'Outdated search result', tags:['Results']};
const personalDays = [{day:'2026-11-20', count:30}, {day:'2026-10-26', count:41}, {day:'2026-10-02', count:13}];
const shareResponse = (catalog, items, group) => ({
	items:items.map(paper => ({group_id:group, version:1, created_at:1795132800, shared_day:'2026-11-20', ...paper})),
	total:items.length,
	article_types:[...new Set(catalog.map(paper => paper.bib?.article_type).filter(Boolean))],
	tags:catalog.flatMap(paper => paper.tags.map(name => ({name,count:1}))),
	day_counts:Object.fromEntries(items.map(paper => [paper.shared_day ?? '2026-11-20', 1]))
});
const browser = await launchChromium();
try {
	const page = await browser.newPage({viewport:{width:1000,height:700}});
	const errors = [];
	const shareRequests = [];
	const articleRequests = [];
	const memberPeriods = [];
	const holdResponses = new Map();
	const holdResponse = query => {
		const hold = {received:Promise.withResolvers(), release:Promise.withResolvers(), done:Promise.withResolvers()};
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
				<main id="graph"></main><main id="group"></main><main id="catalog"></main>`});
			case '/api/v1/library/folders': return route.fulfill({json:{root_id:'root',items:[]}});
			case '/api/v1/library/tags':
			case '/api/v1/library/jobs': return route.fulfill({json:{items:[]}});
			case '/api/v1/library/papers': {
				articleRequests.push({scope:'personal',type:url.searchParams.get('article_type')});
				const page = Number(url.searchParams.get('page'));
				const items = Array.from({length:page === 3 ? 24 : 30}, (_, index) => ({id:`personal-${page}-${index}`}));
				return route.fulfill({json:{items,total:84,article_types:['research','review'],days:url.searchParams.get('timeline') === 'true' ? personalDays : []}});
			}
			case '/api/v1/library/groups/lab': return route.fulfill({json:{id:'lab',name:'Research group',role:'manager',can_share:true}});
			case '/api/v1/library/groups/other': return route.fulfill({json:{id:'other',name:'Other group',role:'member',can_share:true}});
			case '/api/v1/library/groups/lab/shares':
			case '/api/v1/library/groups/other/shares': {
				const group = url.pathname.split('/').at(-2);
				const query = url.searchParams.get('query') ?? '';
				const tags = url.searchParams.getAll('tags');
				shareRequests.push({group, query, tags});
				articleRequests.push({scope:group,type:url.searchParams.get('article_type')});
				const hold = holdResponses.get(query);
				if (hold) {
					hold.received.resolve();
					await hold.release.promise;
				}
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
				memberPeriods.push(url.searchParams.get('period'));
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
	assert.equal(await page.getByRole('button', {name:'This week', exact:true}).getAttribute('aria-pressed'), 'true');
	assert.equal(await page.getByRole('button', {name:'Last 2 weeks', exact:true}).count(), 0);
	assert.equal(await rows.filter({hasText:'Graduate'}).count(), 0);
	const alumniToggle = page.getByRole('checkbox', {name:'Show alumni', exact:true});
	await alumniToggle.check();
	assert.equal(await rows.filter({hasText:'Graduate'}).count(), 1);
	await alumniToggle.uncheck();
	assert.equal(await rows.filter({hasText:'Graduate'}).count(), 0);
	const lastWeek = page.getByRole('button', {name:'Last week', exact:true});
	await Promise.all([
		page.waitForResponse(response => response.url().endsWith('/members?period=last_week'), {timeout:5000}),
		lastWeek.click()
	]);
	assert.equal(await lastWeek.getAttribute('aria-pressed'), 'true');
	assert.deepEqual(memberPeriods, ['1w', 'last_week']);
	const order = () => rows.locator('td:first-child .truncate').allTextContents();
	const columns = () => page.locator('#group thead th').evaluateAll(cells => cells.map(cell => {const {left,width}=cell.getBoundingClientRect();return [left - cell.closest('table').getBoundingClientRect().left,width];}));
	let columnBounds = await columns();
	const checkSort = async (name, direction, expected) => {
		assert.equal(await page.getByRole('columnheader', {name}).getAttribute('aria-sort'), direction);
		assert.deepEqual(await order(), expected);
		assert.deepEqual(await columns(), columnBounds, 'Sorting must preserve column boundaries');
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
	for (const width of [390, 1440]) {
		await page.setViewportSize({width,height:700});
		columnBounds = await columns();
		for (const name of ['Name','Identity','Shared paper count','Top topics','Last share']) {
			await clickSort(name);
			assert.deepEqual(await columns(),columnBounds, `Stable columns at ${width}px: ${name}`);
			await clickSort(name);
			assert.deepEqual(await columns(),columnBounds);
		}
		const layout = await page.locator('#group table').evaluate(table => ({table:table.getBoundingClientRect().width,container:table.parentElement.getBoundingClientRect().width,layout:getComputedStyle(table).tableLayout,overflow:getComputedStyle(table.parentElement).overflowX}));
		assert.equal(layout.layout,'fixed');
		assert.equal(layout.overflow,'auto');
		assert.ok(layout.container <= width);
		assert.equal(await page.getByRole('columnheader',{name:'Name',exact:true}).evaluate(cell=>getComputedStyle(cell).textAlign),'left');
		assert.equal(await page.getByRole('columnheader',{name:'Identity',exact:true}).evaluate(cell=>getComputedStyle(cell).textAlign),'left');
		assert.equal(await page.getByRole('columnheader',{name:'Shared paper count',exact:true}).evaluate(cell=>getComputedStyle(cell).textAlign),'left');
		assert.equal(await rows.first().locator('td').nth(2).evaluate(cell=>getComputedStyle(cell).textAlign),'left');
	}
	await page.setViewportSize({width:1000,height:700});
	columnBounds = await columns();
	console.log('PASS: all member sorting preserves every column boundary at desktop and 390px; narrow overflow stays inside the existing table container');

	await page.evaluate(({keywords,edges}) => window.mountGraph(keywords, edges), {keywords,edges});
	await page.waitForFunction(() => window.chart()?.getOption()?.series?.[0]?.data?.length === 4, null, {timeout:5000});
	const keywordCenter = name => page.evaluate(name => {
			const chart = window.chart();
			const data = chart.getModel().getSeriesByIndex(0).getData();
			const index = data.indexOfName(name);
			const symbol = data.getItemGraphicEl(index).getSymbolPath();
			const rect = symbol.getBoundingRect().clone();
			rect.applyTransform(symbol.getComputedTransform());
			const container = chart.getDom().getBoundingClientRect();
			return {x:container.x + rect.x + rect.width / 2, y:container.y + rect.y + rect.height / 2};
		}, name);
	const clickNode = async keyword => {
		const point = await keywordCenter(keyword);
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
	const alpha = await keywordCenter('Alpha');
	await page.mouse.move(alpha.x, alpha.y);
	assert.ok(await page.evaluate(() => !window.chart().getOption().tooltip?.length));
	await clickNode('Alpha');
	await checkSelection('Alpha · 1',[1,1,.22,.22]);
	await page.mouse.move(900, 650);
	await page.waitForFunction(() => window.graphColors().node === '#3b82f6', null, {timeout:5000});
	const light = await page.evaluate(() => window.graphColors());
	assert.deepEqual(light, {text:light.cssText,node:'#3b82f6',outline:'#3b82f6',outlineWidth:2,edge:'#cbd5e1',cssText:light.cssText});
	await page.evaluate(() => document.documentElement.classList.add('dark'));
	await page.waitForFunction(() => window.graphColors().node === '#60a5fa', null, {timeout:5000});
	const dark = await page.evaluate(() => window.graphColors());
	assert.deepEqual(dark, {text:dark.cssText,node:'#60a5fa',outline:'#93c5fd',outlineWidth:2,edge:'#94a3b8',cssText:dark.cssText});
	assert.notEqual(dark.text, light.text);
	await checkSelection('Alpha · 1',[1,1,.22,.22]);
	await checkSort('Last share','ascending',['Amir','Carmen','Daria','Berta']);
	await page.evaluate(() => document.documentElement.classList.remove('dark'));
	await page.waitForFunction(() => window.graphColors().node === '#3b82f6', null, {timeout:5000});
	assert.deepEqual(await page.evaluate(() => window.graphColors()), light);
	await checkSelection('Alpha · 1',[1,1,.22,.22]);
	await checkSort('Last share','ascending',['Amir','Carmen','Daria','Berta']);
	console.log('PASS: live dark and light canvas colors preserve keyword lock and member sort');
	await clickNode('Gamma');
	await checkSelection('Gamma · 3',[.22,.22,1,.22]);
	await clickNode('Gamma');
	await checkClear();
	await clickNode('Alpha');
	await checkSelection('Alpha · 1',[1,1,.22,.22]);
	const graph = await page.locator('#graph [role=img]').boundingBox();
	await page.mouse.click(graph.x + 10, graph.y + 60);
	await checkClear();
	await clickNode('Beta');
	await checkSelection('Beta · 2',[1,1,.22,.22]);
	await clear.click();
	await checkClear();
	await clickNode('Gamma');
	await checkSelection('Gamma · 3',[.22,.22,1,.22]);
	await page.mouse.click(900, 650);
	await checkClear();
	await clickNode('Gamma');
	await checkSelection('Gamma · 3',[.22,.22,1,.22]);
	await page.keyboard.press('Escape');
	await checkClear();
	await clickNode('Gamma');
	await checkSelection('Gamma · 3',[.22,.22,1,.22]);
	await page.evaluate(remaining => window.keywordGraph.$set({keywords:remaining}), keywords.filter(keyword => keyword.name !== 'Gamma'));
	await checkClear();
	console.log('PASS: keyword hover has no tooltip; selection clears by node, background, click outside, button, Escape, and data update');

	await page.getByRole('button',{name:'Papers',exact:true}).click();
	await page.getByRole('button',{name:'Timeline',exact:true}).click();
	const timeline = page.locator('#group').getByRole('navigation', {name:'Timeline', exact:true});
	const october = timeline.getByRole('button', {name:'Oct 2026', exact:true});
	const october26 = timeline.getByRole('button', {name:'2026-10-26 · 1 papers', exact:true});
	await october.waitFor({timeout:5000});
	assert.equal(await october.getAttribute('aria-expanded'), 'false');
	assert.equal(await october.locator('span').nth(1).innerText(), '2');
	await october.click();
	assert.equal(await october.getAttribute('aria-expanded'), 'true');
	await october26.click();
	await page.waitForFunction(() => document.querySelector('[data-date="2026-10-26"]')?.getAttribute('aria-current') === 'date');
	await october.click();
	assert.equal(await october.getAttribute('aria-expanded'), 'false');
	assert.equal(await october.locator('span').nth(1).innerText(), '2');
	console.log('PASS: group timeline month total stays visible during collapse, expansion and date selection');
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
	await slow.received.promise;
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

	await page.evaluate(() => { window.mountCatalog(); });
	const catalog = page.locator('#catalog');
	await Promise.all([
		page.waitForResponse(response => new URL(response.url()).searchParams.get('timeline') === 'true', {timeout:5000}),
		catalog.getByRole('button', {name:'Timeline', exact:true}).click()
	]);
	const personalOctober = catalog.getByRole('button', {name:'Oct 2026', exact:true});
	await personalOctober.waitFor({timeout:5000});
	assert.equal(await personalOctober.getAttribute('aria-expanded'), 'false');
	assert.equal(await personalOctober.locator('span').nth(1).innerText(), '54');
	assert.deepEqual(errors, []);
	console.log('PASS: the personal timeline shows the full 54-paper month on a 30-paper page');
	await catalog.getByRole('combobox',{name:'Article type'}).click();
	await Promise.all([page.waitForResponse(response => new URL(response.url()).searchParams.get('article_type') === 'review'),
		page.locator('[id="' + await catalog.getByRole('combobox',{name:'Article type'}).getAttribute('aria-controls') + '"]').getByRole('option',{name:'Review article',exact:true}).click()]);
	assert.deepEqual(articleRequests.at(-1),{scope:'personal',type:'review'});
	const groupView = page.locator('#group');
	await groupView.getByRole('combobox',{name:'Article type'}).click();
	await Promise.all([page.waitForResponse(response => response.url().includes('/groups/other/shares') && new URL(response.url()).searchParams.get('article_type') === 'review'),
		page.locator('[id="' + await groupView.getByRole('combobox',{name:'Article type'}).getAttribute('aria-controls') + '"]').getByRole('option',{name:'Review article',exact:true}).click()]);
	assert.deepEqual(articleRequests.at(-1),{scope:'other',type:'review'});
	assert.equal(await groupView.locator('span.rounded-md').filter({hasText:/^Review article$/}).count(),1);
	assert.deepEqual(errors, []);
	console.log('PASS: personal and group article type selectors preserve the actual type independently of topic tags');

	await catalog.getByRole('button',{name:'Graph',exact:true}).click();
	const graphDialog = page.getByRole('dialog');
	assert.equal(JSON.parse(await graphDialog.locator('[data-test-graph-scope]').getAttribute('data-test-graph-scope')).article_type,'review');
	await graphDialog.getByRole('button',{name:'Close',exact:true}).click();
	await groupView.getByRole('button',{name:'Graph',exact:true}).click();
	assert.equal(JSON.parse(await page.locator('[data-test-graph-scope]').getAttribute('data-test-graph-scope')).article_type,'review');
	assert.deepEqual(errors, []);
	console.log('PASS: opening personal and group graphs preserves the selected article type');

} finally {
	await browser.close();
}
