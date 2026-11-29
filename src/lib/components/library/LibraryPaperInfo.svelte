<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext, onMount } from 'svelte';
	import { toast } from 'svelte-sonner';
	import { v4 as uuidv4 } from 'uuid';
	import dayjs from 'dayjs';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Selector from '$lib/components/common/Selector.svelte';
	import Tags from '$lib/components/common/Tags.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';
	import Trash from '$lib/components/icons/GarbageBin.svelte';
	import Download from '$lib/components/icons/ArrowDownTray.svelte';
	import LibraryAuthors from './LibraryAuthors.svelte';
	import LibraryTagEditor from './LibraryTagEditor.svelte';
	import ChevronLeft from '$lib/components/icons/ChevronLeft.svelte';
	import ChevronRight from '$lib/components/icons/ChevronRight.svelte';
	import Plus from '$lib/components/icons/Plus.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';
	import Clipboard from '$lib/components/icons/Clipboard.svelte';
	import ArrowPath from '$lib/components/icons/ArrowPath.svelte';
	import { ChevronDown, ChevronUp } from 'lucide-svelte';
	import { copyToClipboard } from '$lib/utils';
	import {
		citationFormats, exportCitations, getPaper, libraryArticleTypes,
		getRelatedPapers, saveBibliography, updatePaper, getPaperCitation, refreshBibliography,
		getGroupShare, getGroupShareCitation, exportGroupShareCitation, updateGroupShare, submitShareRequest,
		type LibraryArticleType, type LibraryAuthor, type LibraryCitationCounts, type LibraryBib, type LibraryPaper,
		type LibraryRelatedPaper, type LibraryGroupShare
	} from '$lib/apis/library';
	import { authorAffiliations, authorName, cleanLibraryDoi, libraryKeywords, libraryPaperTags } from '$lib/utils/library';
	const i18n = getContext<Writable<I18n>>('i18n');

	export let paperId = '';
	export let shareId = '';
	export let onSaved: (paper: LibraryPaper) => void = () => {};
	export let onShareSaved: (share: LibraryGroupShare) => void = () => {};
	export let compact = false;
	const itemTypes = [['journalArticle', 'Journal article'], ['conferencePaper', 'Conference paper'], ['preprint', 'Preprint'], ['bookSection', 'Book section'], ['book', 'Book'], ['thesis', 'Thesis'], ['report', 'Report'], ['other', 'Other']];
	const formatLabels: Record<string, string> = { bibtex: 'BibTeX', ris: 'RIS', csljson: 'CSL JSON', gbt7714: 'GB/T 7714', apa: 'APA' };
	let paper: LibraryPaper | null = null;
	let share: (LibraryGroupShare & { can_edit: boolean }) | null = null;
	let bib: LibraryBib = {};
	let originalShareBib: LibraryBib = {};
	let title = '';
	let authors: LibraryAuthor[] = [];
	let editing = -1;
	let editingFunding = -1;
	let monthInput: HTMLInputElement;
	let citations: Record<string, string> = {};
	let keywordsZh: { name: string }[] = [];
	let keywordsEn: { name: string }[] = [];
	let tags: string[] = [];
	let related: { cites: LibraryRelatedPaper[]; cited_by: LibraryRelatedPaper[]; references: number } | null = null;
	let busy = '';
	let dirty = false;
	let format: (typeof citationFormats)[number] = 'bibtex';

	function apply(value: LibraryPaper) {
		paper = value; bib = structuredClone((value.metadata?.bib ?? {}) as LibraryBib); bib.doi = cleanLibraryDoi(bib.doi);
		title = value.title;
		tags = libraryPaperTags(value);
		fill(bib); editingFunding = -1; dirty = false;
	}
	function fill(value: LibraryBib) {
		const identities = new Set<string>();
		authors = structuredClone(value.authors ?? []).map((author) => {
			const id = author.id && !identities.has(author.id) ? author.id : uuidv4(); identities.add(id);
			return { ...author, id, affiliation: authorAffiliations(author, value.affiliations) };
		}); editing = -1;
		const keywords = libraryKeywords(value);
		keywordsZh = keywords.zh.map((name) => ({ name }));
		keywordsEn = keywords.en.map((name) => ({ name }));
	}
	function collect(): LibraryBib {
		const zh = keywordsZh.map((item) => item.name), en = keywordsEn.map((item) => item.name);
		const chinese = bib.language?.toLowerCase().startsWith('zh') ?? Boolean((bib.keywords ?? []).some((term) => /[㐀-鿿]/.test(term)));
		const legacy = !bib.language || /^(zh|en)/i.test(bib.language) ? { keywords: chinese ? zh : en, keywords_translation: chinese ? en : zh } : {};
		return {
			...bib, title, doi: cleanLibraryDoi(bib.doi),
			authors: authors.filter((author) => authorName(author).trim()).map((author) => ({
				...author, name: authorName(author).trim(), affiliation: (author.affiliation ?? []).map((item) => item.trim()).filter(Boolean)
			})),
			keywords_zh: zh, keywords_en: en, ...legacy,
			categories: [],
			year: bib.year ? Number(bib.year) : null, month: bib.month ? Number(bib.month) : null
		};
	}
	const message = (reason: unknown) => $i18n.t(reason instanceof Error ? reason.message : String(reason));
	async function run(name: string, work: () => Promise<void>) {
		if (busy) return;
		busy = name;
		try { await work(); } catch (reason) { toast.error(message(reason)); } finally { busy = ''; }
	}
	function applyShare(record: LibraryGroupShare & { can_edit: boolean }) {
		share = record;
		bib = structuredClone(record.bib ?? {});
		bib.doi = cleanLibraryDoi(bib.doi);
		title = record.title;
		tags = [...record.tags];
		fill(bib); editingFunding = -1; dirty = false;
		originalShareBib = structuredClone(collect());
	}
	async function persist() {
		if (paper && (JSON.stringify(tags) !== JSON.stringify(paper.tags) || bib.categories?.length)) await updatePaper(localStorage.token, paperId, { tags });
		const saved = await saveBibliography(localStorage.token, paperId, collect());
		apply(saved); onSaved(saved);
	}
	const save = () => run('save', async () => {
		if (share) {
			const value = collect();
			const fields = ['title', 'title_translation', 'item_type', 'article_type', 'doi', 'venue', 'venue_short',
				'year', 'month', 'volume', 'issue', 'pages', 'authors', 'funding', 'abstract', 'url',
				'keywords_zh', 'keywords_en'] as const;
			const patch = Object.fromEntries(fields.filter(field =>
				JSON.stringify(value[field] ?? '') !== JSON.stringify(originalShareBib[field] ?? '')
			).map(field => [field, value[field] ?? null]));
			const changes = {
				...(Object.keys(patch).length ? { bib: patch as LibraryBib } : {}),
				...(JSON.stringify(tags) !== JSON.stringify(share.tags) ? { tags } : {})
			};
			if (!Object.keys(changes).length) { dirty = false; return; }
			if (share.can_edit) {
				const updated = await updateGroupShare(localStorage.token, share.id, changes);
				applyShare({...updated, can_edit: true});
				onShareSaved(updated);
				void loadCitation();
				toast.success($i18n.t('Saved'));
			} else {
				await submitShareRequest(localStorage.token, share.id, {kind: 'metadata', changes});
				applyShare(share);
				toast.success($i18n.t('Share request submitted'));
			}
			return;
		}
		await persist(); toast.success($i18n.t('Saved')); void loadCitation();
	});
	// A DOI typed here is saved first, so the update fetches that paper's record.
	const refresh = () => run('refresh', async () => {
		if (!monthInput.reportValidity()) return;
		if (dirty) await persist();
		const result = await refreshBibliography(localStorage.token, paperId);
		apply(result.paper); onSaved(result.paper); void loadCitation();
		toast.success($i18n.t(result.changed.length ? 'Publication details updated' : result.found ? 'Publication details are up to date' : 'No publisher record was found; citation counts were checked'));
	});
	async function loadCitation() {
		try {
			const result = shareId ? await getGroupShareCitation(localStorage.token, shareId) : await getPaperCitation(localStorage.token, paperId);
			citations = result.formats;
		} catch { citations = {}; }
	}
	function changeAuthors(next: LibraryAuthor[], open = editing) { authors = next; editing = open; dirty = true; }
	function editAuthor(index: number, patch: Partial<LibraryAuthor>) {
		// A typed name replaces the given/family split of a publisher record.
		const named = 'name' in patch ? { given: undefined, family: undefined } : {};
		const affiliation = 'affiliation' in patch ? { affiliation_ids: undefined } : {};
		changeAuthors(authors.map((author, position) => position === index ? { ...author, ...named, ...affiliation, ...patch } : author));
	}
	function moveAuthor(index: number, offset: number) {
		const next = [...authors]; const [author] = next.splice(index, 1); next.splice(index + offset, 0, author);
		changeAuthors(next, index + offset);
	}
	function moveFunding(index: number, offset: number) {
		const next = [...(bib.funding ?? [])];
		const destination = index + offset;
		if (destination < 0 || destination >= next.length) return;
		[next[index], next[destination]] = [next[destination], next[index]];
		bib.funding = next;
		if (editingFunding === index) editingFunding = destination;
		else if (editingFunding === destination) editingFunding = index;
		dirty = true;
	}
	$: affiliations = [...new Set(authors.flatMap((author) => (author.affiliation ?? []).map((item) => item.trim()).filter(Boolean)))];
	$: counts = ((bib as LibraryBib & { citations?: LibraryCitationCounts }).citations ?? {}) as LibraryCitationCounts;
	const download = () => run('export', async () => {
		const { blob, name } = shareId ? await exportGroupShareCitation(localStorage.token, shareId, format) : await exportCitations(localStorage.token, [paperId], format);
		const url = URL.createObjectURL(blob); const anchor = document.createElement('a');
		anchor.href = url; anchor.download = name; anchor.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
	});
	onMount(() => run('load', async () => {
		if (shareId) {
			applyShare(await getGroupShare(localStorage.token, shareId));
		} else {
			const [value, relation] = await Promise.all([getPaper(localStorage.token, paperId), getRelatedPapers(localStorage.token, paperId).catch(() => null)]);
			apply(value);
			related = relation;
		}
		void loadCitation();
	}));
	const field = 'w-full rounded-lg bg-gray-50 px-3 py-1.5 text-sm outline-none dark:bg-gray-850';
</script>

{#if !paper && !share}<div class="flex justify-center py-10">{#if busy}<Spinner />{/if}</div>
{:else}
	<div class="pb-6">
	<form class="space-y-4 text-sm {compact ? 'p-4' : ''}" on:submit|preventDefault={save} on:input={() => dirty = true}>

		<section class="space-y-2" aria-label={$i18n.t('Author information')}>
			<h3 class="text-xs font-medium text-gray-500">{$i18n.t('Author information')}</h3>
			<LibraryAuthors {authors} {editing} affiliations={bib.affiliations} onSelect={(index) => editing = editing === index ? -1 : index}>
				<Tooltip content={$i18n.t('Add author')}><button type="button" class="author-chip text-gray-500" aria-label={$i18n.t('Add author')} on:click={() => changeAuthors([...authors, { id: uuidv4(), name: '', affiliation: [] }], authors.length)}><Plus className="size-3.5" /></button></Tooltip>
			</LibraryAuthors>
			{#if authors[editing]}
				{@const author = authors[editing]}
				<div class="space-y-2 rounded-lg border border-gray-100 p-2.5 dark:border-gray-850">
					<div class="flex items-center gap-1">
						<input class="{field} min-w-0 flex-1" value={authorName(author)} on:input={(event) => editAuthor(editing, { name: event.currentTarget.value })} maxlength="300" aria-label={$i18n.t('Name')} placeholder={$i18n.t('Name')} />
						<Tooltip content={$i18n.t('Move earlier')}><button type="button" class="author-tool" aria-label={$i18n.t('Move earlier')} disabled={editing === 0} on:click={() => moveAuthor(editing, -1)}><ChevronLeft className="size-3.5" /></button></Tooltip>
						<Tooltip content={$i18n.t('Move later')}><button type="button" class="author-tool" aria-label={$i18n.t('Move later')} disabled={editing === authors.length - 1} on:click={() => moveAuthor(editing, 1)}><ChevronRight className="size-3.5" /></button></Tooltip>
						<Tooltip content={$i18n.t('Remove author')}><button type="button" class="author-tool" aria-label={$i18n.t('Remove author')} on:click={() => changeAuthors(authors.filter((_, position) => position !== editing), -1)}><Trash className="size-3.5" /></button></Tooltip>
					</div>
					<div class="flex gap-1.5">
						<button type="button" class="author-toggle" aria-label={$i18n.t('First or co-first author')} aria-pressed={editing === 0 || !!author.co_first} on:click={() => editAuthor(editing, { co_first: !author.co_first || undefined })}>+</button>
						<button type="button" class="author-toggle" aria-label={$i18n.t('Corresponding')} aria-pressed={!!author.corresponding} on:click={() => editAuthor(editing, { corresponding: !author.corresponding || undefined })}>*</button>
					</div>
					<div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
						<label class="block space-y-1"><span class="text-xs text-gray-500">{$i18n.t('Email')}</span><input class="{field} text-xs" type="email" value={author.email ?? ''} maxlength="254" on:input={(event) => editAuthor(editing, { email: event.currentTarget.value })} /></label>
						<label class="block space-y-1"><span class="text-xs text-gray-500">ORCID</span><input class="{field} text-xs" value={author.orcid ?? ''} maxlength="80" on:input={(event) => editAuthor(editing, { orcid: event.currentTarget.value })} /></label>
						<label class="block space-y-1 sm:col-span-2"><span class="text-xs text-gray-500">{$i18n.t('Author page')}</span><input class="{field} text-xs" type="url" value={author.url ?? ''} maxlength="2000" on:input={(event) => editAuthor(editing, { url: event.currentTarget.value })} /></label>
					</div>
					{#each author.affiliation ?? [] as affiliation, position}
						<div class="flex items-center gap-1">
							<input class="{field} min-w-0 flex-1 text-xs" value={affiliation} maxlength="300" aria-label={$i18n.t('Affiliation')} placeholder={$i18n.t('Affiliation')} on:input={(event) => editAuthor(editing, { affiliation: (author.affiliation ?? []).map((item, at) => at === position ? event.currentTarget.value : item) })} />
							<Tooltip content={$i18n.t('Remove affiliation')}><button type="button" class="author-tool" aria-label={$i18n.t('Remove affiliation')} on:click={() => editAuthor(editing, { affiliation: (author.affiliation ?? []).filter((_, at) => at !== position) })}><XMark className="size-3.5" /></button></Tooltip>
						</div>
					{/each}
					<button type="button" class="flex items-center gap-1 text-xs text-gray-500 hover:text-gray-900 dark:hover:text-gray-100" on:click={() => editAuthor(editing, { affiliation: [...(author.affiliation ?? []), ''] })}><Plus className="size-3" />{$i18n.t('Affiliation')}</button>
				</div>
			{/if}
			{#if affiliations.length}<ol class="space-y-0.5 text-xs text-gray-500">{#each affiliations as affiliation, index}<li><sup>{index + 1}</sup> {affiliation}</li>{/each}</ol>{/if}
		</section>
		<section class="space-y-2 border-t border-gray-100 pt-3 dark:border-gray-850" aria-label={$i18n.t('Funding information')}>
			<div class="flex items-center justify-between"><h3 class="text-xs font-medium text-gray-500">{$i18n.t('Funding information')} <span class="tabular-nums">{bib.funding?.length || ''}</span></h3><button type="button" class="author-tool" title={$i18n.t('Add funding')} aria-label={$i18n.t('Add funding')} on:click={() => { editingFunding = bib.funding?.length ?? 0; bib.funding = [...(bib.funding ?? []), { funder: '', award_numbers: [] }]; dirty = true; }}><Plus className="size-3.5" /></button></div>
			<ol class="max-h-60 overflow-y-auto overscroll-contain">
			{#each bib.funding ?? [] as funding, index}
				<li class="border-b border-gray-100 last:border-0 dark:border-gray-850">
					<div class="flex items-center gap-0.5">
					<button type="button" class="flex h-8 min-w-0 flex-1 items-center gap-2 rounded px-1 text-left text-xs hover:bg-gray-50 dark:hover:bg-gray-850" aria-expanded={editingFunding === index} on:click={() => editingFunding = editingFunding === index ? -1 : index}>
						<span class="w-5 shrink-0 text-right tabular-nums text-gray-400">{index + 1}.</span>
						<span class="min-w-0 flex-1 truncate" title={funding.funder || funding.text}>{funding.funder || funding.text || $i18n.t('Funder')}</span>
						{#if funding.award_numbers?.length}<span class="max-w-[36%] truncate tabular-nums text-gray-500" title={funding.award_numbers.join(', ')}>{funding.award_numbers.join(', ')}</span>{/if}
						<ChevronDown class="size-3.5 shrink-0 text-gray-500 {editingFunding === index ? 'rotate-180' : ''}" />
					</button>
					{#if (bib.funding?.length ?? 0) > 1}
						<button type="button" class="author-tool" title={$i18n.t('Move up')} aria-label={$i18n.t('Move up')} disabled={index === 0} on:click={() => moveFunding(index, -1)}><ChevronUp class="size-3.5" /></button>
						<button type="button" class="author-tool" title={$i18n.t('Move down')} aria-label={$i18n.t('Move down')} disabled={index + 1 === bib.funding?.length} on:click={() => moveFunding(index, 1)}><ChevronDown class="size-3.5" /></button>
					{/if}
					</div>
					{#if editingFunding === index}
					<div class="space-y-1.5 pb-2 pl-3">
					<div class="flex items-center gap-1"><input class="{field} min-w-0 flex-1" bind:value={funding.funder} maxlength="500" placeholder={$i18n.t('Funder')} aria-label={$i18n.t('Funder')} />
						<button type="button" class="author-tool" title={$i18n.t('Remove funding')} aria-label={$i18n.t('Remove funding')} on:click={() => { bib.funding = bib.funding?.filter((_, at) => at !== index); editingFunding = -1; dirty = true; }}><XMark className="size-3.5" /></button></div>
					<input class={field} value={(funding.award_numbers ?? []).join('; ')} maxlength="2000" placeholder={$i18n.t('Grant numbers')} aria-label={$i18n.t('Grant numbers')} on:change={(event) => funding.award_numbers = event.currentTarget.value.split(/[;；]/).map((value) => value.trim()).filter(Boolean)} />
					<input class={field} bind:value={funding.recipient} maxlength="500" placeholder={$i18n.t('Funding recipient')} aria-label={$i18n.t('Funding recipient')} />
					<textarea class={field} bind:value={funding.text} maxlength="4000" placeholder={$i18n.t('Funding statement')} aria-label={$i18n.t('Funding statement')}></textarea>
					</div>
					{/if}
				</li>
			{:else}<li class="text-xs text-gray-400">{$i18n.t('No funding information')}</li>{/each}
			</ol>
		</section>
		<section class="space-y-2 border-t border-gray-100 pt-3 dark:border-gray-850" aria-label={$i18n.t('Publication information')}>
		<h3 class="text-xs font-medium text-gray-500">{$i18n.t('Publication information')}</h3>
		<div class="flex items-center gap-2 text-xs text-gray-400">
			<span class="min-w-0 flex-1">{#if counts.checked_at}<span class="text-gray-500">{$i18n.t('Cited {{count}} times', { count: counts.cited_by_count ?? 0 })}{#if counts.references_count} · {$i18n.t('{{count}} references', { count: counts.references_count })}{/if} · {$i18n.t('Updated {{date}}', { date: dayjs(counts.checked_at * 1000).format('YYYY-MM-DD') })}</span>{/if}</span>
			{#if !share}<Tooltip content={$i18n.t('Fetch publication details and citation counts from publisher records by DOI, or by title when there is no DOI. Free; your edits are kept.')}><button type="button" class="flex shrink-0 items-center gap-1 rounded-lg px-2 py-1 hover:bg-gray-100 hover:text-gray-900 disabled:opacity-50 dark:hover:bg-gray-850 dark:hover:text-gray-100" disabled={Boolean(busy)} on:click={refresh}>{#if busy === 'refresh'}<Spinner className="size-3" />{:else}<ArrowPath className="size-3.5" />{/if}{$i18n.t('Update')}</button></Tooltip>{/if}
		</div>

		<div class="grid grid-cols-2 gap-3">
			<label class="col-span-2 block space-y-1"><span class="text-xs text-gray-500">{$i18n.t('Title')}</span><input class={field} bind:value={title} maxlength="1000" required /></label>
			<label class="col-span-2 block space-y-1"><span class="text-xs text-gray-500">{$i18n.t('Translated title')}</span><input class={field} bind:value={bib.title_translation} maxlength="1000" /></label>
			<div class="space-y-1"><span class="text-xs text-gray-500">{$i18n.t('Item type')}</span><Selector bind:value={bib.item_type} onSelect={() => dirty = true} searchEnabled={false} placeholder={$i18n.t('Choose')} items={itemTypes.map(([value, label]) => ({ value, label: $i18n.t(label) }))} ariaLabel={$i18n.t('Item type')} /></div>
			<div class="space-y-1"><span class="text-xs text-gray-500">{$i18n.t('Article type')}</span><Selector value={bib.article_type ?? ''} onSelect={(value) => { bib.article_type = (value || null) as LibraryArticleType | null; dirty = true; }} searchEnabled={false} placeholder={$i18n.t('Not specified')} items={[{value:'',label:$i18n.t('Not specified')}, ...Object.entries(libraryArticleTypes).map(([value,label]) => ({value,label:$i18n.t(label)}))]} ariaLabel={$i18n.t('Article type')} /></div>
			<label class="block space-y-1"><span class="text-xs text-gray-500">DOI</span><input class={field} bind:value={bib.doi} maxlength="300" /></label>
			<label class="col-span-2 block space-y-1"><span class="text-xs text-gray-500">{$i18n.t('Journal or conference')}</span><input class={field} bind:value={bib.venue} maxlength="500" /></label>
			<label class="block space-y-1"><span class="text-xs text-gray-500">{$i18n.t('Abbreviation')}</span><input class={field} bind:value={bib.venue_short} maxlength="200" /></label>
			<div class="grid grid-cols-2 gap-2"><label class="block space-y-1"><span class="text-xs text-gray-500">{$i18n.t('Year')}</span><input class={field} bind:value={bib.year} inputmode="numeric" maxlength="4" /></label><label class="block space-y-1"><span class="text-xs text-gray-500">{$i18n.t('Month')}</span><input class={field} bind:this={monthInput} bind:value={bib.month} type="number" inputmode="numeric" min="1" max="12" /></label></div>
			<div class="col-span-2 grid grid-cols-3 gap-2"><label class="block space-y-1"><span class="text-xs text-gray-500">{$i18n.t('Volume')}</span><input class={field} bind:value={bib.volume} maxlength="40" /></label><label class="block space-y-1"><span class="text-xs text-gray-500">{$i18n.t('Issue')}</span><input class={field} bind:value={bib.issue} maxlength="40" /></label><label class="block space-y-1"><span class="text-xs text-gray-500">{$i18n.t('Pages')}</span><input class={field} bind:value={bib.pages} maxlength="40" /></label></div>
			{#if bib.metrics}
				<p class="col-span-2 flex flex-wrap gap-x-3 text-xs text-gray-500">
					{#if bib.metrics.impact_factor != null}<span>IF {bib.metrics.impact_factor}{#if bib.metrics.year} ({bib.metrics.year}){/if}</span>{/if}
					{#if bib.metrics.jcr_quartile}<span>JCR {bib.metrics.jcr_quartile}{#if bib.metrics.year} ({bib.metrics.year}){/if}</span>{/if}
					{#if bib.metrics.cas_quartile}<span>{$i18n.t('CAS quartile')} {bib.metrics.cas_quartile}{#if bib.metrics.cas_year} ({bib.metrics.cas_year}){/if}</span>{/if}
				</p>
			{/if}
			<div class="col-span-2 space-y-1"><span class="text-xs text-gray-500">{$i18n.t('Chinese keywords')}</span><div class="rounded-lg bg-gray-50 px-3 py-1.5 dark:bg-gray-850"><Tags tags={keywordsZh} allowSpaces={true} placeholder={$i18n.t('Add a keyword...')} on:add={(event) => { keywordsZh = [...keywordsZh, { name: event.detail }]; dirty = true; }} on:delete={(event) => { keywordsZh = keywordsZh.filter((item) => item.name !== event.detail); dirty = true; }} /></div></div>
			<div class="col-span-2 space-y-1"><span class="text-xs text-gray-500">{$i18n.t('English keywords')}</span><div class="rounded-lg bg-gray-50 px-3 py-1.5 dark:bg-gray-850"><Tags tags={keywordsEn} allowSpaces={true} placeholder={$i18n.t('Add a keyword...')} on:add={(event) => { keywordsEn = [...keywordsEn, { name: event.detail }]; dirty = true; }} on:delete={(event) => { keywordsEn = keywordsEn.filter((item) => item.name !== event.detail); dirty = true; }} /></div></div>
			<div class="col-span-2 space-y-1"><span class="text-xs text-gray-500">{$i18n.t('Tags')}</span><LibraryTagEditor values={tags} disabled={Boolean(busy)} placeholder={$i18n.t('Add tag')} onChange={(next) => { tags = next; dirty = true; }} /></div>
			{#if bib.summary}<p class="col-span-2 rounded-lg bg-gray-50 p-3 text-xs leading-relaxed text-gray-600 dark:bg-gray-850 dark:text-gray-300">{bib.summary}</p>{/if}
			<details class="col-span-2"><summary class="cursor-pointer text-xs text-gray-500">{$i18n.t('Abstract and URL')}</summary><div class="mt-2 space-y-2"><textarea class="{field} min-h-24 resize-y" bind:value={bib.abstract} maxlength="20000" aria-label={$i18n.t('Abstract')}></textarea><input class={field} bind:value={bib.url} maxlength="2000" placeholder="URL" aria-label="URL" /></div></details>
		</div>
		</section>
		<div class="flex items-center gap-2"><button type="submit" class="flex items-center gap-2 rounded-lg bg-black px-3 py-1.5 text-xs font-medium text-white disabled:opacity-50 dark:bg-white dark:text-black" disabled={Boolean(busy) || !dirty}>{#if busy === 'save'}<Spinner className="size-3" />{/if}{$i18n.t(share && !share.can_edit ? 'Submit request' : 'Save')}</button></div>
	</form>

	<section class="mt-5 space-y-2 border-t border-gray-100 pt-4 text-sm dark:border-gray-850 {compact ? 'px-4' : ''}" aria-label={$i18n.t('Citation')}>
		<div class="flex flex-wrap items-center gap-2">
			<span class="text-xs font-medium text-gray-500">{$i18n.t('Citation')}</span>
			<div class="ml-auto"><SegmentedControl>{#each citationFormats as value}<button type="button" aria-pressed={format === value} on:click={() => format = value}>{formatLabels[value]}</button>{/each}</SegmentedControl></div>
		</div>
		<div class="relative rounded-lg bg-gray-50 dark:bg-gray-850">
			<pre class="h-40 overflow-auto overscroll-contain whitespace-pre-wrap break-words p-3 pr-16 font-sans text-xs leading-relaxed text-gray-700 dark:text-gray-200" style="scrollbar-gutter: stable;">{citations[format] ?? ''}</pre>
			<div class="absolute right-1.5 top-1.5 flex items-center">
				<Tooltip content={$i18n.t('Copy')}><button type="button" class="author-tool" aria-label={$i18n.t('Copy')} disabled={!citations[format]} on:click={async () => { if (await copyToClipboard(citations[format])) toast.success($i18n.t('Copied to clipboard')); }}><Clipboard className="size-3.5" /></button></Tooltip>
				<Tooltip content={$i18n.t('Export citation')}><button type="button" class="author-tool" aria-label={$i18n.t('Export citation')} disabled={Boolean(busy)} on:click={download}><Download className="size-3.5" /></button></Tooltip>
			</div>
		</div>
	</section>


	{#if related && (related.cites.length || related.cited_by.length || related.references)}
		<section class="mt-5 space-y-2 border-t border-gray-100 pt-4 text-sm dark:border-gray-850 {compact ? 'px-4 pb-4' : ''}">
			<div class="text-xs font-medium text-gray-500">{$i18n.t('Citations in your library')}</div>
			{#each [['cites', 'This paper cites'], ['cited_by', 'Cited by']] as [key, label]}
				{#if related[key].length}<div class="text-xs text-gray-500">{$i18n.t(label)}</div>{#each related[key] as item (item.id)}<a class="block truncate py-0.5 hover:underline" href={`/library/papers/${encodeURIComponent(item.id)}`} title={item.title}>{item.title}{#if item.year} <span class="text-xs text-gray-500">({item.year})</span>{/if}</a>{/each}{/if}
			{/each}
			{#if !related.cites.length && !related.cited_by.length}<p class="text-xs text-gray-400">{$i18n.t('{{count}} references found; none of them are in your library yet.', { count: related.references })}</p>{/if}
		</section>
	{/if}
	</div>
{/if}

<style>
	.author-chip { display: inline-flex; align-items: baseline; gap: 4px; min-height: 28px; padding: 3px 8px; border-radius: 8px; font-size: 13px; background: rgb(128 128 128 / .07); }
	.author-chip:hover { background: rgb(128 128 128 / .16); }
	.author-chip:focus-visible, .author-tool:focus-visible, .author-toggle:focus-visible { outline: 2px solid #6b7280; outline-offset: 2px; }
	.author-tool { display: inline-flex; align-items: center; justify-content: center; padding: 6px; border-radius: 7px; color: #6b7280; }
	.author-tool:hover:not(:disabled) { background: rgb(128 128 128 / .12); color: inherit; }
	.author-tool:disabled { opacity: .35; }
	.author-toggle { padding: 3px 9px; border-radius: 7px; font-size: 12px; color: #6b7280; background: rgb(128 128 128 / .07); }
	.author-toggle[aria-pressed='true'] { color: inherit; background: rgb(128 128 128 / .2); }
</style>
