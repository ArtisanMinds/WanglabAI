<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext, onDestroy, onMount } from 'svelte';
	import { toast } from 'svelte-sonner';
	import { FileText, Upload } from 'lucide-svelte';
	import Selector from '$lib/components/common/Selector.svelte';
	import Modal from '$lib/components/common/Modal.svelte';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Switch from '$lib/components/common/Switch.svelte';
	import LibraryOutputFields from './LibraryOutputFields.svelte';
	import LibraryTagEditor from './LibraryTagEditor.svelte';
	import LibraryUploadGuideEstimate from './LibraryUploadGuideEstimate.svelte';
	import LibrarySupplements from './LibrarySupplements.svelte';
	import LibrarySupplementUpload from './LibrarySupplementUpload.svelte';
	import LibrarySupplementTabs, { countTabs, isMediaFile, type SupplementTab } from './LibrarySupplementTabs.svelte';
	import { libraryPaperTags } from '$lib/utils/library';
	import { formatFileSize } from '$lib/utils';
	import X from '$lib/components/icons/XMark.svelte';
	import { user } from '$lib/stores';
	import {
		addGroupOutput, getOutputSuggestion, getPaper, getSuggestedGroupTags, listGroupMembers, isLibraryDuplicate, listGroupTags, listPapers, shareToGroup,
		uploadSupplement, uploadToGroup, libraryArticleTypes,
		type LibraryGroup, type LibraryGuideStart, type LibraryOutputRole, type LibraryPaper, type LibrarySupplementProcessing,
		type LibraryUploadCitationRepair
	} from '$lib/apis/library';
	const i18n = getContext<Writable<I18n>>('i18n');

	export let show = true;
	export let groups: LibraryGroup[] = [];
	/** A paper from my bookshelf, chosen before the dialog opened (catalog row, reader). */
	export let paper: Pick<LibraryPaper, 'id' | 'title'> | null = null;
	export let groupId = '';
	/** 'output' starts with 本组成果 switched on. */
	export let collection: 'shared' | 'output' = 'shared';
	export let onClose: () => void;
	export let onShared: (groupId: string) => void = () => {};
	// One operation, 添加文献: a PDF straight into the group (never on my bookshelves) or a paper from my bookshelf.
	let source: 'upload' | 'library' = paper ? 'library' : 'upload';
	// A direct upload is processed on the group PI's account when the group has one.
	$: pi = groups.find((group) => group.id === groupId)?.pi_name ?? '';
	let asOutput = collection === 'output';
	let file: File | null = null;
	let draggingPdf = false;
	let pdfInput: HTMLInputElement;
	// An upload is guided automatically; a bookshelf paper only when asked and it has no guide yet.
	let articleType = '';
	let autoGuide = source === 'upload';
	let uploadRepairQuote: LibraryUploadCitationRepair | undefined;
	let hasGuide = false;
	let error = '';
	let paperId = paper?.id ?? '';
	let papers: { value: string; label: string }[] = [];
	let selectedPaper: { value: string; label: string } | undefined;
	let paperSearch = '';
	let loadedQuery = '';
	let paperPage = 0;
	let paperTotal = 0;
	let papersLoading = false;
	let paperRequest = 0;
	let paperController: AbortController | undefined;
	let searchTimer: ReturnType<typeof setTimeout> | undefined;
	let note = '';
	let prefilled = '';
	let includeTranslations = true;
	let includeAnnotations = false;
	let saving = false;
	let duplicateShare = false;
	// Null until the paper's list loads: the server then publishes all of them.
	let supplementIds: string[] | null = null;
	let uploading = false;
	let uploadPercent: number | null = null;
	// Supplementary files for an uploaded PDF, sent to the new share once it exists.
	type Queued = { key: number; file: File; processing: LibrarySupplementProcessing; category?: 'wechat'; progress: number; failed: boolean };
	let queued: Queued[] = [];
	let supplementTab: SupplementTab = 'data';
	const queuedTab = (entry: Queued): SupplementTab => entry.category ?? (isMediaFile(entry.file) ? 'videos' : 'data');
	let queueKey = 0;
	let tags: string[] = [];
	let tagOptions: { name: string; count: number }[] = [];
	let tagController: AbortController | undefined;
	let tagsEdited = false;
	let selectedTagPaper: LibraryPaper | null = null;
	let suggestedTagsController: AbortController | undefined;
	// Empty means me; another member is credited with the share and gets the paper in their bookshelf.
	let sharerId = '';
	let members: { user_id: string; name: string }[] = [];
	let memberController: AbortController | undefined;
	// The member chooses the group role and can override a suggested publication date.
	let role: LibraryOutputRole | '' = '';
	let roleChosen = false;
	let published = '';
	let publishedEdited = false;
	let suggestedAuthors: number[] = [];
	let suggestionController: AbortController | undefined;
	groupId ||= groups[0]?.id ?? '';
	let summaryRequest = 0;
	let active = true;
	const SUPPLEMENT_LIMIT = 1024 ** 3;

	function chooseSource(next: 'upload' | 'library') {
		if (next === source) return;
		source = next;
		autoGuide = next === 'upload';
		duplicateShare = false;
		published = '';
		publishedEdited = false;
		if (note === prefilled) note = prefilled = '';
	}
	function choosePdf(chosen: File | undefined | null) {
		draggingPdf = false;
		if (pdfInput) pdfInput.value = '';
		if (!chosen) return;
		if (!/\.pdf$/i.test(chosen.name)) { toast.error($i18n.t('Choose a PDF file')); return; }
		if (file) { published = ''; publishedEdited = false; }
		file = chosen;
		duplicateShare = false;
	}
	function queueSupplements(files: FileList | null | undefined, category?: 'wechat') {
		const before = queued.length;
		for (const chosen of files ?? []) {
			if (category === 'wechat' && !/\.pdf$/i.test(chosen.name)) toast.error(`${chosen.name}: ${$i18n.t('Choose a PDF file')}`);
			else if (chosen.size > SUPPLEMENT_LIMIT) toast.error(`${chosen.name}: ${$i18n.t('Supplementary materials are limited to 1 GB per file')}`);
			else queued = [...queued, { key: ++queueKey, file: chosen, category, processing: category ? 'index' : 'archive', progress: 0, failed: false }];
		}
		if (queued.length > before) supplementTab = queuedTab(queued[before]);
	}

	$: if (typeof window !== 'undefined') void loadMembers(groupId);
	async function loadMembers(id: string) {
		memberController?.abort();
		sharerId = ''; members = [];
		if (!id) return;
		const controller = new AbortController();
		memberController = controller;
		try {
			const result = await listGroupMembers(localStorage.token, id);
			if (!controller.signal.aborted) members = result.items;
		} catch { /* sharing stays in my name */ }
	}
	$: selfName = $user?.name || members.find((member) => member.user_id === $user?.id)?.name || $i18n.t('Select a member');
	$: sharerItems = [{ value: '', label: selfName },
		...members.filter((member) => member.user_id !== $user?.id).map((member) => ({ value: member.user_id, label: member.name }))];
	$: outputReady = Boolean(role);
	$: paperOptions = selectedPaper && !papers.some((item) => item.value === selectedPaper?.value) ? [selectedPaper, ...papers] : papers;
	$: resetDuplicateShare(paperId, groupId);
	function resetDuplicateShare(_paperId: string, _groupId: string) { duplicateShare = false; error = ''; }
	function editTags(next: string[]) {
		tags = next;
		tagsEdited = true;
	}
	$: if (typeof window !== 'undefined') void loadTagOptions(groupId);
	async function loadTagOptions(id: string) {
		tagController?.abort();
		tagOptions = [];
		if (!id) return;
		const controller = new AbortController();
		tagController = controller;
		try {
			const result = await listGroupTags(localStorage.token, id, controller.signal);
			if (!controller.signal.aborted) tagOptions = result.items;
		} catch (reason) {
			if (!controller.signal.aborted) toast.error($i18n.t(reason instanceof Error ? reason.message : String(reason)));
		}
	}

	$: if (typeof window !== 'undefined' && asOutput) void suggestOutput(source === 'library' ? paperId : '', groupId);
	// A bookshelf paper's member authors come from affiliations and preset 主导/参与; the choice stays the member's.
	async function suggestOutput(id: string, group: string) {
		suggestionController?.abort();
		suggestedAuthors = [];
		if (!id || !group) return;
		const controller = new AbortController();
		suggestionController = controller;
		try {
			const result = await getOutputSuggestion(localStorage.token, group, id, controller.signal);
			if (controller.signal.aborted) return;
			suggestedAuthors = result.authors.filter((author) => author.suggested).map((author) => author.index);
			if (!roleChosen && result.role) role = result.role;
			if (!publishedEdited) published = result.publication_date ?? '';
		} catch { /* the member chooses */ }
	}

	// The AI 导读 summary is the starting text; the sharer can rewrite it freely.
	$: void prefill(source === 'library' ? paperId : '');
	$: void prefillGroupTags(source === 'library' ? selectedTagPaper : null, groupId);
	async function prefillGroupTags(selected: LibraryPaper | null, group: string) {
		suggestedTagsController?.abort();
		if (!selected || !group || tagsEdited) return;
		tags = libraryPaperTags(selected);
		const controller = new AbortController();
		suggestedTagsController = controller;
		try {
			const result = await getSuggestedGroupTags(localStorage.token, group, selected.id, controller.signal);
			if (active && !controller.signal.aborted && source === 'library' && group === groupId && selected.id === paperId && !tagsEdited) tags = result.items;
		} catch { /* The paper's own tags remain available. */ }
	}
	async function prefill(id: string) {
		const request = ++summaryRequest;
		supplementIds = null;
		selectedTagPaper = null;
		tagsEdited = false;
		tags = [];
		hasGuide = false;
		if (!id) return;
		try {
			const selected = await getPaper(localStorage.token, id);
			const bib = selected.metadata?.bib as { summary?: unknown } | undefined;
			const summary = typeof bib?.summary === 'string' ? bib.summary.trim() : '';
			if (!active || request !== summaryRequest || source !== 'library' || id !== paperId) return;
			hasGuide = Boolean((selected.metadata?.guide as { sections?: unknown[] } | undefined)?.sections?.length);
			if (note === prefilled) { note = summary; prefilled = summary; }
			if (!tagsEdited) tags = libraryPaperTags(selected);
			selectedTagPaper = selected;
		} catch { /* the summary stays empty */ }
	}

	function queuePaperSearch() {
		clearTimeout(searchTimer);
		paperController?.abort();
		paperRequest += 1;
		papers = [];
		paperTotal = 0;
		paperPage = 0;
		papersLoading = true;
		searchTimer = setTimeout(() => void loadPapers(paperSearch.trim(), 1), 250);
	}
	function searchPaperKey(event: KeyboardEvent) {
		if (event.key !== 'Enter') return;
		event.preventDefault();
		return loadPapers(paperSearch.trim(), 1);
	}
	async function loadPapers(query: string, page: number) {
		clearTimeout(searchTimer);
		paperController?.abort();
		const request = ++paperRequest;
		const controller = new AbortController();
		paperController = controller;
		papersLoading = true;
		try {
			const result = await listPapers(localStorage.token, query, page, controller.signal);
			if (!active || request !== paperRequest) return;
			const options = result.items.map((item) => ({ value: item.id, label: item.title }));
			papers = page === 1 ? options : [...new Map([...papers, ...options].map((item) => [item.value, item])).values()];
			loadedQuery = query;
			paperPage = result.page;
			paperTotal = result.total;
		} catch (reason) {
			if (active && request === paperRequest && !controller.signal.aborted) toast.error($i18n.t(reason instanceof Error ? reason.message : String(reason)));
		} finally {
			if (active && request === paperRequest) papersLoading = false;
		}
	}
	onMount(() => { if (!paper) void loadPapers('', 1); });
	onDestroy(() => {
		suggestedTagsController?.abort();
		active = false;
		tagController?.abort();
		suggestionController?.abort();
		memberController?.abort();
		clearTimeout(searchTimer);
		paperController?.abort();
	});
	function addedMessage(result: LibraryGuideStart, output: boolean) {
		if (result.guide === 'started') return 'Added. AI guide requested.';
		// Group papers' AI guides are paid by the group's PI; a direct upload also uses the PI's model.
		if (result.guide === 'skipped' && result.guide_reason === 'no_model') return source === 'upload' && pi
			? 'Added. AI guide not started: the group PI has no AI guide model in Library settings.'
			: 'Added. AI guide not started: choose an AI guide model in Library settings.';
		if (result.guide_reason === 'group_funding_required') return 'Added. Contact the group PI to start the AI guide.';
		if (result.guide_reason === 'insufficient_balance') return 'Added. AI guide not started: your balance is below the estimate.';
		return output ? 'Added to group papers' : 'Shared with the group';
	}
	async function sendSupplements(shareId: string) {
		const failed: string[] = [];
		for (const entry of queued) {
			try {
				await uploadSupplement(localStorage.token, { shareId }, entry.file, (fraction) => { entry.progress = fraction; queued = queued; }, undefined, entry.processing, entry.category);
			} catch { entry.failed = true; failed.push(entry.file.name); }
			queued = queued;
		}
		if (failed.length) toast.error($i18n.t('Not uploaded: {{names}}. Add them from the paper’s supplementary materials.', { names: failed.join(', ') }));
	}
	async function submit(policy: 'confirm' | 'add' = 'confirm') {
		if (!groupId || saving || uploading || (source === 'upload' ? !file : !paperId) || (asOutput && !outputReady)) return;
		const submittedGroupId = groupId;
		const submittedPaperId = paperId;
		const submittedFile = file;
		const output = asOutput;
		const submittedTags = tagsEdited ? tags : undefined;
		const fields = output ? { role: role || undefined, ...(source === 'library' && suggestedAuthors.length ? { member_authors: suggestedAuthors } : {}) } : {};
		saving = true; error = '';
		try {
			let result: LibraryGuideStart & { id: string };
			if (source === 'upload' && submittedFile) {
				uploadPercent = 0;
				result = await uploadToGroup(localStorage.token, submittedGroupId, submittedFile, { collection: output ? 'output' : 'shared',
					...fields, article_type: articleType, published: output && publishedEdited ? published : undefined, tags: submittedTags, note, auto_guide: autoGuide, duplicate_policy: policy,
					...(autoGuide ? uploadRepairQuote : undefined), ...(sharerId && !output ? { sharer_id: sharerId } : {}) }, fraction => uploadPercent = Math.round(100 * fraction));
				uploadPercent = null;
				await sendSupplements(result.id);
			} else {
				const input = { paper_id: submittedPaperId, note, include_translations: includeTranslations, include_annotations: includeAnnotations, tags: submittedTags, duplicate_policy: policy, ...(supplementIds ? { supplement_ids: supplementIds } : {}), ...(sharerId && !output ? { sharer_id: sharerId } : {}), ...(autoGuide && !hasGuide ? { auto_guide: true } : {}) };
				result = output ? await addGroupOutput(localStorage.token, submittedGroupId, { ...input, duplicate_policy: undefined, ...fields,
					published: publishedEdited ? published || null : undefined })
					: await shareToGroup(localStorage.token, submittedGroupId, input);
			}
			toast.success($i18n.t(addedMessage(result, output)));
			onShared(submittedGroupId); onClose();
		} catch (reason) {
			if (!active) return;
			if (isLibraryDuplicate(reason, true)) {
				if (submittedGroupId === groupId && submittedPaperId === paperId && submittedFile === file) duplicateShare = true;
			} else error = reason instanceof Error ? reason.message : String(reason);
		}
		finally { saving = false; uploadPercent = null; }
	}
</script>

<Modal bind:show size="md">
<form class="flex h-[min(48rem,calc(100dvh-2rem))] flex-col text-sm" on:submit|preventDefault={() => submit()}>
	<div class="flex shrink-0 items-center justify-between gap-3 px-5 pt-5 pb-4"><h2 class="text-base font-medium">{$i18n.t('Add paper')}</h2><button type="button" class="rounded-lg p-1 hover:bg-gray-100 dark:hover:bg-gray-850" aria-label={$i18n.t('Close')} on:click={onClose}><X className="size-4" /></button></div>
	<div class="min-h-0 min-w-0 flex-1 overflow-y-auto overscroll-contain">
	<fieldset class="min-w-0 space-y-4 px-5 pb-4" disabled={saving}>
	<h3 class="text-sm font-semibold text-gray-900 dark:text-gray-100">{$i18n.t('Documents and attachments')}</h3>
	{#if paper}<p class="truncate text-gray-500" title={paper.title}>{paper.title}</p>
	{:else}<div class="space-y-2">
		<SegmentedControl>{#each [['upload', 'Upload directly'], ['library', 'From my bookshelf']] as [value, label] (value)}<button type="button" aria-pressed={source === value} on:click={() => chooseSource(value === 'upload' ? 'upload' : 'library')}>{$i18n.t(label)}</button>{/each}</SegmentedControl>
		<!-- Both sources share one fixed area, so switching moves nothing below. -->
		<div class="h-32">
			{#if source === 'upload'}
				<!-- svelte-ignore a11y-no-noninteractive-element-interactions -->
				<label class="flex h-full cursor-pointer flex-col items-center justify-center gap-1.5 rounded-xl border border-dashed px-4 text-center text-xs text-gray-600 transition-colors dark:text-gray-400 {draggingPdf ? 'border-blue-400 bg-blue-50/60 dark:bg-blue-500/10' : 'border-gray-300 hover:bg-gray-50 dark:border-gray-700 dark:hover:bg-gray-850'}"
					on:dragover|preventDefault={() => draggingPdf = true} on:dragleave={() => draggingPdf = false} on:drop|preventDefault={(event) => choosePdf(event.dataTransfer?.files?.[0])}>
					{#if file}
						<FileText class="size-5 text-gray-400" />
						<span class="flex max-w-full items-center gap-1.5"><span class="truncate text-sm text-gray-900 dark:text-gray-100" title={file.name}>{file.name}</span>
							<button type="button" class="shrink-0 rounded p-0.5 hover:bg-gray-100 dark:hover:bg-gray-800" aria-label={$i18n.t('Remove')} on:click|preventDefault|stopPropagation={() => { file = null; duplicateShare = false; }}><X className="size-3.5" /></button></span>
						<span class="tabular-nums">{formatFileSize(file.size)}</span>
					{:else}
						<Upload class="size-5 text-gray-400" />
						<span class="font-medium text-gray-700 dark:text-gray-200">{$i18n.t('Choose a PDF or drop it here')}</span>
						<span>{$i18n.t('It goes to the group only, not to your bookshelf.')}</span>
					{/if}
					<input bind:this={pdfInput} type="file" accept="application/pdf,.pdf" class="hidden" on:change={(event) => choosePdf(event.currentTarget.files?.[0])} />
				</label>
			{:else}
				<div class="space-y-2">
					<div class="relative"><input type="search" bind:value={paperSearch} on:input={queuePaperSearch} on:keydown={searchPaperKey} class="w-full rounded-xl bg-gray-50 px-3 py-2 pr-9 outline-none dark:bg-gray-850" aria-label={$i18n.t('Search papers')} placeholder={$i18n.t('Search papers')} />{#if papersLoading}<span class="absolute inset-y-0 right-3 flex items-center" aria-label={$i18n.t('Loading...')}><Spinner className="size-3.5" /></span>{/if}</div>
					<Selector bind:value={paperId} items={paperOptions} searchEnabled={false} onSelect={(id) => {
						selectedPaper = paperOptions.find((item) => item.value === id);
						published = ''; publishedEdited = false;
					}} ariaLabel={$i18n.t('Paper')} placeholder={$i18n.t('Choose a paper')} />
					{#if papers.length < paperTotal}<button type="button" class="rounded-lg px-2 py-1 text-xs text-gray-500 hover:bg-gray-100 disabled:opacity-50 dark:hover:bg-gray-850" disabled={papersLoading} on:click={() => loadPapers(paperSearch.trim(), paperSearch.trim() === loadedQuery ? paperPage + 1 : 1)}>{$i18n.t('Load More')}</button>{/if}
				</div>
			{/if}
		</div>
	</div>{/if}
	{#if groups.length > 1}<div class="space-y-2"><span class="text-xs font-medium text-gray-600 dark:text-gray-300">{$i18n.t('Research group')}</span><Selector bind:value={groupId} searchEnabled={false} items={groups.map((group) => ({ value: group.id, label: group.name }))} ariaLabel={$i18n.t('Research group')} /></div>{/if}
	{#if source === 'upload'}<div class="space-y-2"><span class="text-xs font-medium text-gray-600 dark:text-gray-300">{$i18n.t('Article type')}</span><Selector bind:value={articleType} searchEnabled={false} items={[{value:'',label:$i18n.t('Detect automatically')}, ...Object.entries(libraryArticleTypes).map(([value,label]) => ({value,label}))]} ariaLabel={$i18n.t('Article type')} /></div>{/if}
	<div class="space-y-2 text-xs">
		<div class="flex h-7 items-center justify-between gap-3">
			{#if source === 'library' && hasGuide}<span class="text-gray-400">{$i18n.t('AI guide ready; it is shared with the paper.')}</span>
			{:else}<span id="share-auto-guide-label">{$i18n.t(source === 'upload' ? 'AI guide after the PDF is read' : 'Run AI guide on this paper')}</span><Switch bind:state={autoGuide} ariaLabelledbyId="share-auto-guide-label" />{/if}
		</div>
		{#if source === 'upload' && file && groupId}<LibraryUploadGuideEstimate files={[file]} {groupId} enabled={autoGuide} bind:repairQuote={uploadRepairQuote} />{/if}
		<p class="text-gray-400">{$i18n.t(source === 'upload' ? 'Title, authors, venue and date are read from the PDF by AI; edit them in the paper information.' : 'Uses the paper information from your bookshelf.')}{#if pi} {$i18n.t(source === 'library' && hasGuide ? 'Sharing refunds personally paid guide costs to the original payer and charges PI {{name}}.' : 'Processing is paid by PI {{name}}.', { name: pi })}{/if}</p>
	</div>
	{#if source === 'library'}
		<div class="space-y-2 text-xs">
			<div class="flex items-center justify-between gap-3"><span>{$i18n.t('Include my saved translation')}</span><Switch bind:state={includeTranslations} /></div>
			<div class="flex items-center justify-between gap-3"><span>{$i18n.t('Include my highlights and annotations')}</span><Switch bind:state={includeAnnotations} /></div>
			<p class="text-gray-400">{$i18n.t('Your notes and conversations stay private.')}</p>
		</div>
		{#if paperId}{#key paperId}<LibrarySupplements owner={{ paperId }} selectable bind:selected={supplementIds} bind:busy={uploading} />{/key}{/if}
	{:else}
		<section class="space-y-2" aria-label={$i18n.t('Supplementary materials')}>
			<h4 class="text-xs font-medium text-gray-600 dark:text-gray-300">{$i18n.t('Supplementary materials')}</h4>
			<LibrarySupplementTabs bind:value={supplementTab} counts={countTabs(queued.map(queuedTab))} />
			<LibrarySupplementUpload kind={supplementTab} onFiles={(files) => queueSupplements(files, supplementTab === 'wechat' ? 'wechat' : undefined)} />
			<ul>
				{#each queued.filter((item) => queuedTab(item) === supplementTab) as entry (entry.key)}
					<li class="flex h-10 items-center gap-3">
						<div class="min-w-0 flex-1">
							<p class="truncate" title={entry.file.name}>{entry.file.name}</p>
							{#if saving && !entry.failed}<div class="mt-1 h-1 overflow-hidden rounded-full bg-gray-100 dark:bg-gray-800"><div class="h-full rounded-full bg-gray-900 transition-[width] dark:bg-white" style:width={`${Math.round(entry.progress * 100)}%`}></div></div>
							{:else}<p class="text-xs tabular-nums {entry.failed ? 'text-red-500' : 'text-gray-400'}">{entry.failed ? $i18n.t('Upload failed') : formatFileSize(entry.file.size)}</p>{/if}
						</div>
					{#if entry.category === 'wechat'}<span class="shrink-0 text-xs text-gray-500">{$i18n.t('WeChat article')}</span>{/if}
						<button type="button" class="flex size-7 shrink-0 items-center justify-center rounded-lg text-gray-500 hover:bg-gray-100 dark:hover:bg-gray-850" aria-label={$i18n.t('Remove')} on:click={() => queued = queued.filter((item) => item !== entry)}><X className="size-3.5" /></button>
					</li>
				{/each}
			</ul>
		</section>
	{/if}

	<!-- The group's part: 本组成果 and its role always in place; a share's sharer below. -->
	<div class="space-y-3 border-t border-gray-200 pt-4 dark:border-gray-800">
		<h3 class="text-sm font-semibold text-gray-900 dark:text-gray-100">{$i18n.t('Group sharing')}</h3>
		<div class="flex h-7 items-center justify-between gap-3 text-xs"><span>{$i18n.t('Group paper')}</span><Switch bind:state={asOutput} /></div>
		<div class="flex h-7 items-center justify-between gap-3 text-xs {asOutput ? '' : 'opacity-40'}"><span>{$i18n.t('Group role')}</span>
			<SegmentedControl>{#each [['led', 'Led'], ['participated', 'Participated']] as [value, label] (value)}<button type="button" disabled={!asOutput} aria-pressed={asOutput && role === value} on:click={() => { role = value === 'led' ? 'led' : 'participated'; roleChosen = true; }}>{$i18n.t(label)}</button>{/each}</SegmentedControl></div>
		{#if asOutput}<LibraryOutputFields showRole={false} bind:published onEdit={() => (publishedEdited = true)} />{/if}
		<div class="flex h-9 items-center justify-between gap-3 text-xs {asOutput ? 'opacity-40' : ''}"><span class="shrink-0">{$i18n.t('Sharer')}</span>
			<div class="min-w-0 w-48 max-w-[65%]" class:pointer-events-none={asOutput}><Selector bind:value={sharerId} items={sharerItems} searchEnabled={sharerItems.length > 8} triggerClassName="!py-1.5 [&>*]:!text-xs" ariaLabel={$i18n.t('Sharer')} placeholder={selfName} searchPlaceholder={$i18n.t('Search')} /></div></div>
		<div class="space-y-2"><span class="text-xs font-medium text-gray-600 dark:text-gray-300">{$i18n.t('Tags')}</span>
			<LibraryTagEditor values={tags} options={tagOptions} onChange={editTags} />
		</div>
		<label class="block space-y-2"><span class="text-xs font-medium text-gray-600 dark:text-gray-300">{$i18n.t('Summary')}</span><textarea bind:value={note} maxlength="4000" class="min-h-24 max-h-64 w-full resize-y rounded-xl bg-gray-50 p-3 outline-none dark:bg-gray-850" placeholder={$i18n.t('What the paper studies, how, and what it found')}></textarea></label>
	</div>

	</fieldset>
	</div>
	<div class="shrink-0 space-y-2 border-t border-gray-100/80 px-5 py-4 dark:border-gray-800/80">
		{#if error}<p role="alert" class="text-xs text-red-600 dark:text-red-400">{$i18n.t(error)}</p>{/if}
		{#if saving && uploadPercent !== null}<p role="status" class="text-xs tabular-nums text-gray-500">{uploadPercent < 100 ? $i18n.t('Uploading...') + ' ' + uploadPercent + '%' : $i18n.t('Saving...')}</p>{/if}
		{#if duplicateShare}<p role="status" class="text-gray-600 dark:text-gray-300">{$i18n.t('This PDF has already been shared in this research group.')}</p>{/if}
		<div class="flex flex-wrap justify-end gap-2">
			<button type="button" class="rounded-lg px-3 py-2 hover:bg-gray-100 dark:hover:bg-gray-850" on:click={onClose}>{$i18n.t('Cancel')}</button>
			{#if duplicateShare}
				<button type="button" class="flex items-center gap-2 rounded-lg bg-gray-900 px-3 py-2 text-white disabled:opacity-50 dark:bg-white dark:text-gray-900" disabled={saving || uploading || !groupId} on:click={() => submit('add')}>{#if saving}<Spinner className="size-3.5" />{/if}{$i18n.t('Continue anyway')}</button>
			{:else}
				<button type="submit" class="flex items-center gap-2 rounded-lg bg-gray-900 px-3 py-2 text-white disabled:opacity-50 dark:bg-white dark:text-gray-900" disabled={saving || uploading || !groupId || (source === 'upload' ? !file : !paperId) || (asOutput && !outputReady)}>{#if saving}<Spinner className="size-3.5" />{/if}{$i18n.t('Add')}</button>
			{/if}
		</div>
	</div>
</form>
</Modal>
