<script lang="ts">
	import { getContext, tick, onMount, onDestroy } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import ChevronLeft from '$lib/components/icons/ChevronLeft.svelte';
	import ChevronRight from '$lib/components/icons/ChevronRight.svelte';
	import Check from '$lib/components/icons/Check.svelte';
	import X from '$lib/components/icons/XMark.svelte';
	import Languages from '$lib/components/icons/Language.svelte';
	import MessageSquare from '$lib/components/icons/ChatBubbleOval.svelte';
	import NotebookPen from '$lib/components/icons/BookOpen.svelte';
	import { normalizeMath } from '$lib/utils/libraryMath';
	import { bibliographyText, pageNoteText, pageTranslationContent, pageTranslationFlow, translatedNoteText, translationFragmentText, translationParagraph, translationUsesSource, type TranslationFragment } from '$lib/utils/libraryTranslation';
	import LibraryAlgorithm from './LibraryAlgorithm.svelte';
	import LibraryMaterialCard from './LibraryMaterialCard.svelte';
	import { confirmedMaterialRegion, materialRegionId } from '$lib/utils/libraryMaterials';
	import LibraryReferenceHover from './LibraryReferenceHover.svelte';
	import Pencil from '$lib/components/icons/Pencil.svelte';
	import DocumentPage from '$lib/components/icons/DocumentPage.svelte';
	import { libraryCitationNumbers, linkLibraryCitations, restoreFlattenedCitations } from '$lib/utils/libraryReferences';
	import type { PdfReadingPosition } from '$lib/utils/pdfReader';
	import { positionTextSelectionToolbar } from '$lib/utils/textSelectionToolbar';
	import { toast } from 'svelte-sonner';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import { updateTranslationArtifact, type LibraryArtifact, type LibraryBlock, type LibraryCitationStyle, type LibraryMaterial, type LibraryPageNote, type LibraryReference } from '$lib/apis/library';
	export let paperId: string;
	export let page = 1;
	export let pageCount = 1;
	export let blocks: LibraryBlock[] = [];
	export let translations: LibraryArtifact[] = [];
	export let targetLanguage = '';
	export let sourceLanguage = '';
	export let loading = false;
	export let dirty = false;
	export let readingMode: 'continuous' | 'page' = 'continuous';
	export let pages: Record<number, { blocks: LibraryBlock[]; pageNotes?: LibraryPageNote[]; translations: LibraryArtifact[] }> = {};
	export let sourcePosition: PdfReadingPosition | null = null;
	export let onPositionChange: ((position: PdfReadingPosition) => void) | undefined = undefined;
	export let figures: LibraryMaterial[] = [];
	export let onAskText: (text: string, page: number, endPage: number) => void = () => {};
	export let onNoteText: (text: string, page: number) => void = () => {};
	export let onLocate: (page: number, bbox?: number[], blockId?: string) => void = () => {};
	export let onAskMaterial: (item: LibraryMaterial) => void = () => {};
	export let askingMaterial = '';
	export let materialAskDisabled = false;
	export let pageAspects: Record<number, number> = {};
	let activeMaterial = '';
	let scrollport: HTMLDivElement;
	let translationDocument: HTMLDivElement;
	let lastReadingPosition: PdfReadingPosition | null = null;
	let resizeFrame = 0;
	let syncUntil = 0;
	let scrollFrame = 0;
	let alignment = 0;
	function sourceBlock(id: string, number: number) {
		return pages[number]?.pageNotes?.find(note => note.id === id)
			?? (pages[number]?.blocks ?? (number === page ? blocks : [])).find(block => block.id === id);
	}
	$: visiblePages = readingMode === 'continuous' ? Array.from({ length: pageCount }, (_, index) => index + 1) : [page];
	$: if (sourcePosition && scrollport && pages && readingMode) void alignSource(sourcePosition, pages);
	// Translation and PDF are anchored page by page: the same fraction of the same page.
	async function alignSource(position: PdfReadingPosition, _loaded: typeof pages) {
		const request = ++alignment;
		lastReadingPosition = position;
		await tick();
		if (request !== alignment || !scrollport) return;
		const source = Array.from(scrollport.querySelectorAll<HTMLElement>(`[data-source-page="${position.page}"]`)).find(node => {
			const bbox = sourceBlock(node.dataset.translationBlock!, position.page)?.bbox;
			return node.getClientRects().length && bbox && bbox[2] - bbox[0] < .9 && position.y >= bbox[1] && position.y <= bbox[3];
		});
		const section = source ?? scrollport.querySelector<HTMLElement>(`[data-translation-page="${position.page}"]`);
		if (!section) return;
		const viewport = scrollport.getBoundingClientRect();
		const bounds = section.getBoundingClientRect();
		syncUntil = performance.now() + 250;
		const bbox = source ? sourceBlock(source.dataset.translationBlock!, position.page)?.bbox : null;
		const fraction = bbox ? (position.y - bbox[1]) / Math.max(.001, bbox[3] - bbox[1]) : position.y;
		scrollport.scrollTo({ top: scrollport.scrollTop + bounds.top - viewport.top - 12 + bounds.height * Math.max(0, Math.min(1, fraction)) });
	}
	function publishPosition() {
		scrollFrame = 0;
		if (!scrollport || performance.now() < syncUntil) return;
		const top = scrollport.getBoundingClientRect().top + 12;
		const fragment = Array.from(scrollport.querySelectorAll<HTMLElement>('[data-source-page]')).find(node => {
			const bounds = node.getBoundingClientRect(); return bounds.top <= top && bounds.bottom > top;
		});
		if (fragment) {
			const number = Number(fragment.dataset.sourcePage), bbox = sourceBlock(fragment.dataset.translationBlock!, number)?.bbox;
			if (bbox && bbox[2] - bbox[0] < .9) {
				const bounds = fragment.getBoundingClientRect();
				lastReadingPosition = { page: number, x: bbox[0], y: bbox[1] + (bbox[3] - bbox[1]) * Math.max(0, Math.min(1, (top - bounds.top) / Math.max(1, bounds.height))) };
				onPositionChange?.(lastReadingPosition); return;
			}
		}
		const sections = Array.from(scrollport.querySelectorAll<HTMLElement>('[data-translation-page]'));
		const section = sections.find(section => section.getBoundingClientRect().bottom > top) ?? sections.at(-1);
		if (!section) return;
		const bounds = section.getBoundingClientRect();
		lastReadingPosition = { page: Number(section.dataset.translationPage), x: 0, y: Math.max(0, Math.min(1, (top - bounds.top) / Math.max(1, bounds.height))) };
		onPositionChange?.(lastReadingPosition);
	}
	function scrollChanged() { card = null; if (!scrollFrame) scrollFrame = requestAnimationFrame(publishPosition); }
	function userScroll() { syncUntil = 0; alignment++; }
	onMount(() => {
		const observer = new ResizeObserver(() => {
			cancelAnimationFrame(resizeFrame);
			resizeFrame = requestAnimationFrame(() => {
				const position = sourcePosition ?? lastReadingPosition;
				if (position && scrollport.clientHeight) void alignSource(position, pages);
			});
		});
		observer.observe(scrollport); observer.observe(translationDocument);
		return () => observer.disconnect();
	});
	onDestroy(() => { cancelAnimationFrame(scrollFrame); cancelAnimationFrame(resizeFrame); });

	// Original figure/table crops and stored LaTeX share the materials panel's renderer.
	const kindOf = (block: LibraryBlock) => block.kind ?? '';
	const chineseBody = (parts: TranslationFragment[], artifacts: Map<string, LibraryArtifact>) => parts.some(({ block }) =>
		translationParagraph(block) && /^zh/i.test(String(targetLanguage || artifacts.get(block.id)?.data.target_language || '')));
	const captionKey = (text: string) => text.replace(/\s+/g, ' ').trim().slice(0, 160);
	function placeFigures(number: number, pageBlocks: LibraryBlock[], items: LibraryMaterial[]) {
		const byBlock = new Map<string, LibraryMaterial[]>(); const rest: LibraryMaterial[] = []; const hidden = new Set<string>();
		for (const block of pageBlocks.filter(block => kindOf(block) === 'caption')) {
			if (items.some(item => (item.caption_region_id && block.meta?.region_id === item.caption_region_id)
				|| (item.caption && captionKey(block.text) === captionKey(item.caption)))) hidden.add(block.id);
		}
		for (const item of items.filter(item => item.page_index === number - 1)) {
			const region = pageBlocks.find(block => (item.region_id && block.meta?.region_id === item.region_id)
				|| (kindOf(block) === item.kind && item.text && captionKey(block.text) === captionKey(item.text)));
			const caption = pageBlocks.find(block => (item.caption_region_id && block.meta?.region_id === item.caption_region_id)
				|| (item.caption && kindOf(block) === 'caption' && captionKey(block.text) === captionKey(item.caption)));
			const anchor = region ?? caption;
			if (anchor) byBlock.set(anchor.id, [...(byBlock.get(anchor.id) ?? []), item]); else rest.push(item);
			// The card renders the target caption/content once.
			if (region && ['figure', 'table', 'formula', 'algorithm', 'pseudocode'].includes(kindOf(region))) hidden.add(region.id);
			if (caption) hidden.add(caption.id);
		}
		return { byBlock, rest, hidden };
	}

	// Selecting translated text offers 问答 and 添加到笔记, like selecting text in the PDF.
	let selectionBar: { range: Range; text: string; page: number; endPage: number } | null = null;
	function selectionPage(node: Node) {
		const element = node instanceof Element ? node : node.parentElement;
		return Number(element?.closest<HTMLElement>('[data-source-page]')?.dataset.sourcePage
			?? element?.closest<HTMLElement>('[data-translation-page]')?.dataset.translationPage ?? page);
	}
	function selectionChanged() {
		setTimeout(() => {
			const selection = window.getSelection();
			const range = selection && !selection.isCollapsed && selection.rangeCount ? selection.getRangeAt(0) : null;
			const start = range?.startContainer instanceof Element ? range.startContainer : range?.startContainer.parentElement;
			const text = selection?.toString().trim() ?? '';
			if (!range || !text || !translationDocument?.contains(range.commonAncestorContainer) || start?.closest('form')) { selectionBar = null; return; }
			selectionBar = { range: range.cloneRange(), text, page: selectionPage(range.startContainer), endPage: selectionPage(range.endContainer) };
		});
	}
	function useSelection(action: (text: string, page: number, endPage: number) => void) {
		if (!selectionBar) return;
		action(selectionBar.text, selectionBar.page, selectionBar.endPage);
		window.getSelection()?.removeAllRanges(); selectionBar = null;
	}
	export let onPageChange: (page: number) => void;
	export let onSaved: (artifact: LibraryArtifact) => void;
	// Reading font size, shared across papers; steps cover small-print originals up to comfortable reading size.
	const fontSteps = [0.8125, 0.875, 1, 1.125, 1.25, 1.5, 1.75];
	const savedStep = Number(localStorage.getItem('libraryTranslationFont'));
	let fontStep = fontSteps.includes(savedStep) ? savedStep : 1;
	function changeFont(delta: number) {
		fontStep = fontSteps[Math.min(fontSteps.length - 1, Math.max(0, fontSteps.indexOf(fontStep) + delta))];
		localStorage.setItem('libraryTranslationFont', String(fontStep));
	}
	// Hover and keyboard focus share the same metadata/abstract card as original PDF citations.
	export let onReferencesResolved: (items: LibraryReference[]) => void = () => {};
	export let references: LibraryReference[] = [];
	export let citationStyles: LibraryCitationStyle[] = [];
	let card: { anchor: HTMLElement; rect: DOMRect; items: LibraryReference[]; missing: number[]; key: string } | null = null;
	$: referenceByNumber = new Map(references.filter(item => item.number !== null).map(item => [item.number as number, item]));
	$: knownReferences = new Set(referenceByNumber.keys());
	function translationWithCitations(text: string, source: string, kind: string, known: Set<number>, items: LibraryReference[], styles: LibraryCitationStyle[]) {
		const normalized = normalizeMath(text, kind);
		if (!['', 'text', 'body', 'paragraph', 'caption'].includes(kind)) return normalized;
		const restored = restoreFlattenedCitations(normalized, source, known, styles);
		return linkLibraryCitations(restored, known, items, source, styles);
	}
	function openCitation(event: MouseEvent | FocusEvent) {
		const link = event.target instanceof Element ? event.target.closest<HTMLAnchorElement>('a[href^="#ref-"], a[href^="#cite-"]') : null;
		if (!link) return;
		if (event.type === 'click') { event.preventDefault(); event.stopPropagation(); }
		const href = link.getAttribute('href')!;
		const key = href.slice(href.startsWith('#cite-') ? 6 : 5);
		if (card?.anchor === link && card.key === key) return;
		const numbers = href.startsWith('#cite-') ? [] : libraryCitationNumbers(decodeURIComponent(key));
		card = { anchor: link, rect: link.getBoundingClientRect(), key,
			items: href.startsWith('#cite-') ? key.split(',').flatMap(index => references[Number(index)] ?? []) : numbers.flatMap(number => referenceByNumber.get(number) ?? []), missing: numbers.filter(number => !referenceByNumber.has(number)) };
	}
	const i18n = getContext<Writable<I18n>>('i18n');
	let editor: LibraryArtifact | null = null;
	let draft = '';
	let saving = false;
	let saveError = '';
	let pageContents: Record<number, ReturnType<typeof pageTranslationContent>> = {};
	$: dirty = !!editor && (saving || draft !== (editor.data.translation ?? ''));
	$: translationByBlock = [...translations, ...Object.values(pages).flatMap(page => page.translations)].reduce((items, artifact) => {
		if (!items.has(artifact.data.block_id)) items.set(artifact.data.block_id, artifact);
		return items;
	}, new Map<string, LibraryArtifact>());
	$: editorOnPage = !!editor && (readingMode === 'continuous' ? !!pages[(editor.data.page_index ?? 0) + 1]
		: editor.data.page_index === page - 1 && [blocks, pages[page]?.pageNotes ?? []]
			.some(parts => parts.some(block => block.id === editor?.data.block_id)));
	$: pageContents = Object.fromEntries(Object.entries(pages).map(([number, data]) => [number, pageTranslationContent(Number(number), data.blocks, data.pageNotes)]));
	$: fallbackContent = pageTranslationContent(page, blocks);
	$: flow = pageTranslationFlow(Object.fromEntries(Object.entries({ [page]: fallbackContent, ...pageContents })
		.map(([number, content]) => [number, { blocks: content.body }])));
	function beginEdit(artifact: LibraryArtifact) {
		if (saving || (dirty && !window.confirm($i18n.t('Discard unsaved translation?')))) return;
		editor = artifact; draft = artifact.data.translation ?? ''; saveError = ''; selectionBar = null;
	}
	function cancelEdit() {
		if (saving) return;
		if (dirty && !window.confirm($i18n.t('Discard unsaved translation?'))) return;
		editor = null; saveError = '';
	}
	async function save() {
		if (!editor || saving || !draft.trim()) return;
		saving = true; saveError = '';
		try {
			const saved = await updateTranslationArtifact(localStorage.token, paperId, editor, draft);
			onSaved(saved); editor = null; toast.success($i18n.t('Saved'));
		} catch (reason) { saveError = $i18n.t(reason instanceof Error ? reason.message : String(reason)); }
		finally { saving = false; }
	}
</script>

<div class="translation-pane flex h-full min-h-0 flex-col" aria-label={$i18n.t('Translation')}>
	<div class="flex h-9 shrink-0 items-center gap-2 border-b border-gray-100 px-4 py-1 dark:border-gray-850">
		<Languages className="w-[14px] h-[14px] text-gray-400" /><span class="text-xs font-medium">{$i18n.t('Translation')}</span>
		<div class="ml-auto flex items-center gap-1 text-xs text-gray-500">
			<Tooltip content={$i18n.t('Decrease font size')}><button class="pane-action font-size-btn" disabled={fontStep <= fontSteps[0]} aria-label={$i18n.t('Decrease font size')} on:click={() => changeFont(-1)}>A−</button></Tooltip>
			<Tooltip content={$i18n.t('Increase font size')}><button class="pane-action font-size-btn font-size-large" disabled={fontStep >= fontSteps[fontSteps.length - 1]} aria-label={$i18n.t('Increase font size')} on:click={() => changeFont(1)}>A+</button></Tooltip>
			<span class="mx-0.5 text-gray-300 dark:text-gray-700" aria-hidden="true">|</span>
			<Tooltip content={$i18n.t('Previous page')}><button class="pane-action" disabled={page <= 1} aria-label={$i18n.t('Previous page')} on:click={() => onPageChange(page - 1)}><ChevronLeft className="w-[16px] h-[16px]" /></button></Tooltip>
			<span class="min-w-14 text-center tabular-nums">{page} / {pageCount}</span>
			<Tooltip content={$i18n.t('Next page')}><button class="pane-action" disabled={page >= pageCount} aria-label={$i18n.t('Next page')} on:click={() => onPageChange(page + 1)}><ChevronRight className="w-[16px] h-[16px]" /></button></Tooltip>
		</div>
	</div>
	<!-- svelte-ignore a11y-no-static-element-interactions -->
	<div bind:this={scrollport} class="translation-scrollport min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 py-5 sm:px-6" style:--reading-font={fontStep + 'rem'} on:scroll={scrollChanged} on:wheel|passive={userScroll} on:touchstart|passive={userScroll} on:pointerdown={userScroll} on:keydown={userScroll} on:mouseup={selectionChanged} on:keyup={selectionChanged}>
		{#if editor && !editorOnPage}
			<div class="mb-4 flex flex-wrap items-center gap-2 rounded-xl bg-gray-50 p-3 text-xs dark:bg-gray-850">
				<span class="mr-auto">{$i18n.t('Editing translation')} · {$i18n.t('Reading page {{number}}', { number: (editor.data.page_index ?? 0) + 1 })}</span>
				<button class="pane-action underline underline-offset-2" on:click={() => onPageChange((editor?.data.page_index ?? 0) + 1)}>{$i18n.t('Return to edit')}</button>
				<button class="pane-action" disabled={saving} on:click={cancelEdit}>{$i18n.t('Cancel')}</button>
			</div>
		{/if}
		<div bind:this={translationDocument}>
		{#each visiblePages as number (number)}
			{@const pageData = pages[number] ?? (number === page && !loading ? { blocks, translations } : null)}
			<div class="translation-page" class:page-placeholder={!pageData} data-translation-page={number}>
				{#if readingMode === 'continuous'}<div class="translation-page-label">{$i18n.t('Reading page {{number}}', { number })}</div>{/if}
				{#if !pageData}<div class="flex justify-center py-8" role="status" aria-label={$i18n.t('Loading')}><Spinner className="size-5" /></div>
				{:else}
			{@const content = pageContents[number] ?? fallbackContent}
			{@const placement = placeFigures(number, content.body, figures)}
			{#each content.body as block (block.id)}
				{#each placement.byBlock.get(block.id) ?? [] as item (item.index)}{@render translationMaterial(item)}{/each}
				{#if !placement.hidden.has(block.id) && !flow.hidden.has(block.id)}
					{@const parts = flow.groups.get(block.id) ?? [{ block, page: number }]}
					<div class="translation-paragraph mb-3 text-sm" class:joined={parts.length > 1}
						class:cjk-body={chineseBody(parts, translationByBlock)} class:continued={flow.continued.has(block.id)}>
						{#each parts as fragment (fragment.block.id)}{@render translationBlock(fragment)}{' '}{/each}
					</div>
				{/if}
			{/each}
			{#each placement.rest as item (item.index)}{@render translationMaterial(item)}{/each}
			{#if content.footnotes.length}
				<section class="page-notes" aria-label={$i18n.t('Footnotes')}>
					<h3 class="mb-2 font-medium">{$i18n.t('Footnotes')}</h3>
					{#each content.footnotes as block (block.id)}
						<div class="translation-paragraph">{@render translationBlock({ block, page: number })}</div>
					{/each}
				</section>
			{/if}
			{#if content.metadata.length}
				<details class="page-notes">
					<summary class="cursor-pointer font-medium">{$i18n.t('Author information')}</summary>
					<div class="mt-2 space-y-1">
						{#each content.metadata as block (block.id)}
							<div class="translation-paragraph">{@render translationBlock({ block, page: number }, true)}</div>
						{/each}
					</div>
				</details>
			{/if}
			{#if !content.body.length && !content.footnotes.length && !content.metadata.length && !placement.rest.length}
				<p class="py-8 text-center text-sm text-gray-500">{$i18n.t('Text becomes available after PDF processing')}</p>
			{/if}
			{/if}
			</div>
		{/each}
		</div>
	</div>
</div>

{#snippet translationBlock(fragment: TranslationFragment, showSource = false)}
	{@const block = fragment.block}
	{@const saved = translationByBlock.get(block.id)}
	{@const original = translationUsesSource(block.meta, targetLanguage, sourceLanguage, {source:block.text, translation:saved?.data.translation})}
	{@const translated = original ? undefined : saved}
	{@const displayText = original ? block.text : translated?.data.translation ?? ''}
	{@const text = block.kind === 'footnote' ? translatedNoteText(displayText, block.meta?.label) : displayText}
	<section data-translation-block={block.id} data-region-id={block.meta?.region_id} class="translation-block text-sm leading-7" class:section-heading={block.kind === 'heading'} data-source-page={fragment.page}>
		<div class="block-actions" role="group" aria-label={$i18n.t('Source')}>
			<Tooltip content={$i18n.t('Locate in original')} placement="left"><button class="pane-action" aria-label={$i18n.t('Locate in original')} on:click={() => onLocate(fragment.page, block.bbox, block.id)}><DocumentPage className="w-[14px] h-[14px]" /></button></Tooltip>
			{#if translated}<Tooltip content={$i18n.t('Edit translation')} placement="left"><button class="pane-action" aria-label={$i18n.t('Edit translation')} on:click={() => beginEdit(translated)}><Pencil className="w-[13px] h-[13px]" /></button></Tooltip>{/if}
		</div>
		{#if translated && editor?.id === translated.id}
			<form class="rounded-xl border border-gray-200 bg-white p-3 dark:border-gray-700 dark:bg-gray-900" on:submit|preventDefault={save}>
				<label for={`translation-${translated.id}`} class="mb-2 block text-xs font-medium text-gray-500">{$i18n.t('Edit translation')}</label>
				<textarea id={`translation-${translated.id}`} bind:value={draft} disabled={saving} rows={Math.min(22, Math.max(6, draft.split('\n').length + 2))} class="min-h-40 w-full resize-y bg-transparent text-sm leading-7 outline-none" aria-label={$i18n.t('Translation text')}></textarea>
				{#if saveError}<p class="mb-2 text-xs text-red-500" role="alert">{saveError}</p>{/if}
				<div class="flex items-center justify-end gap-2 border-t border-gray-100 pt-2 dark:border-gray-850">
					<button type="button" class="pane-action gap-1 px-2 text-xs" disabled={saving} on:click={cancelEdit}><X className="w-[14px] h-[14px]" />{$i18n.t('Cancel')}</button>
					<button type="submit" class="pane-action pane-save gap-1 bg-gray-900 px-3 text-xs text-white dark:bg-white dark:text-gray-900" disabled={saving || !draft.trim()}>{#if saving}<Spinner className="size-3" />{:else}<Check className="w-[14px] h-[14px]" />{/if}{$i18n.t('Save')}</button>
				</div>
			</form>
		{:else if (translated || original) && ['algorithm', 'pseudocode'].includes(kindOf(block))}
			<LibraryAlgorithm {text} showNumberInTitle />
		{:else if translated || original}
			<!-- svelte-ignore a11y-click-events-have-key-events a11y-no-static-element-interactions -->
			<div class="translation-content min-w-0" on:pointerover={openCitation} on:focusin={openCitation} on:click|capture={openCitation}>
				{#await import('$lib/components/chat/Messages/Markdown.svelte')}<p class="whitespace-pre-wrap">{text}</p>{:then module}<svelte:component this={module.default} content={translationWithCitations(translationFragmentText(text, fragment.runIn, translationParagraph(block)), translated?.data.source ?? block.text, kindOf(block), knownReferences, references, citationStyles)} scientificText={true} preview={true} />{/await}
			</div>
		{:else if showSource}<p class="whitespace-pre-line break-words">{pageNoteText(block)}</p>
		{:else if block.kind === 'reference'}<p class="select-text break-words text-sm leading-6">{bibliographyText(block)}</p>
		{:else}<p class="py-1 text-sm text-gray-400">{$i18n.t('Not translated yet')}</p>{/if}
	</section>
{/snippet}

{#snippet translationMaterial(item: LibraryMaterial)}
	{@const id = materialRegionId(item)}
	<div class="mb-6" data-translation-material={id}>
		<LibraryMaterialCard {paperId} {item} {onLocate} contentLanguage="translation" {targetLanguage} {sourceLanguage} pageAspect={pageAspects[item.page_index + 1]}
			onSelect={() => activeMaterial = activeMaterial === id ? '' : id} selected={activeMaterial === id}
			onAsk={() => { if (confirmedMaterialRegion(item, $i18n.t)) onAskMaterial(item); }} asking={askingMaterial === id} askDisabled={materialAskDisabled || !!askingMaterial} />
	</div>
{/snippet}

<svelte:window on:pointerdown={(event) => {
	const target = event.target as HTMLElement;
	if (selectionBar && !target.closest?.('.selection-bar')) selectionBar = null;
	if (activeMaterial && target.closest?.<HTMLElement>('[data-translation-material]')?.dataset.translationMaterial !== activeMaterial) activeMaterial = '';
}} on:keydown={(event) => { if (event.key === 'Escape') { card = null; selectionBar = null; activeMaterial = ''; } }} on:resize={() => card = null} />
{#if selectionBar}
	<!-- svelte-ignore a11y-no-static-element-interactions -->
	<div class="selection-bar invisible fixed z-20 flex w-max flex-wrap items-center gap-1 rounded-xl border border-gray-100 bg-white p-1 text-xs shadow-lg dark:border-gray-800 dark:bg-gray-900" role="toolbar" tabindex="-1" aria-label={$i18n.t('Selected text')} use:positionTextSelectionToolbar={{ range: selectionBar.range, viewport: scrollport }} on:mousedown|preventDefault>
		<button class="pane-action gap-1.5 px-2" on:click={() => useSelection(onAskText)}><MessageSquare className="w-[14px] h-[14px]" />{$i18n.t('Q&A')}</button>
		<button class="pane-action gap-1.5 px-2" on:click={() => useSelection(onNoteText)}><NotebookPen className="w-[14px] h-[14px]" />{$i18n.t('Add to notes')}</button>
	</div>
{/if}
{#if card}{#key card.anchor}{#key card.key}<LibraryReferenceHover onResolved={onReferencesResolved} {paperId} {...card} onClose={() => card = null} />{/key}{/key}{/if}

<style>
	.translation-page { padding-bottom: 28px; }
	.translation-page + .translation-page { border-top: 1px solid rgb(128 128 128 / .16); padding-top: 16px; }
	.page-placeholder { min-height: 800px; }
	.translation-page-label { margin-bottom: 18px; color: #9ca3af; font-size: 11px; }
	.page-notes { margin-top: 16px; padding-top: 10px; border-top: 1px solid rgb(128 128 128 / .24); font-size: .8125rem; }
	.page-notes .translation-block { font-size: inherit; line-height: 1.55; }
	.page-notes .translation-content { text-align: start; }
	.translation-block { min-width: 0; font-size: var(--reading-font, 0.875rem); line-height: 1.7; }
	.translation-block > :global(p) { font-size: inherit; }
	.font-size-btn { font-size: 11px; font-weight: 500; padding: 4px 5px; min-width: 24px; }
	.font-size-large { font-size: 13px; }
	.section-heading .translation-content { font-weight: 600; }
	.section-heading .translation-content :global(p), .section-heading .translation-content :global(strong) { font-weight: inherit; }
	.joined .translation-block, .joined .translation-content { display: inline; }
	.joined .translation-content :global(p), .joined .translation-content :global(h1), .joined .translation-content :global(h2), .joined .translation-content :global(h3) { display: inline; margin: 0; font-size: inherit; }
	.joined .translation-block:has(form) { display: block; }
	.joined .translation-content :global(.markdown) { display: inline; }
	.translation-scrollport { overflow-anchor: auto; scroll-padding-block: 20px; }
	.translation-scrollport::after { content: ''; display: block; height: 24px; }
	.pane-action { display: inline-flex; align-items: center; justify-content: center; min-height: 28px; padding: 5px; border-radius: 7px; transition: background-color .15s, opacity .15s; }
	.pane-action:hover:not(:disabled) { background-color: rgb(128 128 128 / .16); }
	.pane-action:active:not(:disabled) { background-color: rgb(128 128 128 / .24); }
	.pane-action:focus-visible { outline: 2px solid #6b7280; outline-offset: 2px; }
	.pane-action:disabled { opacity: .4; cursor: not-allowed; }
	.pane-save:hover:not(:disabled) { background: #374151; }
	.pane-save:active:not(:disabled) { background: #4b5563; }
	:global(.dark) .pane-save:hover:not(:disabled) { background: #e5e7eb; }
	:global(.dark) .pane-save:active:not(:disabled) { background: #d1d5db; }
	.translation-pane :global(table) { display: block; max-width: 100%; overflow-x: auto; }
	.translation-content { overflow-wrap: anywhere; text-align: justify; }
	.translation-content :global(h1), .translation-content :global(h2), .translation-content :global(h3), .translation-content :global(pre), .translation-content :global(table) { text-align: start; }
	.cjk-body { text-align: justify; text-justify: inter-character; }
	.cjk-body:not(.continued) { text-indent: 2em; }
	.cjk-body :global(:is(h1, h2, h3, h4, h5, h6, li, pre, table, figure, blockquote, .katex-display)), .cjk-body form { text-indent: 0; }
	/* Paragraph actions sit in a gutter beside the first line, so they never cover or reflow the text. */
	.translation-paragraph { position: relative; margin-right: 18px; }
	.block-actions { position: absolute; right: -32px; z-index: 5; display: flex; flex-direction: column; gap: 1px; padding: 2px; text-indent: 0; border: 1px solid rgb(229 231 235 / .8); border-radius: 9px; background: rgb(255 255 255 / .86); backdrop-filter: blur(14px); -webkit-backdrop-filter: blur(14px); color: rgb(75 85 99); box-shadow: 0 2px 10px rgb(0 0 0 / .08); opacity: 0; pointer-events: none; transition: opacity .15s; }
	.block-actions::before { content: ''; position: absolute; inset: 0 100% 0 -6px; }
	.block-actions .pane-action { width: 24px; min-height: 24px; padding: 0; }
	:global(.dark) .block-actions { border-color: rgb(75 85 99 / .8); background: rgb(32 32 35 / .86); color: rgb(209 213 219); box-shadow: 0 2px 10px rgb(0 0 0 / .3); }
	.translation-block:hover .block-actions, .translation-block:focus-within .block-actions { opacity: 1; pointer-events: auto; z-index: 6; }
	@media (hover: none) { .block-actions { opacity: 1; pointer-events: auto; } }

	.translation-content :global(a[href^='#ref-']) { white-space: nowrap; }
	.translation-content :global(a[href^='#ref-'] > sup) { font-size: .75em; line-height: 0; position: relative; vertical-align: baseline; top: -.5em; }
	.translation-content :global(a[href^='#ref-']), .translation-content :global(a[href^='#cite-']) { color: inherit; text-decoration: underline dotted; text-underline-offset: 3px; cursor: pointer; }
</style>
