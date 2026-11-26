<script lang="ts">
	import { getContext, onDestroy } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import pdfWorkerUrl from 'pdfjs-dist/legacy/build/pdf.worker.min.mjs?url';
	import { estimateUploadGuide, type LibraryUploadCitationRepair, type LibraryUploadGuideEstimate } from '$lib/apis/library';
	import { formatCreditEstimate } from '$lib/utils/subscription';

	export let files: File[];
	export let groupId = '';
	export let enabled: boolean;
	export let listFiles = false;
	export let repairQuote: LibraryUploadCitationRepair | undefined = undefined;
	const i18n = getContext<Writable<I18n>>('i18n');
	let pageController: AbortController | undefined;
	let quoteController: AbortController | undefined;
	let pageCounts: (number | null)[] | undefined;
	let quote: LibraryUploadGuideEstimate | null = null;
	let quoting = false;
	$: if (typeof window !== 'undefined') void countPages(files);
	$: if (typeof window !== 'undefined') void loadQuote(pageCounts, groupId);
	$: totalPages = pageCounts?.every((count) => count !== null)
		? pageCounts.reduce<number>((total, count) => total + (count ?? 0), 0) : null;
	$: repairQuote = enabled && quote?.estimate.available && quote.model_id && quote.citation_repair_cost_per_pdf !== undefined
		? { citation_repair_model_id: quote.model_id, citation_repair_budget: quote.citation_repair_cost_per_pdf } : undefined;

	onDestroy(() => {
		pageController?.abort();
		quoteController?.abort();
	});

	async function countPages(selected: File[]) {
		pageController?.abort();
		pageCounts = undefined;
		if (!selected.length) return;
		const request = new AbortController();
		pageController = request;
		const engine = await import('pdfjs-dist/legacy/build/pdf.mjs');
		engine.GlobalWorkerOptions.workerSrc = pdfWorkerUrl;
		const counts: (number | null)[] = [];
		for (const file of selected) {
			if (request.signal.aborted) return;
			const url = URL.createObjectURL(file);
			const task = engine.getDocument({ url, disableAutoFetch: true, disableStream: true });
			const stop = () => { void task.destroy().catch(() => {}); };
			request.signal.addEventListener('abort', stop, { once: true });
			try { counts.push((await task.promise).numPages); }
			catch { counts.push(null); }
			finally {
				request.signal.removeEventListener('abort', stop);
				if (!request.signal.aborted) await task.destroy();
				URL.revokeObjectURL(url);
			}
		}
		if (!request.signal.aborted) pageCounts = counts;
	}

	async function loadQuote(counts: (number | null)[] | undefined, group: string) {
		quoteController?.abort();
		quote = null;
		quoting = Boolean(counts?.length);
		if (!counts?.length) return;
		const request = new AbortController();
		quoteController = request;
		try {
			const pages = counts.every((count) => count !== null) ? counts as number[] : [];
			const result = await estimateUploadGuide(localStorage.token, pages, group, request.signal);
			if (!request.signal.aborted) quote = result;
		} catch {
			// The count was read locally and remains visible when pricing is unavailable.
		} finally {
			if (!request.signal.aborted) quoting = false;
		}
	}
</script>

{#if files.length}
	<div role="status" class="min-w-0 space-y-2 text-xs text-gray-600 dark:text-gray-300">
		{#if listFiles}
			<ul class="max-h-32 space-y-1 overflow-y-auto">
				{#each files as file, index}
					<li class="flex flex-wrap justify-between gap-x-2"><span class="min-w-0 break-all">{file.name}</span>
						{#if pageCounts?.[index]}<span class="tabular-nums">{$i18n.t('{{count}} pages', {count: pageCounts[index]})}</span>{/if}</li>
				{/each}
			</ul>
		{/if}
		<dl class="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1">
			<dt>{$i18n.t('PDF pages')}</dt><dd class="break-words text-end tabular-nums">{totalPages === null ? $i18n.t(pageCounts ? 'Page count unavailable' : 'Loading') : totalPages}</dd>
			<dt>{$i18n.t('Model')}</dt><dd class="break-words text-end">{quote?.model_name ?? '—'}</dd>
			<dt>{$i18n.t('Payer')}</dt><dd class="break-words text-end">{quote?.payer_name ?? (groupId ? '—' : $i18n.t('Me'))}</dd>
			<dt>{$i18n.t('Estimated cost')}</dt><dd class="break-words text-end font-medium tabular-nums">
				{#if !enabled}{formatCreditEstimate(0)} {$i18n.t('Credit')}
				{:else if !pageCounts || quoting}{$i18n.t('Loading')}
				{:else if quote?.estimate.available}{formatCreditEstimate(quote.estimate.low!, quote.estimate.high!)} {$i18n.t('Credit')}
				{:else}{$i18n.t('Cost estimate unavailable')}{/if}
			</dd>
		</dl>
		{#if repairQuote}<p>{$i18n.t('Includes up to {{count}} citation translation repairs', { count: files.length })}</p>{/if}
	</div>
{/if}
