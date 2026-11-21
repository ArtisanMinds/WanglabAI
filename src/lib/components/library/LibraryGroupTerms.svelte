<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext, tick } from 'svelte';
	import { toast } from 'svelte-sonner';
	import dayjs from 'dayjs';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import ProfileImage from '$lib/components/chat/Messages/ProfileImage.svelte';
	import Plus from '$lib/components/icons/Plus.svelte';
	import Search from '$lib/components/icons/Search.svelte';
	import Pencil from '$lib/components/icons/Pencil.svelte';
	import Trash from '$lib/components/icons/GarbageBin.svelte';
	import ChevronUp from '$lib/components/icons/ChevronUp.svelte';
	import {
		decideTermProposal, getVocabularySuggestions, listTermProposals, proposeTerm, saveGroupSettings,
		type LibraryGlossaryTable, type LibraryGroupSettings, type LibraryRequestDecision, type LibraryTermProposal
	} from '$lib/apis/library';

	const i18n = getContext<Writable<I18n>>('i18n');

	export let groupId: string;
	export let manager = false;
	export let tables: LibraryGlossaryTable[] = [];
	export let vocabulary: string[] = [];
	export let onSaved: (settings: LibraryGroupSettings) => void = () => {};

	const LIMIT = 300;
	const TABLE_LIMIT = 20;
	let proposals: LibraryTermProposal[] = [];
	let selectedId = '';
	let query = '';
	// The term row being edited: an existing term, or '' for a new one.
	let editing: string | null = null;
	let draft = { term: '', translation: '', note: '' };
	let saving = false;
	let removing: string | null = null;
	let confirmRemove = false;
	let confirmDeleteTable = false;
	let naming: 'new' | 'rename' | null = null;
	let tableName = '';
	let nameInput: HTMLInputElement;
	let requirements = '';
	let savingRequirements = false;
	let deciding = '';
	let replyFor = '';
	let reply = '';
	let tagDraft = '';
	let savingTags = false;
	let editingVocabulary = false;

	$: void load(groupId);
	$: tagDraft = vocabulary.join('\n');
	$: if (!tables.some((table) => table.id === selectedId)) selectedId = tables[0]?.id ?? '';
	$: table = tables.find((item) => item.id === selectedId) ?? null;
	$: requirements = table?.instructions ?? '';
	$: terms = table?.terms ?? {};
	$: entries = Object.entries(terms).sort(([a], [b]) => a.localeCompare(b));
	$: needle = query.trim().toLowerCase();
	$: shown = needle ? entries.filter(([term, translation]) => `${term}\n${translation}`.toLowerCase().includes(needle)) : entries;
	// A suggestion made before the group had a table belongs to the first table.
	const tableOf = (item: LibraryTermProposal) => item.table_id ?? tables[0]?.id ?? '';
	$: pending = proposals.filter((item) => item.status === 'pending');
	$: pendingHere = pending.filter((item) => tableOf(item) === selectedId);
	$: pendingByTerm = new Map(pendingHere.map((item) => [item.term, item]));
	$: mine = proposals.slice(0, 8);
	const title = (item: { name: string } | null) => item?.name || $i18n.t('Group glossary');

	async function load(id: string) {
		proposals = []; suggestions = []; editingVocabulary = false;
		try {
			const result = await listTermProposals(localStorage.token, id);
			if (id !== groupId) return;
			proposals = result.items;
		} catch (reason) { toast.error(message(reason)); }
	}
	let suggestions: { name: string; count: number }[] = [];
	async function editVocabulary() {
		const id = groupId;
		tagDraft = vocabulary.join('\n');
		editingVocabulary = true;
		try {
			const result = await getVocabularySuggestions(localStorage.token, id);
			if (id === groupId && editingVocabulary) suggestions = result.items;
		} catch (reason) { if (id === groupId && editingVocabulary) toast.error(message(reason)); }
	}
	$: drafted = new Set(tagDraft.split(/\r?\n/).map((tag) => tag.trim()));
	function addSuggestion(name: string) { tagDraft = [...tagDraft.split(/\r?\n/).filter((tag) => tag.trim()), name].join('\n'); }
	const message = (reason: unknown) => $i18n.t(reason instanceof Error ? reason.message : String(reason));

	async function saveTags() {
		if (savingTags) return;
		savingTags = true;
		try {
			const next = tagDraft.split(/\r?\n/).map((tag) => tag.trim()).filter(Boolean);
			const settings = await saveGroupSettings(localStorage.token, groupId, { guide_vocabulary: next, guide_vocabulary_base: vocabulary });
			onSaved(settings);
			editingVocabulary = false;
			toast.success($i18n.t('Saved'));
		} catch (reason) { toast.error(message(reason)); }
		finally { savingTags = false; }
	}

	async function store(next: LibraryGlossaryTable[] | (Omit<LibraryGlossaryTable, 'id'> & { id?: string })[]) {
		const settings = await saveGroupSettings(localStorage.token, groupId, { glossaries: next });
		tables = settings.glossaries;
		onSaved(settings);
		return settings;
	}
	const withTable = (changes: Partial<LibraryGlossaryTable>) => tables.map((item) => item.id === selectedId ? { ...item, ...changes } : item);

	function choose(id: string) {
		selectedId = id; editing = null; query = ''; naming = null;
	}
	async function startNaming(mode: 'new' | 'rename') {
		naming = mode; tableName = mode === 'rename' ? table?.name ?? '' : '';
		await tick(); nameInput?.focus(); nameInput?.select();
	}
	async function saveName() {
		const name = tableName.trim();
		if (!name || saving) return;
		saving = true;
		try {
			if (naming === 'new') {
				const settings = await store([...tables, { name, instructions: '', terms: {} }]);
				choose(settings.glossaries.at(-1)?.id ?? '');
			} else {
				await store(withTable({ name }));
			}
			naming = null;
		} catch (reason) { toast.error(message(reason)); }
		finally { saving = false; }
	}
	async function moveUp(index: number) {
		const next = [...tables];
		[next[index - 1], next[index]] = [next[index], next[index - 1]];
		try { await store(next); } catch (reason) { toast.error(message(reason)); }
	}
	async function deleteTable() {
		try { await store(tables.filter((item) => item.id !== selectedId)); }
		catch (reason) { toast.error(message(reason)); }
	}

	function edit(term: string | null) {
		editing = term ?? '';
		draft = { term: term ?? '', translation: term ? terms[term] : '', note: '' };
	}
	function cancel() { editing = null; }

	async function suggest(term: string, translation: string, note = '') {
		const item = await proposeTerm(localStorage.token, groupId, { table_id: table?.id ?? null, term, translation, note });
		proposals = [item, ...proposals.filter((entry) => entry.id !== item.id)];
		toast.success($i18n.t('Suggestion sent to the group managers'));
	}
	async function save() {
		const term = draft.term.trim();
		const translation = draft.translation.trim();
		if (!term || !translation || saving) return;
		saving = true;
		try {
			if (manager) {
				const next = { ...terms };
				if (editing && editing !== term) delete next[editing];
				next[term] = translation;
				await store(table ? withTable({ terms: next }) : [{ name: '', instructions: '', terms: next }]);
			} else {
				await suggest(term, translation, draft.note.trim());
			}
			editing = null;
		} catch (reason) { toast.error(message(reason)); }
		finally { saving = false; }
	}
	async function remove(term: string) {
		try {
			if (manager) {
				const next = { ...terms };
				delete next[term];
				await store(withTable({ terms: next }));
			} else {
				await suggest(term, '');
			}
		} catch (reason) { toast.error(message(reason)); }
	}
	// Spreadsheet or two-column text pasted into a new term becomes several terms at once.
	function paste(event: ClipboardEvent) {
		if (!manager || editing !== '' || !table) return;
		const text = event.clipboardData?.getData('text/plain') ?? '';
		if (!text.includes('\n')) return;
		const rows = text.split(/\r?\n/).map((line) => line.split(/\t|\s*→\s*|\s*,\s*/))
			.filter((parts) => parts.length >= 2 && parts[0].trim() && parts[1].trim());
		if (!rows.length) return;
		event.preventDefault();
		const next = { ...terms };
		for (const [term, translation] of rows) next[term.trim()] = translation.trim();
		if (Object.keys(next).length > LIMIT) { toast.error($i18n.t('A table holds up to {{count}} terms', { count: LIMIT })); return; }
		void store(withTable({ terms: next })).then(() => { editing = null; toast.success($i18n.t('{{count}} terms added', { count: rows.length })); })
			.catch((reason) => toast.error(message(reason)));
	}
	async function saveRequirements() {
		savingRequirements = true;
		try {
			await store(withTable({ instructions: requirements }));
			toast.success($i18n.t('Saved'));
		} catch (reason) { toast.error(message(reason)); }
		finally { savingRequirements = false; }
	}
	async function decide(item: LibraryTermProposal, decision: LibraryRequestDecision) {
		if (deciding) return;
		if (decision === 'other' && !reply.trim()) return;
		deciding = item.id;
		try {
			const saved = await decideTermProposal(localStorage.token, groupId, item.id, decision, replyFor === item.id ? reply.trim() : '');
			proposals = proposals.map((entry) => entry.id === item.id ? { ...entry, ...saved } : entry);
			tables = saved.settings.glossaries;
			onSaved(saved.settings);
			replyFor = ''; reply = '';
		} catch (reason) { toast.error(message(reason)); }
		finally { deciding = ''; }
	}
	const statusLabel = { pending: 'Awaiting review', approved: 'Approved', rejected: 'Rejected' } as const;
	const field = 'rounded-lg bg-white px-2.5 py-1.5 text-sm outline-none ring-1 ring-gray-200 focus:ring-gray-400 dark:bg-gray-900 dark:ring-gray-700';
	const primary = 'flex items-center gap-1 rounded-lg bg-gray-900 text-xs font-medium text-white disabled:opacity-40 dark:bg-white dark:text-gray-900';
</script>

<section class="mb-5 space-y-2 border-b border-gray-100 pb-5 dark:border-gray-850">
	<div class="flex items-center gap-2">
		<h3 class="text-sm font-medium">{$i18n.t('Reading guide vocabulary')}</h3>
		{#if manager && !editingVocabulary}
			<button type="button" aria-label={$i18n.t('Edit')} title={$i18n.t('Edit')} class="rounded-lg p-1.5 text-gray-500 hover:bg-gray-100 dark:hover:bg-gray-850" on:click={editVocabulary}><Pencil className="size-3.5" /></button>
		{/if}
	</div>
	{#if manager && editingVocabulary}
		<textarea aria-label={$i18n.t('Reading guide vocabulary')} placeholder={$i18n.t('One label per line, 2–8 Chinese characters')} bind:value={tagDraft} rows="5"
			class="w-full resize-y rounded-lg bg-gray-50 p-2.5 text-sm outline-none dark:bg-gray-850"></textarea>
		<button type="button" disabled={savingTags || tagDraft === vocabulary.join('\n')}
			class="rounded-lg px-3 py-1.5 text-sm font-medium hover:bg-gray-100 disabled:opacity-40 dark:hover:bg-gray-850"
			on:click={saveTags}>{$i18n.t('Save')}</button>
		<button type="button" disabled={savingTags} class="rounded-lg px-3 py-1.5 text-sm hover:bg-gray-100 dark:hover:bg-gray-850" on:click={() => (editingVocabulary = false)}>{$i18n.t('Cancel')}</button>
		{#if suggestions.some((item) => !drafted.has(item.name))}
			<div class="flex flex-wrap items-center gap-1.5 text-xs">
				<span class="text-gray-500">{$i18n.t('From shared papers')}</span>
				{#each suggestions.filter((item) => !drafted.has(item.name)) as item (item.name)}
					<button type="button" class="flex items-center gap-0.5 rounded-full bg-gray-50 px-2 py-0.5 hover:bg-gray-100 dark:bg-gray-850 dark:hover:bg-gray-800"
						on:click={() => addSuggestion(item.name)}><Plus className="size-3" />{item.name}<span class="text-gray-400 tabular-nums">{item.count}</span></button>
				{/each}
			</div>
		{/if}
	{:else}
		<p class="text-sm text-gray-600 dark:text-gray-300">{vocabulary.join(' · ') || '–'}</p>
	{/if}
</section>

{#snippet editor(original: string | null)}
	<tr class="bg-gray-50/70 dark:bg-gray-850/50">
		<td class="py-1.5 pl-2 pr-2 align-top"><input bind:value={draft.term} on:paste={paste} maxlength="200" placeholder={$i18n.t('Term')} aria-label={$i18n.t('Term')} class="w-full {field}" /></td>
		<td class="space-y-1.5 py-1.5 pr-2"><input bind:value={draft.translation} maxlength="500" placeholder={$i18n.t('Preferred translation')} aria-label={$i18n.t('Preferred translation')} class="w-full {field}"
			on:keydown={(event) => { if (event.key === 'Enter') void save(); if (event.key === 'Escape') cancel(); }} />
			{#if !manager}<input bind:value={draft.note} maxlength="1000" placeholder={$i18n.t('Reason (optional)')} aria-label={$i18n.t('Reason (optional)')} class="w-full !text-xs {field}" />{/if}</td>
		<td class="py-1.5 pr-2 align-top">
			<div class="flex items-center justify-end gap-1.5">
				<button type="button" class="rounded-lg px-2.5 py-1.5 text-xs hover:bg-gray-100 dark:hover:bg-gray-800" on:click={cancel}>{$i18n.t('Cancel')}</button>
				<button type="button" class="{primary} px-2.5 py-1.5"
					disabled={saving || !draft.term.trim() || !draft.translation.trim() || (original !== null && draft.term.trim() === original && draft.translation.trim() === terms[original])}
					on:click={save}>{#if saving}<Spinner className="size-3" />{/if}{$i18n.t(manager ? 'Save' : 'Suggest')}</button>
			</div>
		</td>
	</tr>
{/snippet}

<div class="grid max-w-6xl gap-6 text-sm md:grid-cols-[13rem_minmax(0,1fr)]">
	<aside class="min-w-0 space-y-5">
		<div>
			<h3 class="mb-1.5 flex h-7 items-center text-xs font-medium text-gray-500">{$i18n.t('Term tables')}</h3>
			<div class="space-y-0.5">
				{#each tables as item, index (item.id)}
					{@const waiting = pending.filter((entry) => tableOf(entry) === item.id).length}
					<div class="group relative">
						<button type="button" class="flex h-8 w-full items-center gap-2 rounded-lg px-2.5 text-left {item.id === selectedId ? 'bg-gray-100 font-medium dark:bg-gray-850' : 'text-gray-600 hover:bg-gray-50 dark:text-gray-300 dark:hover:bg-gray-850/60'}"
							aria-current={item.id === selectedId} on:click={() => choose(item.id)}>
							<span class="min-w-0 flex-1 truncate" title={title(item)}>{title(item)}</span>
							{#if manager && waiting}<span class="rounded-full bg-amber-100 px-1.5 text-[11px] font-normal text-amber-700 dark:bg-amber-500/15 dark:text-amber-300">{waiting}</span>{/if}
							<span class="text-xs font-normal tabular-nums text-gray-400 {manager && index ? 'group-hover:invisible group-focus-within:invisible' : ''}">{Object.keys(item.terms).length}</span>
						</button>
						{#if manager && index}<Tooltip content={$i18n.t('Move up')} className="absolute right-1 top-1/2 -translate-y-1/2"><button type="button" class="invisible rounded-md p-1 text-gray-500 hover:bg-gray-200 group-hover:visible group-focus-within:visible dark:hover:bg-gray-800"
							aria-label={$i18n.t('Move up')} on:click={() => moveUp(index)}><ChevronUp className="size-3" strokeWidth="2.5" /></button></Tooltip>{/if}
					</div>
				{/each}
				{#if naming === 'new'}
					<input bind:this={nameInput} bind:value={tableName} maxlength="80" placeholder={$i18n.t('Table name')} aria-label={$i18n.t('Table name')} class="h-8 w-full !text-xs {field}"
						on:keydown={(event) => { if (event.key === 'Enter') void saveName(); if (event.key === 'Escape') naming = null; }} on:blur={() => { if (!tableName.trim()) naming = null; }} />
				{/if}
				{#if manager && naming !== 'new' && tables.length < TABLE_LIMIT}
					<button type="button" class="flex h-8 w-full items-center gap-2 rounded-lg px-2.5 text-left text-gray-500 hover:bg-gray-50 hover:text-gray-900 dark:hover:bg-gray-850/60 dark:hover:text-gray-100"
						on:click={() => startNaming('new')}><Plus className="size-3.5" strokeWidth="2.5" />{$i18n.t('New table')}</button>
				{/if}
				{#if !tables.length && naming !== 'new' && !manager}<p class="px-2.5 py-1 text-xs text-gray-400">{$i18n.t('No term tables yet')}</p>{/if}
			</div>
			{#if !manager}<p class="mt-2 px-2.5 text-[11px] leading-4 text-gray-400">{$i18n.t('Managers create term tables; suggest terms in any table.')}</p>{/if}
			{#if tables.length > 1}<p class="mt-2 px-2.5 text-[11px] leading-4 text-gray-400">{$i18n.t('When two tables list the same term, the higher one wins.')}</p>{/if}
		</div>
		{#if !manager}
			<div class="space-y-1.5">
				<h3 class="text-xs font-medium text-gray-500">{$i18n.t('My suggestions')}</h3>
				{#each mine as item (item.id)}
					<div class="rounded-lg bg-gray-50 px-2.5 py-2 text-xs dark:bg-gray-850">
						<div class="flex items-center gap-2"><span class="min-w-0 flex-1 truncate" title={item.table_name || undefined}>{item.term} → {item.translation || $i18n.t('Remove this term')}</span>
							<span class="shrink-0 {item.status === 'approved' ? 'text-emerald-600 dark:text-emerald-400' : item.status === 'rejected' ? 'text-gray-500' : 'text-amber-600 dark:text-amber-400'}">{$i18n.t(statusLabel[item.status])}</span></div>
						{#each item.replies ?? [] as answer (answer.at)}<p class="mt-1 text-gray-500">{answer.by_name}：{answer.text}</p>{/each}
					</div>
				{:else}<p class="text-xs text-gray-400">{$i18n.t('Your suggestions and the managers’ replies appear here.')}</p>{/each}
			</div>
		{/if}
	</aside>

	{#if manager && !tables.length}
		<div class="flex min-h-64 flex-col items-center justify-center gap-3 rounded-xl border border-dashed border-gray-200 p-8 text-center dark:border-gray-800">
			<p class="max-w-sm text-xs text-gray-500">{$i18n.t('Create a table for a topic, such as methods or devices, then add its terms and requirements.')}</p>
			<button type="button" class="{primary} h-8 px-3" on:click={() => startNaming('new')}><Plus className="size-3" strokeWidth="2.5" />{$i18n.t('New table')}</button>
		</div>
	{:else}
		<div class="min-w-0 space-y-4">
			<div class="flex h-8 items-center gap-2">
				{#if naming === 'rename'}
					<input bind:this={nameInput} bind:value={tableName} maxlength="80" aria-label={$i18n.t('Table name')} class="h-8 w-56 {field}"
						on:keydown={(event) => { if (event.key === 'Enter') void saveName(); if (event.key === 'Escape') naming = null; }} />
					<button type="button" class="rounded-lg px-2.5 py-1.5 text-xs hover:bg-gray-100 dark:hover:bg-gray-800" on:click={() => naming = null}>{$i18n.t('Cancel')}</button>
					<button type="button" class="{primary} h-8 px-2.5" disabled={saving || !tableName.trim()} on:click={saveName}>{$i18n.t('Save')}</button>
				{:else}
					<h3 class="min-w-0 truncate text-sm font-medium" title={title(table)}>{title(table)}</h3>
					{#if manager && table}
						<Tooltip content={$i18n.t('Rename')}><button type="button" class="rounded-lg p-1.5 text-gray-500 hover:bg-gray-100 dark:hover:bg-gray-850" aria-label={$i18n.t('Rename')} on:click={() => startNaming('rename')}><Pencil className="size-3.5" /></button></Tooltip>
						<Tooltip content={$i18n.t('Delete table')}><button type="button" class="-ml-1.5 rounded-lg p-1.5 text-gray-500 hover:bg-gray-100 dark:hover:bg-gray-850" aria-label={$i18n.t('Delete table')} on:click={() => confirmDeleteTable = true}><Trash className="size-3.5" /></button></Tooltip>
					{/if}
				{/if}
				<div class="ml-auto flex h-8 w-52 items-center gap-2 rounded-lg bg-gray-50 px-2.5 dark:bg-gray-850"><Search className="size-3.5 shrink-0 text-gray-400" /><input type="search" bind:value={query} placeholder={$i18n.t('Search terms')} aria-label={$i18n.t('Search terms')} class="min-w-0 flex-1 bg-transparent text-xs outline-none" /></div>
				<button type="button" class="{primary} h-8 px-2.5" disabled={editing === '' || entries.length >= LIMIT} on:click={() => edit(null)}><Plus className="size-3" strokeWidth="2.5" />{$i18n.t(manager ? 'Add term' : 'Suggest a term')}</button>
			</div>

			<div class="space-y-1.5">
				<div class="flex h-5 items-center gap-2">
					<h4 class="text-xs font-medium text-gray-500">{$i18n.t('Requirements')}</h4>
					{#if manager && table && requirements !== table.instructions}<button type="button" class="{primary} ml-auto h-6 px-2" disabled={savingRequirements} on:click={saveRequirements}>{#if savingRequirements}<Spinner className="size-3" />{/if}{$i18n.t('Save')}</button>{/if}
				</div>
				<textarea bind:value={requirements} readonly={!manager || !table} maxlength="4000" rows="2" class="w-full resize-y rounded-xl bg-gray-50 px-3 py-2 text-xs leading-5 outline-none dark:bg-gray-850"
					placeholder={$i18n.t(manager ? 'Requirements for this table, such as scope, tone, abbreviations or units' : 'No requirements yet')}></textarea>
				<p class="text-xs text-gray-500">{$i18n.t(manager
					? 'All tables apply when members translate the group’s papers; a member’s own terms come first. Changes take effect at once. Paste two columns from a spreadsheet into a new term to add many.'
					: 'All tables apply when you translate the group’s papers; your own terms come first. Edit or remove a term to suggest the change to the group managers.')}</p>
			</div>

			{#if manager && pendingHere.length}
				<section class="rounded-xl border border-amber-200 p-3 dark:border-amber-500/30">
					<h4 class="mb-1 text-xs font-medium text-amber-700 dark:text-amber-300">{$i18n.t('Suggestions to review')} · {pendingHere.length}</h4>
					{#each pendingHere as item (item.id)}
						<div class="border-t border-gray-50 py-2 first:border-t-0 dark:border-gray-850/60">
							<div class="flex flex-wrap items-center gap-x-3 gap-y-1">
								<span class="font-medium">{item.term}</span>
								<span class="text-gray-600 dark:text-gray-300">{#if item.previous}<span class="text-gray-400 line-through">{item.previous}</span> → {/if}{item.translation || $i18n.t('Remove this term')}</span>
								<span class="inline-flex items-center gap-1.5 text-xs text-gray-400">{#if item.user_id}<ProfileImage userId={item.user_id} className="size-4 shrink-0" />{/if}{item.user_name} · {dayjs(item.created_at * 1000).format('MM-DD')}</span>
								<span class="ml-auto flex gap-1">
									<button type="button" class="rounded-lg px-2.5 py-1 text-xs hover:bg-gray-100 disabled:opacity-40 dark:hover:bg-gray-850" disabled={Boolean(deciding)} on:click={() => { replyFor = replyFor === item.id ? '' : item.id; reply = ''; }}>{$i18n.t('Other')}</button>
									<button type="button" class="rounded-lg px-2.5 py-1 text-xs hover:bg-gray-100 disabled:opacity-40 dark:hover:bg-gray-850" disabled={Boolean(deciding)} on:click={() => decide(item, 'reject')}>{$i18n.t('Reject')}</button>
									<button type="button" class="{primary} px-2.5 py-1" disabled={Boolean(deciding)} on:click={() => decide(item, 'approve')}>{#if deciding === item.id}<Spinner className="size-3" />{/if}{$i18n.t('Approve')}</button>
								</span>
							</div>
							{#if item.note}<p class="mt-1 text-xs text-gray-500">{item.note}</p>{/if}
							{#if replyFor === item.id}
								<div class="mt-2 flex gap-2">
									<input bind:value={reply} maxlength="1000" placeholder={$i18n.t('Reply without a decision. The request stays pending.')} aria-label={$i18n.t('Reply')} class="min-w-0 flex-1 rounded-lg bg-gray-50 px-2.5 py-1.5 text-xs outline-none dark:bg-gray-850" />
									<button type="button" class="{primary} px-2.5 py-1.5" disabled={!reply.trim() || Boolean(deciding)} on:click={() => decide(item, 'other')}>{$i18n.t('Send')}</button>
								</div>
							{/if}
						</div>
					{/each}
				</section>
			{/if}

			<div class="max-h-[60vh] overflow-y-auto rounded-xl border border-gray-100 dark:border-gray-850">
				<table class="w-full table-fixed text-left">
					<thead class="sticky top-0 z-10 bg-white text-xs text-gray-500 dark:bg-gray-900">
						<tr class="border-b border-gray-100 dark:border-gray-850"><th class="w-[38%] py-2 pl-3 pr-2 font-medium">{$i18n.t('Term')}</th><th class="py-2 pr-2 font-medium">{$i18n.t('Preferred translation')}<span class="ml-1.5 font-normal tabular-nums text-gray-400">{entries.length}</span></th><th class="w-44 py-2 pr-2"></th></tr>
					</thead>
					<tbody>
						{#if editing === ''}{@render editor(null)}{/if}
						{#each shown as [term, translation] (term)}
							{#if editing === term}{@render editor(term)}
							{:else}
								{@const waiting = pendingByTerm.get(term)}
								<tr class="group h-10 border-b border-gray-50 last:border-b-0 hover:bg-gray-50/60 dark:border-gray-850/60 dark:hover:bg-gray-850/40">
									<td class="truncate py-2 pl-3 pr-2 font-medium" title={term}>{term}</td>
									<td class="truncate py-2 pr-2 text-gray-700 dark:text-gray-300" title={translation}>{translation}</td>
									<td class="py-1 pr-2">
										<div class="flex items-center justify-end gap-1">
											{#if waiting}<Tooltip content={`${waiting.user_name}: ${waiting.translation || $i18n.t('Remove this term')}`}><span class="rounded-md bg-amber-50 px-1.5 py-0.5 text-[11px] text-amber-700 dark:bg-amber-500/10 dark:text-amber-300">{$i18n.t('Awaiting review')}</span></Tooltip>{/if}
											<span class="flex gap-0.5 opacity-0 transition group-hover:opacity-100 group-focus-within:opacity-100">
												<Tooltip content={$i18n.t(manager ? 'Edit' : 'Suggest a change')}><button type="button" class="rounded-lg p-1.5 text-gray-500 hover:bg-gray-100 dark:hover:bg-gray-800" aria-label={$i18n.t(manager ? 'Edit' : 'Suggest a change')} on:click={() => edit(term)}><Pencil className="size-3.5" /></button></Tooltip>
												<Tooltip content={$i18n.t(manager ? 'Delete' : 'Suggest removing')}><button type="button" class="rounded-lg p-1.5 text-gray-500 hover:bg-gray-100 dark:hover:bg-gray-800" aria-label={$i18n.t(manager ? 'Delete' : 'Suggest removing')} on:click={() => { removing = term; confirmRemove = true; }}><Trash className="size-3.5" /></button></Tooltip>
											</span>
										</div>
									</td>
								</tr>
							{/if}
						{:else}
							{#if editing !== ''}<tr><td colspan="3" class="py-10 text-center text-xs text-gray-400">{$i18n.t(needle ? 'No matching terms' : manager ? 'No terms yet. Add the first one.' : 'No terms yet. Suggest the first one.')}</td></tr>{/if}
						{/each}
					</tbody>
				</table>
			</div>
		</div>
	{/if}
</div>

<ConfirmDialog bind:show={confirmRemove} title={$i18n.t(manager ? 'Delete this term?' : 'Suggest removing this term?')}
	message={removing ?? ''} on:confirm={() => { if (removing) void remove(removing); removing = null; }} />
<ConfirmDialog bind:show={confirmDeleteTable} title={$i18n.t('Delete table')}
	message={$i18n.t('Delete the table “{{name}}” and its {{count}} terms? Suggestions waiting on it can no longer be approved.', { name: title(table), count: entries.length })}
	confirmLabel={$i18n.t('Delete')} on:confirm={deleteTable} />
