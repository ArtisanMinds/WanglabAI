<script lang="ts">
	import { getContext, onMount, onDestroy } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { Download, Plus, Search } from 'lucide-svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import MultiSelect from '$lib/components/common/MultiSelect.svelte';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';
	import LibraryModelSettings from './LibraryModelSettings.svelte';
	import { libraryTaskError } from '$lib/utils/library';
	import { listPapers, getLibrarySettings, listLibraryResearch, getLibraryResearch, createLibraryResearch, cancelLibraryJob,
		type LibraryPaper, type LibrarySettings, type LibraryResearch, type LibraryCitation } from '$lib/apis/library';
	export let paper: LibraryPaper | null = null;
	const i18n = getContext<Writable<I18n>>('i18n');
	let settings: LibrarySettings | null = null;
	let paperIds: string[] = paper ? [paper.id] : [];
	let available: LibraryPaper[] = paper ? [paper] : [];
	let query = '';
	let question = '';
	let kind: 'report' | 'compare' = 'report';
	let history: LibraryResearch[] = [];
	let selected: LibraryResearch | null = null;
	let tab: 'report' | 'graph' | 'sources' = 'report';
	let loading = true;
	let starting = false;
	let error = '';
	let disposed = false;
	let poll: ReturnType<typeof setTimeout> | null = null;
	let searchTimer: ReturnType<typeof setTimeout> | null = null;
	let searchController: AbortController | null = null;
	$: result = selected?.result;
	$: active = selected && ['queued', 'running'].includes(selected.status);
	$: options = available.map((item) => ({ value: item.id, label: item.title }));
	$: report = result?.title ? formatReport() : '';
	$: graph = result?.graph ? formatGraph() : '';
	const viewer = (citation: Pick<LibraryCitation, 'paper_id' | 'page'>) => `/library/papers/${encodeURIComponent(citation.paper_id)}?page=${citation.page}`;
	function cite(text: string) {
		return text.replace(/\[(S\d+)\]/g, (match, label) => {
			const citation = result?.citations?.find((item) => item.label === label);
			return citation ? `[${label}](${viewer(citation)})` : match;
		});
	}
	function formatReport() {
		if (!result) return '';
		const parts = [result.summary ?? '', ...(result.sections ?? []).map((section) => `## ${section.title}\n\n${section.content}`)];
		if (result.comparisons?.length) {
			parts.push(`## ${$i18n.t('Comparison')}`);
			const dimensions = [['question', 'Research question'], ['method', 'Method'], ['data', 'Data'], ['findings', 'Findings'], ['limitations', 'Limitations']];
			const cell = (text: string) => text.replace(/\|/g, '\\|').replace(/\n/g, ' ');
			const rows = (result.coverage ?? []).map((paper) => `| ${cell(paper.title)} | ${dimensions.map(([dimension]) => {
				const entry = result?.comparisons?.find((item) => item.paper_id === paper.paper_id && item.dimension === dimension);
				return cell(entry?.status === 'supported' && entry.content ? entry.content : $i18n.t('No supporting evidence'));
			}).join(' | ')} |`);
			parts.push(`| ${$i18n.t('Papers')} | ${dimensions.map(([, label]) => $i18n.t(label)).join(' | ')} |\n| ${dimensions.map(() => '---').concat('---').join(' | ')} |\n${rows.join('\n')}`);
		}
		if (result.timeline?.length) parts.push(`## ${$i18n.t('Timeline')}\n\n${result.timeline.map((item) => `- **${item.year}** · ${item.title}`).join('\n')}`);
		if (result.gaps?.length) parts.push(`## ${$i18n.t('Evidence gaps')}\n\n${result.gaps.map((item) => `- ${item}`).join('\n')}`);
		if (result.next_questions?.length) parts.push(`## ${$i18n.t('Further questions')}\n\n${result.next_questions.map((item) => `- ${item}`).join('\n')}`);
		return cite(parts.filter(Boolean).join('\n\n'));
	}
	function formatGraph() {
		if (!result?.graph) return '';
		const { entities, relations } = result.graph;
		const names = new Map(entities.map((item, index) => [item.id, `n${index}`]));
		const label = (text: string) => text.replace(/["<>\n\r]/g, ' ').replace(/`/g, "'");
		const nodes = entities.map((item) => `${names.get(item.id)}["${label(item.label)}"]`);
		const edges = relations.filter((item) => names.has(item.source) && names.has(item.target)).map((item) => `${names.get(item.source)} -->|"${label(item.predicate)}"| ${names.get(item.target)}`);
		return `\`\`\`mermaid\ngraph TD\n${[...nodes, ...edges].join('\n')}\n\`\`\``;
	}
	async function searchPapers() {
		searchController?.abort(); const controller = new AbortController(); searchController = controller;
		try {
			const response = await listPapers(localStorage.token, query, 1, controller.signal);
			if (!controller.signal.aborted) available = Array.from(new Map([...available.filter((item) => paperIds.includes(item.id)), ...response.items].map((item) => [item.id, item])).values());
		} catch (reason) { if (!controller.signal.aborted) error = reason instanceof Error ? reason.message : String(reason); }
	}
	function scheduleSearch() { if (searchTimer) clearTimeout(searchTimer); searchTimer = setTimeout(searchPapers, 250); }
	function keep(job: LibraryResearch) { history = [job, ...history.filter((item) => item.id !== job.id)]; }
	function watch() {
		if (poll) clearTimeout(poll); poll = null;
		if (selected && ['queued', 'running'].includes(selected.status)) poll = setTimeout(refresh, 2000);
	}
	async function refresh() {
		if (!selected || disposed) return;
		const id = selected.id;
		try {
			const job = await getLibraryResearch(localStorage.token, id);
			if (disposed || selected?.id !== id) return;
			selected = job; keep(job); error = ''; watch();
		} catch (reason) { if (!disposed) { error = reason instanceof Error ? reason.message : String(reason); poll = setTimeout(refresh, 5000); } }
	}
	async function start() {
		starting = true; error = '';
		try {
			selected = await createLibraryResearch(localStorage.token, { paper_ids: paperIds, question: question.trim(), kind, model_id: settings?.index_model_id });
			keep(selected); tab = 'report'; watch();
		} catch (reason) { error = reason instanceof Error ? reason.message : String(reason); }
		finally { starting = false; }
	}
	function open(job: LibraryResearch | null) { selected = job; error = ''; tab = 'report'; watch(); }
	async function cancel() { if (selected) { try { await cancelLibraryJob(localStorage.token, selected.id); await refresh(); } catch (reason) { error = reason instanceof Error ? reason.message : String(reason); } } }
	function download() {
		const sources = (result?.citations ?? []).map((item) => `- [${item.label}] ${item.title}, ${$i18n.t('Page')} ${item.page}: ${location.origin}${viewer(item)}`).join('\n');
		const url = URL.createObjectURL(new Blob([`# ${result?.title ?? ''}\n\n${report}\n\n## ${$i18n.t('Sources')}\n\n${sources}`], { type: 'text/markdown;charset=utf-8' }));
		const link = document.createElement('a'); link.href = url; link.download = `${result?.title || 'research'}.md`; link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
	}
	onMount(() => { void (async () => {
		try {
			const [preferences, saved] = await Promise.all([getLibrarySettings(localStorage.token), listLibraryResearch(localStorage.token, paper?.id), searchPapers()]);
			if (disposed) return; settings = preferences; history = saved.items;
			selected = history.find((item) => ['queued', 'running'].includes(item.status)) ?? history[0] ?? null; watch();
		} catch (reason) { error = reason instanceof Error ? reason.message : String(reason); }
		finally { loading = false; }
	})(); });
	onDestroy(() => { disposed = true; if (poll) clearTimeout(poll); if (searchTimer) clearTimeout(searchTimer); searchController?.abort(); });
</script>

<div class="space-y-4 p-4 text-sm">
	{#if loading}<div class="flex justify-center py-8"><Spinner /></div>{:else}
		{#if history.length}<div class="flex flex-wrap gap-2"><button class="flex items-center gap-1 rounded-lg px-2 py-1 text-xs hover:bg-gray-100 dark:hover:bg-gray-850" on:click={() => open(null)}><Plus size={14} />{$i18n.t('New research')}</button>{#each history as item (item.id)}<button class="max-w-48 truncate rounded-lg px-2 py-1 text-xs hover:bg-gray-100 dark:hover:bg-gray-850" aria-pressed={selected?.id === item.id} on:click={() => open(item)}>{item.result?.title || item.question || $i18n.t('Research')}</button>{/each}</div>{/if}
		{#if error}<p class="text-xs text-red-500" role="alert">{$i18n.t(error)}</p>{/if}
		{#if selected}
			{#if active}<div class="flex items-center gap-2 py-3 text-gray-500"><Spinner className="size-4" /><span>{$i18n.t('Analyzing your papers')}{#if result?.total} {result.completed ?? 0} / {result.total}{/if}</span><button class="ml-auto text-xs" on:click={cancel}>{$i18n.t('Cancel')}</button></div>
			{:else if selected.status === 'failed' || selected.status === 'cancelled'}<div class="space-y-3"><p class="text-gray-500">{$i18n.t(selected.status === 'cancelled' ? 'Cancelled' : libraryTaskError(selected.error))}</p><button class="rounded-lg bg-gray-100 px-3 py-2 dark:bg-gray-850" on:click={() => { paperIds = selected?.paper_ids ?? paperIds; question = selected?.question ?? question; open(null); }}>{$i18n.t('Retry')}</button></div>
			{/if}
			{#if result?.title}
				<div class="flex items-start justify-between gap-3"><h2 class="font-semibold">{result.title}</h2><button class="shrink-0 rounded-lg p-1.5 hover:bg-gray-100 dark:hover:bg-gray-850" aria-label={$i18n.t('Download report')} on:click={download}><Download size={16} /></button></div>
				<SegmentedControl><button aria-pressed={tab === 'report'} on:click={() => tab = 'report'}>{$i18n.t('Report')}</button>{#if result.graph?.relations.length}<button aria-pressed={tab === 'graph'} on:click={() => tab = 'graph'}>{$i18n.t('Relationships')}</button>{/if}<button aria-pressed={tab === 'sources'} on:click={() => tab = 'sources'}>{$i18n.t('Sources')}</button></SegmentedControl>
				{#if tab !== 'sources'}
					{#await import('$lib/components/chat/Messages/Markdown.svelte')}<Spinner className="size-4" />{:then module}<svelte:component this={module.default} content={tab === 'graph' ? graph : report} preview={true} />{/await}
					{#if tab === 'graph'}{#each result.graph?.relations ?? [] as relation (relation.id)}<div class="border-t border-gray-100 pt-3 dark:border-gray-850"><p class="text-xs">{result.graph?.entities.find((item) => item.id === relation.source)?.label} — {relation.predicate} — {result.graph?.entities.find((item) => item.id === relation.target)?.label}</p><div class="mt-1 flex flex-wrap gap-2">{#each relation.evidence as evidence}<a class="text-xs text-blue-600 dark:text-blue-400" href={viewer(evidence)} target="_blank" rel="noopener noreferrer">{$i18n.t('Page')} {evidence.page}</a>{/each}</div></div>{/each}{/if}
				{:else}
					{#each result.citations ?? [] as citation (citation.label)}<a href={viewer(citation)} target="_blank" rel="noopener noreferrer" class="block space-y-2 border-b border-gray-100 pb-3 dark:border-gray-850"><div class="flex items-start gap-2 font-medium"><span class="text-gray-400">[{citation.label}]</span><span class="min-w-0 flex-1">{citation.title}</span><span class="shrink-0 text-xs text-gray-500">{$i18n.t('Page')} {citation.page}</span></div><p class="line-clamp-5 whitespace-pre-wrap text-xs leading-relaxed text-gray-500">{citation.text}</p></a>{/each}
					{#if result.bibliography?.length}<details><summary class="cursor-pointer text-xs text-gray-500">{$i18n.t('Bibliography')}</summary>{#each result.bibliography as item}<p class="mt-2 text-xs">{item.authors?.join(', ')}{#if item.year} ({item.year}){/if} {item.title}</p>{/each}</details>{/if}
					{#if result.coverage?.length}<details><summary class="cursor-pointer text-xs text-gray-500">{$i18n.t('Evidence coverage')}</summary>{#each result.coverage as item}<p class="mt-2 text-xs text-gray-500">{item.title} · {$i18n.t('{{selected}} of {{total}} passages', { selected: item.selected_blocks, total: item.total_blocks })}</p>{/each}</details>{/if}
				{/if}
			{/if}
		{:else}
			<div class="space-y-2"><div class="flex items-center justify-between"><span>{$i18n.t('Papers')}</span><span class="text-xs text-gray-500">{paperIds.length} / 10</span></div><div class="flex items-center gap-2 rounded-lg bg-gray-50 px-2 dark:bg-gray-850"><Search size={14} class="text-gray-400" /><input class="min-w-0 flex-1 bg-transparent py-2 text-xs outline-none" bind:value={query} on:input={scheduleSearch} placeholder={$i18n.t('Search papers')} /></div><MultiSelect bind:value={paperIds} {options} placeholder={$i18n.t('Select papers')} className="w-full rounded-lg border border-gray-100 px-3 py-2 dark:border-gray-800" />{#if paperIds.length > 10}<p class="text-xs text-red-500">{$i18n.t('Select up to 10 papers')}</p>{/if}</div>
			<SegmentedControl><button aria-pressed={kind === 'report'} on:click={() => kind = 'report'}>{$i18n.t('Research report')}</button><button aria-pressed={kind === 'compare'} on:click={() => kind = 'compare'}>{$i18n.t('Compare papers')}</button></SegmentedControl>
			<textarea class="min-h-28 w-full resize-y rounded-xl bg-gray-50 p-3 outline-none dark:bg-gray-850" bind:value={question} maxlength="4000" aria-label={$i18n.t('Research question')} placeholder={$i18n.t('What would you like to investigate? Leave blank for an overview.')}></textarea>
			<LibraryModelSettings bind:value={settings} embedded purpose="research" disabled={starting || paperIds.length < (kind === 'compare' ? 2 : 1) || paperIds.length > 10} onStart={start} />
		{/if}
	{/if}
</div>
