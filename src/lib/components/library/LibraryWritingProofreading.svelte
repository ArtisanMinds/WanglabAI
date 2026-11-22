<script lang="ts">
	import { getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import X from 'lucide-svelte/icons/x';
	import type { Lint } from '$lib/apis/library/writing';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import { describeTexLint } from '$lib/utils/libraryTex';
	import { issueColor } from './overleaf/WritingProofreading';

	export let items: Lint[] | null;
	export let show: (lint: Lint) => void;
	export let close: () => void;

	const i18n = getContext<Writable<I18n>>('i18n');
	$: ordered = items ? [...items].sort((a, b) => a.span.char_start - b.span.char_start) : [];
</script>

<section id="writing-proofreading" aria-label={$i18n.t('English proofreading')}
	class="max-h-[40%] shrink-0 overflow-y-auto border-t border-gray-200 bg-white px-2 py-1 text-sm text-gray-900 dark:border-gray-800 dark:bg-gray-900 dark:text-gray-100">
	<header class="sticky top-0 flex items-center justify-between bg-white dark:bg-gray-900">
		<h2 class="font-medium">{$i18n.t('English proofreading')}{#if ordered.length}<span class="ms-1.5 text-xs font-normal text-gray-500 dark:text-gray-400">{ordered.length}</span>{/if}</h2>
		<button type="button" aria-label={$i18n.t('Close')} title={$i18n.t('Close')}
			class="rounded-md p-1.5 hover:bg-gray-100 dark:hover:bg-gray-800" on:click={close}><X size={15} /></button>
	</header>
	{#if items === null}<Spinner className="my-2 size-4" />
	{:else if ordered.length}
		<ul>
			{#each ordered as lint (`${lint.rule}:${lint.span.char_start}:${lint.span.char_end}`)}
				{@const { title, message } = describeTexLint(lint, $i18n)}
				<li>
					<button type="button" class="flex w-full items-baseline gap-2 rounded-md px-1.5 py-1 text-left text-xs hover:bg-gray-100 dark:hover:bg-gray-800"
						title={message} on:click={() => show(lint)}>
						<span class="w-8 shrink-0 text-right tabular-nums text-gray-400">{lint.line}</span>
						<span class="shrink-0 font-medium underline decoration-2 underline-offset-2" style:text-decoration-color={issueColor(lint.kind)}>{lint.matched_text}</span>
						{#if lint.suggestions[0]?.trim()}<span class="shrink-0 text-gray-500 dark:text-gray-400">→ {lint.suggestions[0]}</span>{/if}
						<span class="min-w-0 flex-1 truncate text-gray-600 dark:text-gray-300">{title} · {message}</span>
					</button>
				</li>
			{/each}
		</ul>
	{:else}<p class="py-1 text-xs text-gray-500 dark:text-gray-400">{$i18n.t('No proofreading suggestions')}</p>{/if}
</section>
